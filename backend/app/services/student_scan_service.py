"""
Student Scan Service — Redis Fast-Path QR Validation (v6.2).

Four-Gate Trust Engine (Hardware-Bound):
  Gate 0 (Keystore):    ECDSA signature verification — proves the scan
                         originated from the student's hardware-bound key.
  Gate 1 (Crypto):      Signed timestamp payload → HMAC-SHA256 + 15s age window
  Gate 2 (Hardware):    Device fingerprint + monotonic clock + root status
  Gate 3 (Spatial):     Haversine GPS geofence + offline score cap

Architecture (Zero-Knowledge Courier):
  The student phone carries only {identity (JWT), GPS, hardware signature,
  monotonic clock, device_fingerprint}. The server does ALL crypto: ECDSA
  signature verification, TOTP math, monotonic drift calculation, and
  Trust Engine evaluation using the pre-hydrated Redis session context.

Fast-Path Flow (minimal Redis, zero Firestore in hot path):
  0. GATE 0: ECDSA signature verification            — pure CPU + 1 Redis cache hit
  1. Session rules pull (GET session:{id})          — 1 Redis op
  2. GATE 1: Signed timestamp validation            — pure CPU
  3. Rate limit (INCR)                              — 1 Redis op
  4. GATE 2: Device binding + is_rooted + monotonic — 1-2 Redis ops
  5. GATE 3: Haversine GPS geofence + offline cap   — pure CPU
  6. Trust score bucket + GPS_NEAR_EDGE warning
  7. Idempotency lock (SETNX)                       — 1 Redis op
  8. SADD presence + auto-completion check          — 1 Redis op
  9. LPUSH audit queue (fire-and-forget)            — 1 Redis op
"""

import json
import logging
import math
import time
from datetime import UTC, datetime
from typing import cast

from app.core.constants import SessionStatus
from app.core.redis import redis_client
from app.services.config_watcher import get_trust_config
from app.utils.totp_validator import TOTPValidator

logger = logging.getLogger(__name__)

STUDENT_SCANNED_PREFIX = "student_scanned:"
SESSION_PREFIX = "session:"
ROSTER_PREFIX = "roster:"
DEVICES_PREFIX = "devices:"
PRESENT_STUDENTS_PREFIX = "present_students:"
RATE_LIMIT_PREFIX = "rate_limit:scan:"

DEFAULT_GPS_RADIUS_METERS = 50
ACCEPT_TRUST_THRESHOLD = 60
SCAN_LOCK_TTL_SECONDS = 3600
RATE_LIMIT_WINDOW = 10
RATE_LIMIT_MAX_SCANS = 3

EARTH_RADIUS_METERS = 6_371_000

MINIMUM_SIGNATURE_VERSION = "2.0.0"


def _version_gte(version: str | None, minimum: str) -> bool:
    """Check if version >= minimum using MAJOR.MINOR.PATCH comparison."""
    if not version:
        return False
    try:
        v_parts = [int(x) for x in version.split(".")]
        m_parts = [int(x) for x in minimum.split(".")]
        for v, m in zip(v_parts, m_parts):
            if v > m:
                return True
            if v < m:
                return False
        return len(v_parts) >= len(m_parts)
    except (ValueError, TypeError):
        return False


def _haversine_distance(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlng / 2) ** 2
    )
    return EARTH_RADIUS_METERS * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _reject(error_code: str, student_id: str, trust_score: int = 0, message: str = "") -> dict:
    return {
        "status": "rejected",
        "student_id": student_id,
        "trust_score": trust_score,
        "error_code": error_code,
        "message": message or error_code.lower().replace("_", " ").capitalize(),
    }


class StudentScanService:

    @staticmethod
    async def process_scan(
        student_id: str,
        session_id: str,
        qr_token: str,
        gps_lat: float,
        gps_lng: float,
        device_fingerprint: str,
        is_mocked: bool,
        current_timestamp_ms: int | None = None,
        is_rooted: bool = False,
        signature: str | None = None,
        nonce: str | None = None,
        platform: str | None = None,
        monotonic_timestamp_ms: int | None = None,
        reboot_seq: int | None = None,
        was_offline: bool = False,
        client_version: str | None = None,
        signed_payload_string: str | None = None,
        t3_lat: float | None = None,
        t3_lng: float | None = None,
        t3_acc: float | None = None,
        pedometer_delta: int | None = None,
        shadow_trail: list[dict] | None = None,
    ) -> dict:
        """
        Process a student QR scan through the four-gate Trust Engine (v6.2).

        Args:
            student_id: Authenticated student UID (from JWT).
            session_id: Active session ID.
            qr_token: Signed timestamp payload: "timestamp|HMAC-SHA256".
            gps_lat, gps_lng: Student-reported GPS coordinates.
            device_fingerprint: Hardware fingerprint from the student device.
            is_mocked: Integrity flag from the device (true if GPS mocked).
            current_timestamp_ms: Optional edge-captured ingress timestamp.
            is_rooted: True if the device reports rooted/jailbroken status.
            signature: ECDSA signature (hex, DER) for Gate 0 verification.
            nonce: Cryptographic nonce used in the canonical payload.
            platform: "android" or "ios" — determines monotonic tolerance.
            monotonic_timestamp_ms: Device monotonic clock value at scan time.
            reboot_seq: Device reboot counter.
            was_offline: True if scan was captured offline.

        Returns:
            Dict with status (present | already_present | rejected | pending_audit),
            trust_score, flags, and message.
        """
        if not redis_client:
            logger.error("Redis unavailable — scan rejected for %s", student_id)
            return _reject("SERVICE_UNAVAILABLE", student_id, message="Scan service temporarily unavailable")

        lock_key = f"{STUDENT_SCANNED_PREFIX}{session_id}:{student_id}"

        # ── Gate 0: Keystore Signature Verification (Hardware Proof) ──────
        # Before touching any session data, verify the scan payload was signed
        # by the student's hardware-backed private key.
        #
        # Version enforcement: app >= 2.0.0 MUST provide a valid signature.
        # This closes the "Legacy Downgrade" attack — a hacker cannot simply
        # omit the signature fields to bypass Gate 0.
        gate0_required = _version_gte(client_version, MINIMUM_SIGNATURE_VERSION)
        signature_provided = bool(signature and signed_payload_string)

        if gate0_required and not signature_provided:
            logger.warning(
                "Gate 0 MANDATORY: student=%s version=%s — signature required",
                student_id, client_version,
            )
            return _reject("SIGNATURE_REQUIRED", student_id, message="App v2.0.0+ must provide hardware signature")

        if signature_provided:
            from app.services.keystore_service import KeystoreService
            sig_valid = await KeystoreService.verify_scan_signature_from_string(
                roll_number=student_id,
                signed_payload_string=signed_payload_string,
                signature_hex=signature,
            )
            if not sig_valid:
                logger.warning(
                    "Gate 0 FAILED: student=%s sig=INVALID",
                    student_id,
                )
                return _reject("SIG_INVALID", student_id, message="Hardware signature does not match enrolled key")

            fields_valid, reason = KeystoreService.validate_signed_payload_fields(
                signed_payload_string=signed_payload_string,
                session_id=session_id,
                roll_number=student_id,
                nonce=nonce,
                gps_lat=gps_lat,
                gps_lng=gps_lng,
                monotonic_timestamp_ms=monotonic_timestamp_ms,
                platform=platform,
            )
            if not fields_valid:
                logger.warning(
                    "Gate 0 FIELD MISMATCH: student=%s reason=%s",
                    student_id, reason,
                )
                return _reject("SIG_INVALID", student_id, message=f"Signed payload field mismatch: {reason}")

            logger.info("Gate 0 PASSED: student=%s", student_id)
        elif not gate0_required:
            logger.warning(
                "Gate 0 SKIPPED: student=%s version=%s (pre-2.0.0 legacy client)",
                student_id, client_version,
            )

        # ── Gate 1: Cryptographic Integrity & Temporal Aperture ──────────
        # Before Titan looks at who the student is, it verifies the payload
        # is mathematically legitimate and fresh. This is pure CPU math
        # (plus one Redis HGETALL for the session HSET).

        from app.core.session_cache import get_session_hset

        session = await get_session_hset(session_id, redis_client)
        if not session:
            logger.warning("Session %s not found in Redis for student %s", session_id, student_id)
            return _reject("SESSION_NOT_FOUND", student_id, message="Session not found or not yet activated")

        half1 = session.get("session_secret_half1")
        hw_id = session.get("hardware_id")
        if not half1 or not hw_id:
            return _reject("SESSION_INCOMPLETE", student_id, message="Session missing cryptographic key")
        session_secret = TOTPValidator.derive_full_secret(half1, hw_id)

        logger.info("Gate 1: session=%s half1_found=%s hw_id_found=%s",
                     session_id, bool(half1), bool(hw_id))
        qr_valid = TOTPValidator.validate_token(
            session_secret, qr_token,
            current_timestamp_ms=current_timestamp_ms,
        )
        if not qr_valid:
            logger.warning("Gate 1 REJECTED: student=%s qr_token=%s...", student_id, qr_token[:30])
            return _reject("QR_EXPIRED", student_id, message="QR Code expired. Please scan the board again.")
        logger.info("Gate 1 PASSED: student=%s", student_id)

        # ── Rate limit (after crypto, before further I/O) ────────────────
        rate_key = f"{RATE_LIMIT_PREFIX}{student_id}"
        _raw_count = await redis_client.incr(rate_key)
        window_count = cast(int, _raw_count)
        if window_count == 1:
            await redis_client.expire(rate_key, RATE_LIMIT_WINDOW)
        if window_count > RATE_LIMIT_MAX_SCANS:
            logger.warning("Rate limited: student=%s (%d in %ds)", student_id, window_count, RATE_LIMIT_WINDOW)
            return _reject("RATE_LIMITED", student_id, message="Too many scan attempts. Wait a few seconds.")

        # ── Gate 2: Zero-Trust Hardware Binding ──────────────────────────
        # The math is perfect and the timestamp is fresh.  Now verify the
        # device belongs to the student and is not compromised.

        # 2a. Rooted device check — hard veto
        if is_rooted:
            logger.warning("ROOTED DEVICE REJECTED: student=%s", student_id)
            return _reject("DEVICE_ROOTED", student_id, message="Rooted/jailbroken devices are not allowed")

        # 2b. OS integrity — GPS mocking detection
        if is_mocked:
            logger.warning("Gate 2b REJECTED: student=%s is_mocked=True", student_id)
            return _reject("DEVICE_MOCKED", student_id, message="Mock location detected. Trust score too low.")

        # 2c. Fingerprint check — does the hardware match the registered device?
        _raw_fp = await redis_client.hget(f"{DEVICES_PREFIX}{session_id}", student_id)
        expected_fingerprint = cast(str | None, _raw_fp)
        if expected_fingerprint is None:
            if was_offline and not await redis_client.exists(f"{DEVICES_PREFIX}{session_id}"):
                device_match = True
            else:
                logger.warning("Gate 2c REJECTED: student=%s device not in devices:%s", student_id, session_id)
                return _reject("DEVICE_UNREGISTERED", student_id, message="No registered device for this student")
        else:
            device_match = expected_fingerprint == device_fingerprint
        if not device_match:
            logger.warning("Gate 2c REJECTED: student=%s expected=%s got=%s",
                            student_id, expected_fingerprint, device_fingerprint)
            return _reject("DEVICE_MISMATCH", student_id, message="Device fingerprint does not match registered device")
        logger.info("Gate 2 PASSED: student=%s device=%s", student_id, device_fingerprint)

        # 2d. Monotonic Clock Verification — detect time tampering
        if monotonic_timestamp_ms is not None and platform and reboot_seq is not None:
            from app.services.monotonic_service import MonotonicService
            monotonic_result = await MonotonicService.verify(
                roll_number=student_id,
                monotonic_timestamp_ms=monotonic_timestamp_ms,
                reboot_seq=reboot_seq,
                platform=platform,
                ingress_time_ms=current_timestamp_ms or int(time.time() * 1000),
                client_timestamp_ms=int(time.time() * 1000),
                was_offline=was_offline,
            )
            if not monotonic_result.get("valid", False):
                logger.warning(
                    "Monotonic clock drift: student=%s drift=%.0fms tol=%.0fms",
                    student_id, monotonic_result.get("drift_ms", 0), monotonic_result.get("tolerance_ms", 0),
                )
                return _reject("MONOTONIC_DRIFT", student_id, message="Clock drift detected. Sync your device time.")

        # ── Gate 3: Spatial Verification (Geofence) ──────────────────────
        live_cfg = await get_trust_config()
        classroom_lat = float(session["lat"]) if session.get("lat") else None
        classroom_lng = float(session["lng"]) if session.get("lng") else None
        gps_radius = (
            int(session["radius"])
            if session.get("radius")
            else live_cfg.get("gps_geofence_radius_meters", 200)
        )
        gps_distance: float | None = None
        gps_valid = True
        if classroom_lat is not None and classroom_lng is not None:
            gps_distance = _haversine_distance(
                gps_lat, gps_lng, classroom_lat, classroom_lng,
            )
            gps_valid = gps_distance <= gps_radius

        if gps_distance is not None:
            logger.info("Gate 3: student=%s dist=%.1fm radius=%dm valid=%s",
                         student_id, gps_distance, gps_radius, gps_valid)
        else:
            logger.info("Gate 3: student=%s geofence=unconfigured (no lat/lng in session)", student_id)
        if not gps_valid:
            logger.warning("Gate 3 REJECTED: student=%s dist=%.1fm > radius=%dm",
                            student_id, gps_distance, gps_radius)
            return _reject("LOCATION_OUTSIDE_GEOFENCE", student_id, message="You are outside the classroom geofence")

        # ── Gate 3.5: T-3 Anchor Stillness Verification ───────────────────
        # If the student provided a T-3 anchor (GPS from ~3 minutes ago),
        # verify they haven't teleported — current GPS must be within a
        # plausible distance of the anchor point.
        t3_teleport_threshold_meters = 1000
        t3_freshness_max_seconds = 300
        t3_still_valid = True
        if t3_lat is not None and t3_lng is not None and t3_acc is not None:
            if t3_acc < 100 and t3_lat != 0.0 and t3_lng != 0.0:
                t3_distance = _haversine_distance(gps_lat, gps_lng, t3_lat, t3_lng)
                if t3_distance > t3_teleport_threshold_meters:
                    logger.warning(
                        "Gate 3.5 T3 TELEPORT: student=%s dist=%.0fm (max %dm)",
                        student_id, t3_distance, t3_teleport_threshold_meters,
                    )
                    return _reject("LOCATION_TELEPORT", student_id, message="GPS position discontinuity detected")
                if t3_distance > t3_teleport_threshold_meters * 0.5:
                    t3_still_valid = False
                else:
                    logger.info("Gate 3.5 PASSED: student=%s t3_dist=%.0fm", student_id, t3_distance)
            else:
                logger.info("Gate 3.5 SKIPPED: student=%s (low acc or zero anchor)", student_id)
        else:
            logger.info("Gate 3.5 SKIPPED: student=%s (no T-3 anchor)", student_id)

        # ── Trust Score ──────────────────────────────────────────────────
        score = 100
        flags: list[str] = []
        if gps_distance is not None and gps_distance > gps_radius * 0.5:
            score -= 10
            flags.append("GPS_NEAR_EDGE")

        # Offline score cap — quarantined at max 69
        if was_offline:
            score = min(score, 69)
            flags.append("OFFLINE_SCAN")

        # ── Idempotency lock (SETNX) — double-scan prevention ────────────
        locked = await redis_client.setnx(lock_key, "1")
        if not locked:
            return {
                "status": "already_present",
                "student_id": student_id,
                "trust_score": score,
                "flags": flags,
                "message": "Already marked present",
            }
        await redis_client.expire(lock_key, SCAN_LOCK_TTL_SECONDS)

        # ── SADD — crash-proof presence tracking ─────────────────────────
        try:
            await redis_client.sadd(f"{PRESENT_STUDENTS_PREFIX}{session_id}", student_id)
        except Exception as e:
            logger.warning("SADD failed for %s/%s: %s", session_id, student_id, e)

        # ── Auto-completion check (SCARD vs expected_count) ──────────────
        try:
            expected_count = int(session.get("expected_count", 0))
            if expected_count > 0:
                current_count = cast(int, await redis_client.scard(
                    f"{PRESENT_STUDENTS_PREFIX}{session_id}"
                ))
                if current_count >= expected_count:
                    __import__("asyncio").create_task(
                        _end_session(session_id)
                    )
        except Exception as e:
            logger.warning("Auto-completion check failed for %s: %s", session_id, e)

        # ── Determine final status ──────────────────────────────────────
        if was_offline:
            final_status = "pending_audit"
        elif score >= 90:
            final_status = "present"
        else:
            final_status = "present"

        # ── Write PendingAudit Firestore record (offline scans only) ────
        if final_status == "pending_audit":
            try:
                from app.core.firebase import SERVER_TIMESTAMP, db
                pending_id = f"{student_id}_{session_id}"
                await db.collection("PendingAudit").document(pending_id).set({
                    "student_id": student_id,
                    "session_id": session_id,
                    "status": "PENDING_AUDIT",
                    "trust_score": score,
                    "flags": flags,
                    "device_fingerprint": device_fingerprint,
                    "scan_coordinates": {"lat": gps_lat, "lng": gps_lng},
                    "gps_distance_meters": gps_distance,
                    "gps_valid": gps_valid,
                    "device_match": device_match,
                    "is_mocked": is_mocked,
                    "is_rooted": is_rooted,
                    "was_offline": True,
                    "gate0_signed": signature is not None,
                    "signature": signature,
                    "nonce": nonce,
                    "platform": platform,
                    "monotonic_timestamp_ms": monotonic_timestamp_ms,
                    "reboot_seq": reboot_seq,
                    "client_timestamp_ms": current_timestamp_ms,
                    "verified_by": "v2_fast_scan",
                    "recorded_at": SERVER_TIMESTAMP,
                    "recorded_at_ms": int(time.time() * 1000),
                })
                logger.info("PendingAudit record written for %s / %s", student_id, session_id)
            except Exception as e:
                logger.error("Failed to write PendingAudit for %s/%s: %s", session_id, student_id, e)

        # ── Push audit payload to durable queue ──────────────────────────
        audit_payload = {
            "student_id": student_id,
            "session_id": session_id,
            "timestamp": time.time(),
            "device_id": device_fingerprint,
            "scan_coordinates": {"lat": gps_lat, "lng": gps_lng},
            "validation_method": "QR_TOTP_V6_2",
            "qr_valid": True,
            "gps_distance_meters": gps_distance,
            "gps_valid": gps_valid,
            "device_match": device_match,
            "trust_score": score,
            "flags": flags,
            "is_mocked": is_mocked,
            "is_rooted": is_rooted,
            "was_offline": was_offline,
            "gate0_signed": signature is not None,
            "verified_by": "v2_fast_scan",
            "recorded_at": time.time(),
        }
        try:
            await redis_client.lpush("attendance_audit_queue", json.dumps(audit_payload))
        except Exception as e:
            logger.error("Failed to enqueue audit for %s/%s: %s", session_id, student_id, e)
            __import__("asyncio").create_task(
                _write_attendance_audit_direct(
                    session_id=session_id,
                    student_id=student_id,
                    device_fingerprint=device_fingerprint,
                    gps_lat=gps_lat,
                    gps_lng=gps_lng,
                    qr_valid=True,
                    gps_distance=gps_distance,
                    gps_valid=gps_valid,
                    device_match=device_match,
                    trust_score=score,
                    flags=flags,
                    is_mocked=is_mocked,
                )
            )

        logger.info(
            "Scan OK: %s in %s (status=%s trust=%d, flags=%s)",
            student_id, session_id, final_status, score, flags,
        )

        return {
            "status": final_status,
            "student_id": student_id,
            "trust_score": score,
            "flags": flags,
            "message": "Attendance marked successfully" if final_status == "present"
                       else "Attendance recorded (pending audit review)",
        }


async def _end_session(session_id: str) -> None:
    """Background task: end a fully attended session."""
    try:
        from app.services.active_sessions_service import ActiveSessionsService
        await ActiveSessionsService.end_active_session(session_id, completion_status=SessionStatus.COMPLETED)
        logger.info("Session %s auto-ended (full attendance)", session_id)
    except Exception as e:
        logger.error("Failed to auto-end session %s: %s", session_id, e)


async def _write_attendance_audit_direct(
    session_id: str,
    student_id: str,
    device_fingerprint: str,
    gps_lat: float,
    gps_lng: float,
    qr_valid: bool,
    gps_distance: float | None,
    gps_valid: bool | None,
    device_match: bool,
    trust_score: int,
    flags: list[str],
    is_mocked: bool,
) -> None:
    """Write attendance to Firestore (fallback path)."""
    try:
        from app.core.firebase import SERVER_TIMESTAMP, db

        audit_id = f"{student_id}_{session_id}"
        record = {
            "student_id": student_id,
            "session_id": session_id,
            "timestamp": SERVER_TIMESTAMP,
            "device_id": device_fingerprint,
            "scan_coordinates": {"lat": gps_lat, "lng": gps_lng},
            "validation_method": "QR_TOTP",
            "status": "present",
            "qr_valid": qr_valid,
            "gps_distance_meters": gps_distance,
            "gps_valid": gps_valid,
            "device_match": device_match,
            "is_mocked": is_mocked,
            "trust_score": trust_score,
            "flags": flags,
            "verified_by": "v2_fast_scan",
            "recorded_at": SERVER_TIMESTAMP,
        }
        batch = db.batch()
        batch.set(
            db.collection("student_attendance").document(audit_id),
            record,
            merge=True,
        )

        # Reactive UI subcollection: ActiveSessions/{session_id}/attendees/{student_id}
        # REMOVED for cost optimization (P0). Using WebSocket broadcast instead.
        # batch.set(...)

        # Audit trail: classes/{course_id}/sessions/{session_id}/attendance/{student_id}
        # REMOVED for cost optimization (P0).

        await batch.commit()
        
        # Real-time UI notification via WebSocket (Zero-Cost)
        try:
            from app.services.websocket_manager import manager
            await manager.broadcast_to_room(
                room_id=f"session_{session_id}",
                message={
                    "type": "ATTENDANCE_MARKED",
                    "student_id": student_id,
                    "status": "PRESENT",
                    "trust_score": trust_score,
                    "recorded_at": datetime.now(UTC).isoformat(),
                }
            )
        except Exception as e:
            logger.warning("WebSocket broadcast failed for scan %s: %s", student_id, e)

        logger.debug(
            "Audit written: %s in session %s (trust=%d)",
            student_id, session_id, trust_score,
        )
    except Exception as e:
        logger.error(
            "Failed to write audit for %s/%s: %s",
            student_id, session_id, e,
        )
