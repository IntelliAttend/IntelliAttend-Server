"""Student Scan Service — Redis Fast-Path QR Validation (v6.2)

Process a student QR scan through the four-gate Trust Engine:

Gate 0 — Signed Payload (v2.0.0+ clients only)
Gate 1 — TOTP Validation (QR freshness)
Gate 2 — Rate limit + Proxy detection + Device match + Integrity
Gate 3 — GPS geofence + monotonic drift + offline + pedometer + Play Integrity + trust scoring
Gate 3.5 — T-3 anchor distance validation
"""

import json
import logging
import math
import time
from datetime import UTC, datetime
from typing import cast

from app.core import redis as redis_core
from app.core.constants import SessionStatus
from app.services.infra.config_watcher import get_trust_config
from app.utils.totp_validator import TOTPValidator

logger = logging.getLogger(__name__)

STUDENT_SCANNED_PREFIX = "student_scanned:"
SESSION_PREFIX = "session:"
ROSTER_PREFIX = "roster:"
DEVICES_PREFIX = "devices_cache:"
PRESENT_STUDENTS_PREFIX = "present_students:"
RATE_LIMIT_PREFIX = "rate_limit:scan:"
PROXY_BIND_PREFIX = "proxy:bind:"
PROXY_STUDENT_PREFIX = "proxy:student:"

DEFAULT_GPS_RADIUS_METERS = 50
ACCEPT_TRUST_THRESHOLD = 30
SCAN_LOCK_TTL_SECONDS = 30
RATE_LIMIT_WINDOW = 10
RATE_LIMIT_MAX_SCANS = 10
EARTH_RADIUS_METERS = 6_371_000
MINIMUM_SIGNATURE_VERSION = "2.0.0"
PROXY_TTL_SECONDS = 3600


def _version_gte(version: str | None, minimum: str) -> bool:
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


def _haversine_distance(
    lat1: float, lng1: float, lat2: float, lng2: float
) -> float:
    d_lat = math.radians(lat2 - lat1)
    d_lng = math.radians(lng2 - lng1)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(d_lng / 2) ** 2
    )
    return EARTH_RADIUS_METERS * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _reject(
    error_code: str,
    student_id: str,
    trust_score: int,
    message: str | None = None,
) -> dict:
    return {
        "status": "rejected",
        "student_id": student_id,
        "trust_score": trust_score,
        "error_code": error_code,
        "message": message
        or error_code.lower().replace("_", " ").capitalize(),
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
        is_mocked: bool = False,
        gps_accuracy: float = 10.0,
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
        shadow_trail: str | list | None = None,
        integrity_token: str | None = None,
        integrity_nonce: str | None = None,
        redis_down: bool = False,
        lock_key: str = "",
    ) -> dict:
        if current_timestamp_ms is None:
            current_timestamp_ms = int(time.time() * 1000)
        redis_down = redis_core.redis_client is None


        if redis_down:
            logger.warning("Redis DOWN — scan will use Firestore fallback for %s", student_id)

        lock_key = f"{STUDENT_SCANNED_PREFIX}{session_id}:{student_id}"

        gate0_required = _version_gte(client_version, MINIMUM_SIGNATURE_VERSION)
        signature_provided = bool(signature and signed_payload_string)

        if gate0_required and not signature_provided:
            logger.event("GATE_0", result="MANDATORY", student_id=student_id, version=client_version)
            return _reject(
                "SIGNATURE_REQUIRED",
                student_id,
                0,
                "App v2.0.0+ must provide hardware signature",
            )

        if signature_provided and gate0_required:
            from app.services.security.keystore_service import KeystoreService

            sig_valid = await KeystoreService().verify_scan_signature_from_string(
                student_id=student_id,
                signed_payload=signed_payload_string,
                signature=signature,
            )
            if not sig_valid:
                logger.event("GATE_0", result="FAILED", student_id=student_id, error_code="SIG_INVALID")
                return _reject(
                    "SIG_INVALID",
                    student_id,
                    0,
                    "Hardware signature does not match enrolled key",
                )

            fields_valid, reason = (
                KeystoreService.validate_signed_payload_fields(
                    signed_payload=signed_payload_string,
                    session_id=session_id,
                    student_id=student_id,
                    nonce=nonce,
                    gps_lat=gps_lat,
                    gps_lng=gps_lng,
                    monotonic_timestamp_ms=monotonic_timestamp_ms,
                    platform=platform,
                )
            )
            if not fields_valid:
                logger.event("GATE_0", result="FIELD_MISMATCH", student_id=student_id, reason=reason)
                return _reject(
                    "SIG_INVALID",
                    student_id,
                    0,
                    f"Signed payload field mismatch: {reason}",
                )

            logger.event("GATE_0", result="PASSED", student_id=student_id)
        else:
            reason = (
                "pre-2.0.0 legacy client"
                if not client_version
                else f"version={client_version} not required"
            )
            logger.event("GATE_0", result="SKIPPED", student_id=student_id, reason=reason)

        from app.core.session_cache import get_session_hset

        session = await get_session_hset(session_id, redis_core.redis_client)
        if not session and redis_down:
            logger.warning(
                "Redis down — fetching session %s from Firestore fallback",
                session_id,
            )
            try:
                from app.core.firebase import db

                session_doc = await db.collection("sessions").document(session_id).get()
                if session_doc.exists:
                    session = session_doc.to_dict()
            except Exception as e:
                logger.error(
                    "Firestore fallback failed for session %s: %s",
                    session_id,
                    e,
                )

        if not session:
            logger.warning("Session %s not found for student %s (offline=%s)", session_id, student_id, was_offline)
            if was_offline:
                try:
                    from app.services.attendance.pending_scans_service import PendingScansService
                    buffer_payload = {
                        "qr_token": qr_token,
                        "gps_coords": {"lat": gps_lat, "lng": gps_lng, "acc": gps_accuracy},
                        "device_fingerprint_hash": device_fingerprint,
                        "timestamp": current_timestamp_ms,
                        "is_mocked": is_mocked,
                        "is_rooted": is_rooted,
                        "client_version": client_version,
                        "signature": signature,
                        "nonce": nonce,
                        "platform": platform,
                        "monotonic_timestamp_ms": monotonic_timestamp_ms,
                        "reboot_seq": reboot_seq,
                        "signed_payload_string": signed_payload_string,
                        "t3_lat": t3_lat,
                        "t3_lng": t3_lng,
                        "t3_acc": t3_acc,
                        "pedometer_delta": pedometer_delta,
                        "shadow_trail": shadow_trail,
                        "integrity_token": integrity_token,
                        "integrity_nonce": integrity_nonce,
                    }
                    await PendingScansService().buffer_scan(student_id, session_id, buffer_payload)
                except Exception as buf_err:
                    logger.error("Failed to buffer orphaned scan for %s: %s", student_id, buf_err)
            return _reject(
                "SESSION_NOT_FOUND",
                student_id,
                0,
                "Session not found or not yet activated",
            )

        half1 = session.get("session_secret_half1")
        hw_id = session.get("hardware_id")
        if not half1 or not hw_id:
            return _reject(
                "SESSION_INCOMPLETE",
                student_id,
                0,
                "Session missing cryptographic key",
            )

        session_secret = TOTPValidator.derive_full_secret(half1, hw_id)

        logger.info(
            "Gate 1: session=%s half1_found=%s hw_id_found=%s",
            session_id,
            bool(half1),
            bool(hw_id),
        )

        qr_valid = TOTPValidator.validate_token(
            secret=session_secret,
            token=qr_token,
            current_timestamp_ms=current_timestamp_ms,
        )

        if not qr_valid:
            logger.event("GATE_1", result="REJECTED", student_id=student_id, error_code="QR_EXPIRED")
            return _reject(
                "QR_EXPIRED",
                student_id,
                0,
                "QR Code expired. Please scan the board again.",
            )

        logger.event("GATE_1", result="PASSED", student_id=student_id)

        if redis_down:
            logger.warning("Rate limit skipped — Redis unavailable")
        else:
            try:
                _raw_count = await redis_core.redis_client.incr(
                    f"{RATE_LIMIT_PREFIX}{student_id}"
                )
                window_count = cast(int, _raw_count)
                if window_count == 1:
                    await redis_core.redis_client.expire(
                        f"{RATE_LIMIT_PREFIX}{student_id}", RATE_LIMIT_WINDOW
                    )
                if window_count > RATE_LIMIT_MAX_SCANS:
                    logger.event("RATE_LIMIT", result="REJECTED", student_id=student_id, window_count=window_count, window_seconds=RATE_LIMIT_WINDOW)
                    return _reject(
                        "RATE_LIMITED",
                        student_id,
                        0,
                        "Too many scan attempts. Wait a few seconds.",
                    )
            except Exception as e:
                logger.warning(
                    "Rate limit check failed for %s: %s — allowing scan",
                    student_id,
                    e,
                )

        if redis_down:
            logger.warning(
                "Redis DOWN — using Firestore proxy fallback for %s",
                student_id,
            )
            try:
                from app.core.firebase import db
                from google.cloud.firestore import FieldFilter

                query = (
                    db.collection("student_attendance")
                    .where(FieldFilter("session_id", "==", session_id))
                    .where(FieldFilter("device_fingerprint", "==", device_fingerprint))
                    .limit(2)
                )
                async for doc in query.stream():
                    doc_data = doc.to_dict()
                    if doc_data.get("student_id") != student_id:
                        logger.event("PROXY_DETECTED", result="REJECTED", session_id=session_id, device=device_fingerprint, claimed_by=student_id, found_for=doc_data.get("student_id"))
                        import asyncio

                        asyncio.create_task(
                            _trigger_proxy_suspension(
                                student_id, session_id, device_fingerprint
                            )
                        )
                        return _reject(
                            "PROXY_ATTEMPT",
                            student_id,
                            0,
                            "Device already used by another student"
                            " — possible QR token proxy",
                        )
            except Exception as e:
                logger.warning(
                    "Firestore proxy fallback failed for %s/%s: %s — allowing scan",
                    session_id,
                    student_id,
                    e,
                )
        else:
            proxy_result = await _check_proxy_broadcast(
                session_id, student_id, device_fingerprint
            )
            if proxy_result is not None:
                return proxy_result

        device_match = False
        expected_fingerprint: str | None = None

        if redis_down:
            logger.warning(
                "Redis down — checking device fingerprint via Firestore for %s",
                student_id,
            )
            try:
                from app.core.firebase import db

                user_doc = await db.collection("users").document(student_id).get()
                if user_doc.exists:
                    expected_fingerprint = user_doc.to_dict().get("device_fingerprint")
            except Exception as e:
                logger.warning(
                    "Firestore device lookup failed for %s: %s — allowing scan with flag",
                    student_id,
                    e,
                )
        else:
            section_id = session.get("section_id", "")
            _raw_fp = await redis_core.redis_client.hget(
                f"devices:{session_id}",
                student_id,
            )
            if _raw_fp is None:
                _raw_fp = await redis_core.redis_client.hget(
                    f"{DEVICES_PREFIX}{section_id}",
                    student_id,
                )
            expected_fingerprint = cast(str | None, _raw_fp)

            if expected_fingerprint is None:
                if was_offline and (
                    await redis_core.redis_client.exists(f"devices:{session_id}")
                    or await redis_core.redis_client.exists(f"{DEVICES_PREFIX}{section_id}")
                ):
                    device_match = True
                else:
                    logger.event("GATE_2c", result="REJECTED", student_id=student_id, error_code="DEVICE_UNREGISTERED", section_id=section_id)
                    return _reject(
                        "DEVICE_UNREGISTERED",
                        student_id,
                        0,
                        "No registered device for this student",
                    )

        if expected_fingerprint is not None:
            device_match = expected_fingerprint == device_fingerprint

        if not device_match and not redis_down:
            logger.event("GATE_2c", result="REJECTED", student_id=student_id, error_code="DEVICE_MISMATCH", expected=expected_fingerprint, got=device_fingerprint)
            return _reject(
                "DEVICE_MISMATCH",
                student_id,
                0,
                "Device fingerprint does not match registered device",
            )

        logger.event("GATE_2", result="PASSED", student_id=student_id, device=device_fingerprint)

        if is_rooted:
            logger.event("GATE_2b", result="REJECTED", student_id=student_id, error_code="DEVICE_ROOTED")
            return _reject(
                "DEVICE_ROOTED",
                student_id,
                0,
                "Rooted/jailbroken devices are not allowed",
            )

        if is_mocked:
            logger.event("GATE_2b", result="REJECTED", student_id=student_id, error_code="DEVICE_MOCKED")
            return _reject(
                "DEVICE_MOCKED",
                student_id,
                0,
                "Mock location detected. Trust score too low.",
            )

        from app.services.security.integrity_nonce_service import (
            IntegrityNonceService,
        )
        from app.services.security.play_integrity_service import (
            PlayIntegrityService,
        )

        trust_config = await get_trust_config()

        nonce_valid = True
        integrity_valid = True
        play_integrity_required = trust_config.get("play_integrity_required", False)

        if integrity_nonce and nonce:
            nonce_valid = await IntegrityNonceService.consume_nonce(integrity_nonce, student_id)
            if not nonce_valid:
                logger.event("INTEGRITY_NONCE", result="REJECTED", student_id=student_id)
                return _reject(
                    "INTEGRITY_NONCE_REJECTED",
                    student_id,
                    0,
                    "Integrity nonce was not issued by server or already used",
                )

        if integrity_token:
            result_dict = await PlayIntegrityService.validate_integrity_token(
                token=integrity_token,
                expected_nonce=nonce or "",
                student_id=student_id,
                session_id=session_id,
            )
            token_valid = result_dict.get("valid") if isinstance(result_dict, dict) else False
            if not token_valid:
                reason = result_dict.get("reason", "Unknown") if isinstance(result_dict, dict) else "Unknown"
                logger.event("INTEGRITY_PLAY", result="FAILED", student_id=student_id, reason=reason)
                integrity_valid = False

        if not integrity_valid:
            if play_integrity_required:
                logger.event("INTEGRITY_PLAY", result="REJECTED", student_id=student_id)
                return _reject(
                    "INTEGRITY_CHECK_FAILED",
                    student_id,
                    0,
                    "Google Play Integrity check failed",
                )

        monotonic_soft_fail = False
        monotonic_hard_reject = False
        monotonic_drift = 0

        from app.services.system.monotonic_service import MonotonicService

        if monotonic_timestamp_ms and reboot_seq is not None:
            tolerance_ms = trust_config.get("monotonic_tolerance_ms", 5000)
            result = await MonotonicService().verify(
                student_id=student_id,
                device_fingerprint=device_fingerprint,
                monotonic_timestamp_ms=monotonic_timestamp_ms,
                reboot_seq=reboot_seq,
                tolerance_ms=tolerance_ms,
            )
            if result.get("verdict") == "hard_reject":
                monotonic_drift = result.get("drift_ms", 0)
                monotonic_hard_reject = True
                logger.event("GATE_3_MONOTONIC", result="HARD_REJECT", student_id=student_id, drift_ms=monotonic_drift, tolerance_ms=tolerance_ms)
                return _reject(
                    "MONOTONIC_DRIFT",
                    student_id,
                    0,
                    f"Clock drift detected. Sync your device time.",
                )
            elif result.get("verdict") == "soft_fail":
                monotonic_drift = result.get("drift_ms", 0)
                monotonic_soft_fail = True
                logger.event("GATE_3_MONOTONIC", result="SOFT_FAIL", student_id=student_id, drift_ms=monotonic_drift, tolerance_ms=tolerance_ms)

        score = trust_config.get("starting_score", 100)
        flags: list[str] = []
        if redis_down:
            flags.append("REDIS_UNAVAILABLE")
        gps_radius_raw = session.get("gps_radius_meters") or session.get("radius")
        gps_radius_meters = int(gps_radius_raw) if gps_radius_raw is not None else DEFAULT_GPS_RADIUS_METERS

        session_lat_raw = session.get("gps_latitude") or session.get("lat1") or session.get("lat")
        session_lng_raw = session.get("gps_longitude") or session.get("lng1") or session.get("lng")
        session_lat = float(session_lat_raw) if session_lat_raw is not None else None
        session_lng = float(session_lng_raw) if session_lng_raw is not None else None
        geofence_radius = trust_config.get(
            "effective_radius", gps_radius_meters
        )

        gps_distance: float | None = None
        gps_valid = False

        if session_lat is not None and session_lng is not None:
            if gps_lat is not None and gps_lng is not None:
                gps_distance = _haversine_distance(
                    session_lat, session_lng, gps_lat, gps_lng
                )
                gps_valid = gps_distance <= geofence_radius

            if gps_distance is not None and gps_distance > geofence_radius:
                logger.event("GATE_3", result="REJECTED", student_id=student_id, gps_distance_m=gps_distance, effective_radius_m=geofence_radius, base_radius_m=gps_radius_meters, accuracy_m=gps_accuracy)
                return _reject(
                    "LOCATION_OUTSIDE_GEOFENCE",
                    student_id,
                    0,
                    "You are outside the classroom geofence",
                )
        else:
            logger.event("GATE_3", result="UNCONFIGURED", student_id=student_id)

        logger.event("GATE_3", result="PASSED", student_id=student_id, gps_distance_m=gps_distance or 0, base_radius_m=gps_radius_meters, accuracy_m=gps_accuracy or 0, effective_radius_m=geofence_radius, gps_valid=gps_valid)

        t3_still_valid = True
        if t3_lat and t3_lng:
            t3_dist = _haversine_distance(
                session_lat or 0, session_lng or 0, t3_lat, t3_lng
            )
            t3_max_distance = trust_config.get("t3_max_distance_meters", 300)

            if t3_dist > t3_max_distance:
                logger.event("GATE_3_5", result="TELEPORT", student_id=student_id, t3_dist_m=t3_dist, max_dist_m=t3_max_distance)
                return _reject(
                    "LOCATION_TELEPORT",
                    student_id,
                    0,
                    "T-3 anchor is too far from classroom GPS",
                )
            elif t3_dist > trust_config.get("t3_soft_fail_distance_meters", 150):
                logger.event("GATE_3_5", result="SOFT_FAIL", student_id=student_id, t3_dist_m=t3_dist)
                score -= 5
                flags.append("GPS_NEAR_EDGE")
            else:
                logger.event("GATE_3_5", result="PASSED", student_id=student_id, t3_dist_m=t3_dist)
        else:
            reason = "low_accuracy" if t3_acc and t3_acc > trust_config.get("t3_max_accuracy_meters", 50) else "no_anchor"
            logger.event("GATE_3_5", result="SKIPPED", student_id=student_id, reason=reason)

        if gps_distance is not None and gps_distance > geofence_radius * 0.8:
            score -= 10
            flags.append("GPS_NEAR_EDGE")
        elif gps_accuracy and gps_accuracy > 100:
            flags.append("LOW_GPS_ACCURACY")
            if gps_accuracy > 200:
                score -= 5

        if monotonic_soft_fail:
            score -= 20
            flags.append("MONOTONIC_DRIFT")

        if was_offline:
            score = min(score, 69)
            flags.append("OFFLINE_SCAN")

        if not t3_still_valid:
            score -= 10
            flags.append("T3_ANCHOR_DISTANT")

        if pedometer_delta is not None and pedometer_delta < 10:
            score -= 15
            flags.append("STATIONARY_SCAN")

        if not integrity_valid:
            flags.append("INTEGRITY_CHECK_FAILED")
            score -= 25

        if redis_down:
            logger.warning(
                "Redis DOWN — using Firestore idempotency lock for %s",
                student_id,
            )
            try:
                from app.core.firebase import db
                from google.cloud.exceptions import Conflict

                lock_ref = db.collection("attendance_locks").document(
                    f"{session_id}_{student_id}"
                )
                await lock_ref.create(
                    {
                        "student_id": student_id,
                        "session_id": session_id,
                        "recorded_at": int(time.time() * 1000),
                    }
                )
            except Conflict:
                logger.info(
                    "Already present: %s in %s (Firestore lock)",
                    student_id,
                    session_id,
                )
                return {
                    "status": "already_present",
                    "student_id": student_id,
                    "trust_score": score,
                    "flags": flags,
                    "message": "Already marked present",
                }
            except Exception as e:
                logger.warning(
                    "Firestore idempotency lock failed for %s: %s — allowing scan",
                    student_id,
                    e,
                )
        else:
            locked = await redis_core.redis_client.setnx(lock_key, "1")
            if not locked:
                return {
                    "status": "already_present",
                    "student_id": student_id,
                    "trust_score": score,
                    "flags": flags,
                    "message": "Already marked present",
                }
            await redis_core.redis_client.expire(lock_key, SCAN_LOCK_TTL_SECONDS)
            try:
                pass
            except Exception as e:
                logger.warning(
                    "Idempotency lock failed for %s: %s — allowing scan",
                    student_id,
                    e,
                )

        if not redis_down:
            try:
                await redis_core.redis_client.sadd(
                    f"{PRESENT_STUDENTS_PREFIX}{session_id}",
                    student_id,
                )
            except Exception as e:
                logger.warning(
                    "SADD failed for %s/%s: %s",
                    session_id,
                    student_id,
                    e,
                )

            try:
                expected_count = int(session.get("expected_count", 0))
                if expected_count > 0:
                    current_count = cast(
                        int,
                        await redis_core.redis_client.scard(
                            f"{PRESENT_STUDENTS_PREFIX}{session_id}"
                        ),
                    )
                    if current_count >= expected_count:
                        logger.event(
                            "SESSION_FULL",
                            result="INFO",
                            session_id=session_id,
                            current_count=current_count,
                            expected_count=expected_count,
                        )
            except Exception as e:
                logger.warning(
                    "Auto-completion check failed for %s: %s",
                    session_id,
                    e,
                )

        final_status = "pending_audit" if was_offline else "present"

        from app.core.firebase import SERVER_TIMESTAMP, db

        evidence_id = f"{student_id}_{session_id}_{int(time.time() * 1000)}"
        evidence = {
            "student_id": student_id,
            "session_id": session_id,
            "status": final_status,
            "trust_score": score,
            "flags": flags,
            "device_fingerprint": device_fingerprint,
            "gps_latitude": gps_lat,
            "gps_longitude": gps_lng,
            "gps_accuracy_meters": gps_accuracy,
            "gps_distance_meters": gps_distance,
            "gps_radius_meters": gps_radius_meters,
            "gps_geofence_base_radius": gps_radius_meters,
            "gps_valid": gps_valid,
            "device_match": device_match,
            "qr_valid": True,
            "gate0_signed": signature is not None,
            "signature": signature,
            "signed_payload_string": signed_payload_string,
            "nonce": nonce,
            "platform": platform,
            "monotonic_timestamp_ms": monotonic_timestamp_ms,
            "reboot_seq": reboot_seq,
            "client_timestamp_ms": current_timestamp_ms,
            "client_version": client_version,
            "is_rooted": is_rooted,
            "is_mocked": is_mocked,
            "t3_lat": t3_lat,
            "t3_lng": t3_lng,
            "t3_acc": t3_acc,
            "pedometer_delta": pedometer_delta,
            "shadow_trail": shadow_trail,
            "redis_available": not redis_down,
            "was_offline": was_offline,
            "integrity_token_provided": integrity_token is not None,
            "integrity_nonce_provided": integrity_nonce is not None,
            "integrity_valid": not integrity_valid,
            "verified_by": "v2_fast_scan",
            "recorded_at": SERVER_TIMESTAMP,
            "recorded_at_ms": int(time.time() * 1000),
        }

        try:
            await db.collection("student_attendance").document(evidence_id).set(
                evidence
            )
            logger.info(
                "Attendance evidence written to Firestore for %s/%s",
                student_id,
                session_id,
            )
        except Exception as e:
            logger.error(
                "Failed to write attendance evidence for %s/%s: %s",
                session_id,
                student_id,
                e,
            )

        if redis_down:
            try:
                from app.core.firebase import SERVER_TIMESTAMP, db

                audit_id = f"{student_id}_{session_id}_{int(time.time() * 1000)}"
                audit_record = {
                    "student_id": student_id,
                    "session_id": session_id,
                    "timestamp": SERVER_TIMESTAMP,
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
                    "signature": signature,
                    "signed_payload_string": signed_payload_string,
                    "nonce": nonce,
                    "platform": platform,
                    "monotonic_timestamp_ms": monotonic_timestamp_ms,
                    "reboot_seq": reboot_seq,
                    "client_timestamp_ms": current_timestamp_ms,
                    "client_version": client_version,
                    "t3_lat": t3_lat,
                    "t3_lng": t3_lng,
                    "t3_acc": t3_acc,
                    "pedometer_delta": pedometer_delta,
                    "shadow_trail": shadow_trail,
                    "redis_down": True,
                    "verified_by": "v2_fast_scan",
                    "recorded_at": SERVER_TIMESTAMP,
                }
                await db.collection("attendance_redis_queue").document(
                    audit_id
                ).set(audit_record)
                logger.info(
                    "Redis-down audit written to Firestore for %s/%s",
                    student_id,
                    session_id,
                )
            except Exception as e:
                logger.error(
                    "Failed to write Redis-down audit for %s/%s: %s",
                    session_id,
                    student_id,
                    e,
                )
        else:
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
                await redis_core.redis_client.lpush(
                    "attendance_audit_queue",
                    json.dumps(audit_payload),
                )
            except Exception as e:
                logger.error(
                    "Failed to enqueue audit for %s/%s: %s",
                    session_id,
                    student_id,
                    e,
                )
                import asyncio

                asyncio.create_task(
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

        logger.event("SCAN_RESULT", result=final_status, student_id=student_id, session_id=session_id, trust_score=score, flags=flags, redis="DOWN" if redis_down else "UP")

        return {
            "status": final_status,
            "student_id": student_id,
            "trust_score": score,
            "flags": flags,
            "message": "Attendance marked successfully"
            if final_status == "present"
            else "Attendance recorded (pending audit review)",
        }


async def _check_proxy_broadcast(
    session_id: str, student_id: str, device_fingerprint: str
) -> dict | None:
    import time

    student_bind_key = f"proxy:student:{session_id}:{student_id}"
    session_bind_key = f"proxy:bind:{session_id}"

    try:
        existing_device = await redis_core.redis_client.get(student_bind_key)
        existing_device_str = existing_device.decode() if hasattr(existing_device, "decode") else existing_device
        if existing_device_str and existing_device_str != device_fingerprint:
            logger.event("PROXY_DETECTED", result="REJECTED", session_id=session_id, student_id=student_id, bound_device=existing_device_str, incoming_device=device_fingerprint)
            return _reject(
                "PROXY_ATTEMPT",
                student_id,
                0,
                "QR token appears to be shared — different device detected for this session",
            )

        await redis_core.redis_client.setex(
            student_bind_key, PROXY_TTL_SECONDS, device_fingerprint
        )
        await redis_core.redis_client.sadd(
            session_bind_key,
            f"{student_id}:{device_fingerprint}",
        )
        await redis_core.redis_client.expire(
            session_bind_key, PROXY_TTL_SECONDS
        )

        all_bindings = await redis_core.redis_client.smembers(session_bind_key)
        for binding in all_bindings:
            binding_str = binding.decode() if hasattr(binding, "decode") else binding
            parts = binding_str.split(":", 1)
            if len(parts) != 2:
                continue
            sid, dev = parts
            if dev == device_fingerprint and sid != student_id:
                logger.event("SHARED_DEVICE_PROXY", result="REJECTED", session_id=session_id, device=device_fingerprint, claimed_by=student_id, already_bound_to=sid)
                return _reject(
                    "PROXY_ATTEMPT",
                    student_id,
                    0,
                    "Device already used by another student"
                    " — possible QR token proxy",
                )
    except Exception as e:
        logger.warning(
            "Proxy gate check failed for %s/%s: %s — allowing scan",
            session_id,
            student_id,
            e,
        )

    return None


async def _trigger_proxy_suspension(
    student_id: str, session_id: str, device_fingerprint: str
) -> None:
    try:
        from app.core.firebase import SERVER_TIMESTAMP, db
        from app.services.security.suspicious_user_action_service import (
            SuspiciousUserActionService,
        )

        user_doc = await db.collection("users").document(student_id).get()
        uid = user_doc.to_dict().get("firebase_uid") if user_doc.exists else student_id

        await SuspiciousUserActionService.enforce(
            student_id=student_id,
            uid=uid,
            flags=["PROXY_ATTEMPT"],
            session_id=session_id,
        )

        forensic_id = (
            f"proxy_{student_id}_{session_id}_{int(__import__('time').time())}"
        )
        await db.collection("security_logs").document(forensic_id).set(
            {
                "event_type": "PROXY_ATTEMPT",
                "student_id": student_id,
                "session_id": session_id,
                "device_fingerprint": device_fingerprint,
                "severity": "HIGH",
                "recorded_at": SERVER_TIMESTAMP,
                "auto_action": "ACCOUNT_SUSPENDED",
                "details": f"QR token sharing detected across devices in session {session_id}",
            }
        )
        logger.event("PROXY_SUSPENSION", result="ENFORCED", student_id=student_id, session_id=session_id)
    except Exception as e:
        logger.error(
            "Proxy suspension failed for %s: %s",
            student_id,
            e,
        )


async def _write_attendance_audit_direct(
    session_id: str,
    student_id: str,
    device_fingerprint: str,
    gps_lat: float,
    gps_lng: float,
    qr_valid: bool,
    gps_distance: float | None,
    gps_valid: bool,
    device_match: bool,
    trust_score: int,
    flags: list[str],
    is_mocked: bool,
) -> None:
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
        await batch.commit()

        from app.services.system.websocket_manager import manager

        await manager.broadcast_to_room(
            f"session_{session_id}",
            {
                "type": "ATTENDANCE_MARKED",
                "student_id": student_id,
                "status": "PRESENT",
                "trust_score": trust_score,
                "recorded_at": datetime.now(UTC).isoformat(),
            },
        )
        logger.debug(
            "Audit written: %s in session %s (trust=%d)",
            student_id,
            session_id,
            trust_score,
        )
    except Exception as e:
        logger.error(
            "Failed to write audit for %s/%s: %s",
            student_id,
            session_id,
            e,
        )
