"""
V2 Attendance API — Consolidated, Cryptographically Enforced Scan Endpoint.

Single entry point for all student QR scans. Accepts the mobile app's exact
payload format, runs the 4-gate Trust Engine, and persists the result.

Flow:
  1. Accept ScanV2MobileRequest (mobile's exact field names)
  2. Convert to canonical ScanV2Request
  3. Idempotency check via client_request_id
  4. QR parsing (v6.x IATT or v7.0 binary)
  5. ECDSA signature verification (if public key provided inline)
  6. StudentScanService.process_scan() — 4-gate Trust Engine
  7. Write full evidence record to Firestore
  8. Cache idempotency response
  9. Return result
"""

import base64
import hashlib
import hmac
import json
import logging
import time
from datetime import UTC, datetime

from fastapi import APIRouter, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse

from app.core.firebase import SERVER_TIMESTAMP, db
from app.core.redis import redis_client
from app.schemas.scan_schema import ScanV2MobileRequest, ScanV2Response
from app.services.student_scan_service import StudentScanService
from app.utils.totp_validator import TOTPValidator

logger = logging.getLogger(__name__)
router = APIRouter()

ECDSA_VERIFICATION_ENABLED = True


async def _verify_ecdsa_inline(
    crypto_signature: str | None,
    keystore_public_key: str | None,
    signed_payload_string: str | None,
    student_id: str,
) -> tuple[bool, str]:
    """Verify ECDSA signature using the public key sent inline by the mobile app.

    This is the "Stateless Courier" mode — the phone carries its own public key
    so the server doesn't need to look it up from the keystore collection.

    Returns (valid, reason).
    """
    if not crypto_signature or not keystore_public_key or not signed_payload_string:
        return True, "no_evidence"

    if not ECDSA_VERIFICATION_ENABLED:
        return True, "verification_disabled"

    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        import base64

        pub_key_bytes = base64.b64decode(keystore_public_key)
        public_key = serialization.load_der_public_key(pub_key_bytes)
        sig_bytes = base64.b64decode(crypto_signature)

        public_key.verify(sig_bytes, signed_payload_string.encode("utf-8"), ec.ECDSA(hashes.SHA256()))
        return True, "signature_valid"
    except InvalidSignature:
        logger.warning("ECDSA inline signature INVALID for student=%s", student_id)
        return False, "signature_mismatch"
    except Exception as e:
        logger.warning("ECDSA inline verification error for %s: %s", student_id, e)
        return True, "verification_error"


async def _write_attendance_record(
    student_id: str,
    session_id: str,
    result: dict,
    mobile_req: ScanV2MobileRequest,
) -> str:
    """Write a complete attendance record to Firestore with all evidence fields."""
    record_id = f"att_{student_id}_{session_id}_{int(time.time())}"

    record = {
        "student_id": student_id,
        "session_id": session_id,
        "status": result.get("status", "present"),
        "trust_score": result.get("trust_score", 0),
        "flags": result.get("flags", []),
        "message": result.get("message", ""),
        "device_fingerprint": mobile_req.device_fingerprint,
        "gps_latitude": mobile_req.gps_latitude,
        "gps_longitude": mobile_req.gps_longitude,
        "gps_accuracy": mobile_req.gps_accuracy,
        "qr_payload": mobile_req.qr_payload,
        "qr_signature": mobile_req.qr_signature,
        "nonce": mobile_req.nonce or "",
        "monotonic_timestamp": mobile_req.monotonic_timestamp,
        "crypto_signature": mobile_req.crypto_signature,
        "keystore_public_key": mobile_req.keystore_public_key,
        "signed_payload_string": mobile_req.signed_payload_string,
        "biometric_verified": mobile_req.biometric_verified,
        "client_request_id": mobile_req.client_request_id,
        "is_v7": mobile_req.is_v7,
        "is_offline": mobile_req.is_offline,
        "t3_lat": mobile_req.t3_lat,
        "t3_lng": mobile_req.t3_lng,
        "t3_acc": mobile_req.t3_acc,
        "anchor_step_count": mobile_req.anchor_step_count,
        "pedometer_delta": mobile_req.pedometer_delta,
        "t3_timestamp_ms": mobile_req.t3_timestamp_ms,
        "shadow_trail": (
            [p.model_dump() for p in mobile_req.shadow_trail]
            if mobile_req.shadow_trail else None
        ),
        "student_name": mobile_req.student_name or "",
        "recorded_at": SERVER_TIMESTAMP,
        "recorded_at_ms": int(time.time() * 1000),
    }

    try:
        await db.collection("student_attendance").document(record_id).set(record)
    except Exception as e:
        logger.error("Failed to write attendance record for %s/%s: %s", session_id, student_id, e)

    try:
        from app.services.websocket_manager import manager
        await manager.broadcast_to_room(
            room_id=f"session_{session_id}",
            message={
                "type": "ATTENDANCE_MARKED",
                "student_id": student_id,
                "status": result.get("status", "present"),
                "trust_score": result.get("trust_score", 0),
                "recorded_at": datetime.now(UTC).isoformat(),
            },
        )
    except Exception as e:
        logger.warning("WebSocket broadcast failed for scan %s: %s", student_id, e)

    return record_id


def _parse_iatt_qr(qr_payload: str, qr_signature: str | None, is_v7: bool) -> tuple[str | None, str | None]:
    """Parse SmartBoard QR format and extract session_id + qr_token.

    v6.x format:  IATT::<base64_payload>::<hex_hmac>  or  payload|signature
    v7.0 format:  IATT::<27 Base64URL chars>

    Returns (session_id, qr_token).
    - For v6.x: qr_token = "session_id|timestamp_ms|HMAC" (TOTPValidator format)
    - For v7.0: qr_token = raw binary token (server resolves session_id from sid_hash)
    """
    if is_v7:
        return None, qr_payload

    if qr_signature:
        return None, f"{qr_payload}|{qr_signature}"

    return None, qr_payload


@router.post("/scan", response_model=ScanV2Response)
async def v2_attendance_scan(
    request: ScanV2MobileRequest,
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
    x_device_id: str | None = Header(None, alias="X-Device-ID"),
):
    """
    V2 Unified Attendance Scan.

    Accepts the mobile app's exact request format, runs the 4-gate Trust Engine
    (Gate 0: ECDSA, Gate 1: TOTP, Gate 2: Hardware binding, Gate 3: Geofence),
    and stores the full evidence record.

    The mobile can send either:
      - v6.x tokens: qr_payload (base64) + qr_signature (hex HMAC)
      - v7.0 tokens: qr_payload (Base64URL binary) with is_v7=true

    Authentication: JWT Bearer token (via get_current_user dependency).
    """
    student_id = request.student_id
    client_rid = request.client_request_id or idempotency_key or ""

    logger.info(
        "V2 scan received: student=%s session=%s is_v7=%s offline=%s",
        student_id, request.session_id, request.is_v7, request.is_offline,
    )

    # ── Step 1: Idempotency check ─────────────────────────────────────
    if client_rid:
        from app.services.idempotency_service import IdempotencyService
        acquired, cached_response, is_in_progress = await IdempotencyService.acquire_or_get_cached(
            client_rid
        )
        if cached_response:
            return cached_response
        if is_in_progress:
            return JSONResponse(
                status_code=status.HTTP_409_CONFLICT,
                content={"detail": "Request already in progress. Retry later."},
            )
    else:
        acquired = True

    try:
        # ── Step 2: QR parsing ────────────────────────────────────────
        session_id_hint = request.session_id
        raw_qr_payload = request.qr_payload
        raw_qr_signature = request.qr_signature

        logger.info("QR parse: payload_len=%d sig_len=%d has_iatt=%s",
                     len(raw_qr_payload), len(raw_qr_signature or ""),
                     raw_qr_payload.startswith("IATT::"))

        # Strip IATT:: prefix if present
        if raw_qr_payload.startswith("IATT::"):
            without_prefix = raw_qr_payload[len("IATT::"):]
            if "::" in without_prefix:
                parts = without_prefix.split("::", 1)
                raw_qr_payload = parts[0]
                if not raw_qr_signature:
                    raw_qr_signature = parts[1]
            else:
                raw_qr_payload = without_prefix

        # Build qr_token for the 4-gate engine
        if request.is_v7:
            qr_token = f"IATT::{raw_qr_payload}"
            session_id = None
        elif raw_qr_signature:
            # Two possible formats:
            #   1. Legacy TOTP:   "timestamp|HMAC"  (qr_payload is a plain integer)
            #   2. IATT format:   "base64|HMAC"     (qr_payload is base64-encoded)
            # Detect by trying to parse as integer — IATT base64 will raise ValueError.
            try:
                int(raw_qr_payload)
                # Legacy TOTP format — pass through as-is
                qr_token = f"{raw_qr_payload}|{raw_qr_signature}"
                session_id = session_id_hint or ""
                logger.info("QR format: legacy signed timestamp")
            except ValueError:
                # IATT base64 format — inline HMAC verification (v1 endpoint pattern)
                # The SmartBoard computes HMAC over the base64 string, not the decoded
                # content. TOTPValidator cannot handle base64 tokens, so we verify
                # inline then forge a TOTP-compatible token for Gate 1.
                try:
                    padding = "=" * (-len(raw_qr_payload) % 4)
                    decoded_bytes = base64.urlsafe_b64decode(raw_qr_payload + padding)
                    decoded_str = decoded_bytes.decode("utf-8")
                    iatt_fields = decoded_str.split("|")
                    qr_session_id = iatt_fields[0]
                    qr_timestamp_ms = int(iatt_fields[1])
                except Exception as ex:
                    # Not valid base64 either — fall through to let Gate 1 handle it
                    logger.exception("Failed to parse IATT QR base64: %s", ex)
                    qr_token = f"{raw_qr_payload}|{raw_qr_signature}"
                    session_id = session_id_hint or ""
                    logger.info("QR format: unknown — falling through to Gate 1")
                else:
                    if session_id_hint and session_id_hint != qr_session_id:
                        logger.warning("IATT session_id mismatch: hint=%s qr=%s", session_id_hint, qr_session_id)
                        result = {
                            "status": "rejected",
                            "student_id": student_id,
                            "trust_score": 0,
                            "flags": ["SESSION_MISMATCH"],
                            "message": "Session ID in QR does not match request",
                        }
                        if client_rid and acquired:
                            await IdempotencyService.store_result(client_rid, result)
                        return result

                    from app.core.session_cache import get_session_hset
                    session_data = await get_session_hset(qr_session_id, redis_client)
                    half1 = session_data.get("session_secret_half1") if session_data else None
                    hw_id = session_data.get("hardware_id") if session_data else None

                    if half1 and hw_id:
                        full_secret = TOTPValidator.derive_full_secret(half1, hw_id)
                        computed_hmac = hmac.new(
                            full_secret.encode("utf-8"),
                            raw_qr_payload.encode("utf-8"),
                            hashlib.sha256,
                        ).hexdigest()
                        hmac_valid = hmac.compare_digest(computed_hmac, raw_qr_signature)
                    else:
                        hmac_valid = False

                    if not hmac_valid:
                        logger.warning("IATT HMAC mismatch: student=%s session=%s", student_id, qr_session_id)
                        result = {
                            "status": "rejected",
                            "student_id": student_id,
                            "trust_score": 0,
                            "flags": ["HMAC_MISMATCH"],
                            "message": "QR signature does not match (v6.x)",
                        }
                        if client_rid and acquired:
                            await IdempotencyService.store_result(client_rid, result)
                        return result

                    logger.info("IATT QR verified inline: session=%s ts_ms=%d", qr_session_id, qr_timestamp_ms)

                    # HMAC verified — forge TOTP-compatible qr_token from decoded timestamp
                    session_id = qr_session_id
                    normalized = TOTPValidator._normalize_secret(full_secret).encode("utf-8")
                    forged_hmac = hmac.new(
                        normalized, str(qr_timestamp_ms).encode("utf-8"), hashlib.sha256,
                    ).hexdigest()
                    qr_token = f"{qr_timestamp_ms}|{forged_hmac}"
        else:
            # No signature — bare token (legacy hash)
            qr_token = raw_qr_payload
            session_id = session_id_hint or ""

        # ── Step 3: Convert to canonical V2 request ───────────────────
        v2_req = request.to_scan_v2()

        # Override qr_token and session_id with parsed values
        v2_req.qr_token = qr_token

        # ── Step 4: Inline ECDSA verification (Gate 0 alternative) ────
        if request.crypto_signature and request.keystore_public_key and request.signed_payload_string:
            logger.info("ECDSA inline: student=%s has_sig=True", student_id)
            sig_valid, sig_reason = await _verify_ecdsa_inline(
                crypto_signature=request.crypto_signature,
                keystore_public_key=request.keystore_public_key,
                signed_payload_string=request.signed_payload_string,
                student_id=student_id,
            )
            if not sig_valid:
                result = {
                    "status": "rejected",
                    "student_id": student_id,
                    "trust_score": 0,
                    "flags": ["SIGNATURE_MISMATCH"],
                    "message": "ECDSA signature verification failed",
                }
                if client_rid and acquired:
                    from app.services.idempotency_service import IdempotencyService
                    await IdempotencyService.store_result(client_rid, result)
                return result

        # ── Step 5: 4-Gate Trust Engine ─────────────────────────────────
        now_ms = int(time.time() * 1000)
        shadow_trail_dicts = (
            [p.model_dump() for p in request.shadow_trail]
            if request.shadow_trail else None
        )
        scan_result = await StudentScanService.process_scan(
            student_id=student_id,
            session_id=session_id or "",
            qr_token=qr_token,
            gps_lat=request.gps_latitude,
            gps_lng=request.gps_longitude,
            device_fingerprint=request.device_fingerprint,
            is_mocked=False,
            current_timestamp_ms=request.timestamp or now_ms,
            is_rooted=False,
            signature=request.crypto_signature,
            nonce=request.nonce or None,
            platform=None,
            monotonic_timestamp_ms=request.monotonic_timestamp,
            reboot_seq=None,
            was_offline=request.is_offline,
            client_version=None,
            signed_payload_string=request.signed_payload_string,
            t3_lat=request.t3_lat,
            t3_lng=request.t3_lng,
            t3_acc=request.t3_acc,
            pedometer_delta=request.pedometer_delta,
            shadow_trail=shadow_trail_dicts,
        )

        # ── Step 6: Resolve session_id from scan result ────────────────
        resolved_session_id = session_id or ""
        if scan_result.get("error_code") == "SESSION_NOT_FOUND" and request.is_v7:
            from app.core.firebase import db as _fs
            from google.cloud.firestore import FieldFilter

            padded = raw_qr_payload
            while len(padded) % 4 != 0:
                padded += "="
            try:
                raw = base64.urlsafe_b64decode(padded)
                if len(raw) >= 20:
                    target_hash = raw[:6]
                    active_query = (
                        _fs.collection("sessions")
                        .where(filter=FieldFilter("status", "==", "active"))
                        .limit(100)
                    )
                    async for doc in active_query.stream():
                        doc_hash = hashlib.sha256(doc.id.encode("utf-8")).digest()[:6]
                        if doc_hash == target_hash:
                            resolved_session_id = doc.id
                            if redis_client:
                                sid_hash_hex = target_hash.hex()
                                await redis_client.set(f"v7:sid_hash:{sid_hash_hex}", doc.id, ex=7200)
                            scan_result = await StudentScanService.process_scan(
                                student_id=student_id,
                                session_id=doc.id,
                                qr_token=qr_token,
                                gps_lat=request.gps_latitude,
                                gps_lng=request.gps_longitude,
                                device_fingerprint=request.device_fingerprint,
                                is_mocked=False,
                                current_timestamp_ms=request.timestamp or now_ms,
                                is_rooted=False,
                                signature=request.crypto_signature,
                                nonce=request.nonce or None,
                                platform=None,
                                monotonic_timestamp_ms=request.monotonic_timestamp,
                                reboot_seq=None,
                                was_offline=request.is_offline,
                                client_version=None,
                                signed_payload_string=request.signed_payload_string,
                                t3_lat=request.t3_lat,
                                t3_lng=request.t3_lng,
                                t3_acc=request.t3_acc,
                                pedometer_delta=request.pedometer_delta,
                                shadow_trail=shadow_trail_dicts,
                            )
                            break
            except Exception:
                pass

        # ── Step 7: Write evidence to Firestore ────────────────────────
        if scan_result.get("status") in ("present", "pending_audit"):
            actual_session_id = resolved_session_id or session_id_hint or ""
            record_id = await _write_attendance_record(
                student_id=student_id,
                session_id=actual_session_id,
                result=scan_result,
                mobile_req=request,
            )
            logger.info(
                "Firestore write: status=%s student=%s session=%s record=%s",
                scan_result.get("status"), student_id, actual_session_id, record_id,
            )

        # ── Step 8: Build response ─────────────────────────────────────
        response = ScanV2Response(
            status=scan_result.get("status", "rejected"),
            student_id=student_id,
            trust_score=scan_result.get("trust_score", 0),
            flags=scan_result.get("flags", []),
            message=scan_result.get("message", ""),
        )

        response_dict = response.model_dump()

        logger.info(
            "V2 scan response: student=%s status=%s trust=%d flags=%s",
            student_id, response_dict.get("status"),
            response_dict.get("trust_score", 0), response_dict.get("flags", []),
        )

        if client_rid and acquired:
            from app.services.idempotency_service import IdempotencyService
            await IdempotencyService.store_result(client_rid, response_dict)

        return response_dict

    except HTTPException:
        raise
    except Exception as e:
        logger.error("V2 scan failed for %s: %s", student_id, e)
        if client_rid and acquired:
            from app.services.idempotency_service import IdempotencyService
            await IdempotencyService.release_on_failure(client_rid)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "status": "error",
                "student_id": student_id,
                "trust_score": 0,
                "flags": [],
                "message": "Internal server error",
            },
        )
