"""
Student Scan Service — Redis Fast-Path QR Validation (v2).

Three-Gate Trust Engine:
  Gate 1 (Crypto):      Signed timestamp payload → HMAC-SHA256 + 15s age window
  Gate 2 (Hardware):    Device fingerprint vs registered binding
  Gate 3 (Spatial):     Haversine GPS geofence

Architecture (Zero-Knowledge Courier):
  The student phone carries only {identity (JWT), GPS, device_fingerprint}.
  The server does all cryptographic TOTP math and Trust Engine evaluation
  using the pre-hydrated Redis session context.

Fast-Path Flow (minimal Redis, zero Firestore in hot path):
  1. Session rules pull (GET session:{id})          — 1 Redis op
  2. GATE 1: Signed timestamp validation            — pure CPU
  3. Rate limit (INCR)                              — 1 Redis op
  4. GATE 2: Device binding (HGET) + mocked check   — 1 Redis op
  5. GATE 3: Haversine GPS geofence                 — pure CPU
  6. Trust score bucket + GPS_NEAR_EDGE warning
  7. Idempotency lock (SETNX)                       — 1 Redis op
  8. SADD presence + auto-completion check          — 1 Redis op
  9. LPUSH audit queue (fire-and-forget)            — 1 Redis op
"""

import json
import logging
import math
import time
from typing import cast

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
    ) -> dict:
        """
        Process a student QR scan through the three-gate Trust Engine.

        Args:
            student_id: Authenticated student UID (from JWT).
            session_id: Active session ID.
            qr_token: Signed timestamp payload: "timestamp|HMAC-SHA256".
            gps_lat, gps_lng: Student-reported GPS coordinates.
            device_fingerprint: Hardware fingerprint from the student device.
            is_mocked: Integrity flag from the device (true if compromised).
            current_timestamp_ms: Optional edge-captured ingress timestamp.

        Returns:
            Dict with status (present | already_present | rejected),
            trust_score, and message.
        """
        if not redis_client:
            logger.error("Redis unavailable — scan rejected for %s", student_id)
            return _reject("SERVICE_UNAVAILABLE", student_id, message="Scan service temporarily unavailable")

        lock_key = f"{STUDENT_SCANNED_PREFIX}{session_id}:{student_id}"

        # ── Gate 1: Cryptographic Integrity & Temporal Aperture ──────────
        # Before Titan looks at who the student is, it verifies the payload
        # is mathematically legitimate and fresh. This is pure CPU math
        # (plus one Redis GET for the session_secret).

        session_raw = await redis_client.get(f"{SESSION_PREFIX}{session_id}")
        if not session_raw:
            logger.warning("Session %s not found in Redis for student %s", session_id, student_id)
            return _reject("SESSION_NOT_FOUND", student_id, message="Session not found or not yet activated")

        session = json.loads(session_raw)
        session_secret = session.get("session_secret")
        if not session_secret:
            return _reject("SESSION_INCOMPLETE", student_id, message="Session missing cryptographic key")

        # Payload unpacking: split "timestamp|hash", verify HMAC, check age
        qr_valid = TOTPValidator.validate_token(
            session_secret, qr_token,
            current_timestamp_ms=current_timestamp_ms,
        )
        if not qr_valid:
            return _reject("QR_EXPIRED", student_id, message="QR Code expired. Please scan the board again.")

        # ── Rate limit (after crypto, before further I/O) ────────────────
        # Only legitimate payloads consume rate-limit slots.  Forged payloads
        # are dropped by Gate 1 and never reach INCR.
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
        # device belongs to the student.

        # 2a. OS integrity — is the device reporting itself as compromised?
        if is_mocked:
            return _reject("DEVICE_MOCKED", student_id, message="Mock location detected. Trust score too low.")

        # 2b. Fingerprint check — does the hardware match the registered device?
        _raw_fp = await redis_client.hget(f"{DEVICES_PREFIX}{session_id}", student_id)
        expected_fingerprint = cast(str | None, _raw_fp)
        if expected_fingerprint is None:
            return _reject("DEVICE_UNREGISTERED", student_id, message="No registered device for this student")
        device_match = expected_fingerprint == device_fingerprint
        if not device_match:
            return _reject("DEVICE_MISMATCH", student_id, message="Device fingerprint does not match registered device")

        # ── Gate 3: Spatial Verification (Geofence) ──────────────────────
        # The math is right and the phone belongs to the student.
        # Are they actually in the classroom?

        live_cfg = await get_trust_config()
        classroom_lat = session.get("latitude")
        classroom_lng = session.get("longitude")
        gps_radius = session.get("gps_radius_meters") or live_cfg.get("gps_geofence_radius_meters", 50)
        gps_distance: float | None = None
        gps_valid = True
        if classroom_lat is not None and classroom_lng is not None:
            gps_distance = _haversine_distance(
                gps_lat, gps_lng, float(classroom_lat), float(classroom_lng),
            )
            gps_valid = gps_distance <= gps_radius

        if not gps_valid:
            return _reject("LOCATION_OUTSIDE_GEOFENCE", student_id, message="You are outside the classroom geofence")

        # ── Trust Score ──────────────────────────────────────────────────
        score = 100
        flags: list[str] = []
        if gps_distance is not None and gps_distance > gps_radius * 0.5:
            score -= 10
            flags.append("GPS_NEAR_EDGE")

        # ── Idempotency lock (SETNX) — double-scan prevention ────────────
        locked = await redis_client.setnx(lock_key, "1")
        if not locked:
            return {
                "status": "already_present",
                "student_id": student_id,
                "trust_score": score,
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
            expected_count = session.get("expected_count", 0)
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

        # ── Push audit payload to durable queue ──────────────────────────
        audit_payload = {
            "session_id": session_id,
            "student_id": student_id,
            "qr_valid": True,
            "gps_distance_meters": gps_distance,
            "gps_valid": gps_valid,
            "device_match": device_match,
            "trust_score": score,
            "flags": flags,
            "is_mocked": is_mocked,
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
            "Scan OK: %s in %s (trust=%d, flags=%s)",
            student_id, session_id, score, flags,
        )

        return {
            "status": "present",
            "student_id": student_id,
            "trust_score": score,
            "message": "Attendance marked successfully",
        }


async def _end_session(session_id: str) -> None:
    """Background task: end a fully attended session."""
    try:
        from app.services.active_sessions_service import ActiveSessionsService
        await ActiveSessionsService.end_active_session(session_id, completion_status="COMPLETED")
        logger.info("Session %s auto-ended (full attendance)", session_id)
    except Exception as e:
        logger.error("Failed to auto-end session %s: %s", session_id, e)


async def _write_attendance_audit_direct(
    session_id: str,
    student_id: str,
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
        batch.set(
            db.collection("ActiveSessions").document(session_id)
            .collection("Attendance").document(student_id),
            {
                "status": "PRESENT",
                "trust_score": trust_score,
                "recorded_at": SERVER_TIMESTAMP,
            },
            merge=True,
        )
        await batch.commit()
        logger.debug(
            "Audit written: %s in session %s (trust=%d)",
            student_id, session_id, trust_score,
        )
    except Exception as e:
        logger.error(
            "Failed to write audit for %s/%s: %s",
            student_id, session_id, e,
        )
