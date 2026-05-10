"""
Ignition Service — Two-Phase Cryptographic Session Ignition.

Phase 1 (request_ignition):
  Faculty swipes "Start" → Titan generates OTP + session_secret,
  atomically stores both in Thundering Bird (Redis) with 120s TTL.
  OTP is dispatched to faculty phone; session_id is returned to Sentinel.

Phase 2 (activate_session):
  Faculty types OTP on Sentinel → Titan checks Thundering Bird.
  If OTP matches: returns session_secret in HTTP 200, fires background
  tasks to mark faculty present, hydrate session state, and update
  ActiveSessions in Firestore.
  If OTP mismatches: deletes the key, returns 401.
"""

import json
import logging
import secrets
import time
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status

from app.core.redis import redis_client
from app.core.session_id import generate_deterministic_session_id

logger = logging.getLogger(__name__)

SESSION_AUTH_PREFIX = "session_auth:"
SESSION_AUTH_TTL_SECONDS = 120


def _generate_otp() -> str:
    """6-digit numeric OTP suitable for human entry."""
    return "".join(secrets.choice("0123456789") for _ in range(6))


def _generate_session_secret() -> str:
    """Cryptographically strong 256-bit session secret."""
    return secrets.token_urlsafe(32)


def _redis_key(session_id: str) -> str:
    return f"{SESSION_AUTH_PREFIX}{session_id}"


class IgnitionService:
    """
    Orchestrates the Two-Phase Cryptographic Ignition.
    """

    @staticmethod
    async def request_ignition(
        smartboard_id: str,
        faculty_id: str,
        classroom_id: str,
        section_id: str,
        subject_id: str,
        slot_id: str | None = None,
    ) -> dict:
        """
        Phase 1: Faculty requests ignition via phone.

        Generates OTP + session_secret, stores atomically in Thundering Bird.
        OTP is dispatched to faculty phone; session_id is returned for Sentinel
        to begin listening.

        When slot_id is provided (scheduled class), the session_id is derived
        deterministically from slot_id + date — matching the SmartBoard preflight
        derivation.  When slot_id is absent (adhoc class), the session_id is
        derived from section_id + smartboard_id + date.

        Rate-limited to 1 request per 30 seconds per faculty_id (Redis INCR).
        """
        # Rate limit: 1 request per 30s per faculty
        if redis_client:
            rate_key = f"rate_limit:ignition:{faculty_id}"
            try:
                count = await redis_client.incr(rate_key)
                if count == 1:
                    await redis_client.expire(rate_key, 30)
                if count > 1:
                    logger.warning("Rate limit hit for ignition: faculty=%s", faculty_id)
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail={
                            "error_code": "RATE_LIMITED",
                            "message": "Too many ignition requests. Please wait 30 seconds.",
                        },
                    )
            except HTTPException:
                raise
            except Exception as e:
                logger.error("Rate limit check failed for %s: %s", faculty_id, e)

        session_id = generate_deterministic_session_id(
            slot_id=slot_id,
            section_id=section_id,
            smartboard_id=smartboard_id,
        )
        otp = _generate_otp()
        session_secret = _generate_session_secret()
        now = datetime.now(UTC)
        expires_at = now + timedelta(seconds=SESSION_AUTH_TTL_SECONDS)

        auth_payload = {
            "otp": otp,
            "session_secret": session_secret,
            "faculty_id": faculty_id,
            "classroom_id": classroom_id,
            "section_id": section_id,
            "subject_id": subject_id,
            "created_at": now.timestamp(),
        }

        if redis_client:
            try:
                await redis_client.set(
                    _redis_key(session_id),
                    json.dumps(auth_payload),
                    ex=SESSION_AUTH_TTL_SECONDS,
                )
                logger.info(
                    "Ignition requested: session=%s board=%s faculty=%s TTL=%ds",
                    session_id, smartboard_id, faculty_id, SESSION_AUTH_TTL_SECONDS,
                )
            except Exception as e:
                logger.error("Thundering Bird write failed for ignition %s: %s", session_id, e)
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail={
                        "error_code": "CACHE_UNAVAILABLE",
                        "message": "Session cache is temporarily unavailable. Please try again.",
                    },
                )
        else:
            logger.error("Thundering Bird unavailable — ignition rejected for %s", session_id)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error_code": "CACHE_UNAVAILABLE",
                    "message": "Session cache is not available. Contact IT.",
                },
            )

        # Dispatch OTP to faculty device (async — do not block the response)
        asyncio_create_task = __import__("asyncio").create_task
        asyncio_create_task(_dispatch_otp(faculty_id, otp))

        return {
            "status": "otp_sent",
            "session_id": session_id,
            "expires_at": expires_at,
            "message": "OTP sent to faculty device. Check your email and enter it on the SmartBoard to activate.",
        }

    @staticmethod
    async def activate_session(
        session_id: str,
        otp: str,
        device_id: str,
    ) -> dict:
        """
        Phase 2: Sentinel submits OTP for verification.

        Dual-lock check:
          Lock 1 (network) — Sentinel must pass a valid device token (handled
          by auth middleware before this service is called).

          Lock 2 (human)   — OTP must match the value stored in Thundering Bird.

        On success: returns session_secret immediately, fires background tasks
        for faculty attendance marking and session state hydration.
        """
        if not redis_client:
            logger.error("Thundering Bird unavailable — cannot verify OTP for %s", session_id)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={
                    "error_code": "CACHE_UNAVAILABLE",
                    "message": "Session cache is not available. Please try again.",
                },
            )

        # 1. Read auth payload from Thundering Bird
        raw = await redis_client.get(_redis_key(session_id))
        if not raw:
            logger.warning("Ignition auth not found or expired: session=%s", session_id)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={
                    "error_code": "SESSION_NOT_FOUND",
                    "message": "Session not found or OTP expired. Request a new OTP.",
                },
            )

        auth_payload = json.loads(raw)

        # 2. Lock 2 — OTP verification (human layer)
        stored_otp = auth_payload.get("otp")
        if not stored_otp or stored_otp != otp:
            logger.warning(
                "OTP mismatch for session=%s (attempted by device=%s)",
                session_id, device_id,
            )
            # Delete the key immediately to prevent brute force
            await redis_client.delete(_redis_key(session_id))
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={
                    "error_code": "OTP_MISMATCH",
                    "message": "Invalid OTP. Request a new one.",
                },
            )

        # OTP verified — extract session secret and metadata
        session_secret = auth_payload["session_secret"]
        faculty_id = auth_payload["faculty_id"]
        classroom_id = auth_payload["classroom_id"]
        section_id = auth_payload["section_id"]
        subject_id = auth_payload["subject_id"]

        # 3. Delete the auth key from Thundering Bird (one-time use)
        await redis_client.delete(_redis_key(session_id))

        # 4. Fire background tasks (never block the response)
        asyncio_create_task = __import__("asyncio").create_task
        asyncio_create_task(
            _post_activation_work(
                session_id=session_id,
                session_secret=session_secret,
                faculty_id=faculty_id,
                classroom_id=classroom_id,
                section_id=section_id,
                subject_id=subject_id,
                device_id=device_id,
            )
        )

        logger.info(
            "Session activated: %s faculty=%s board=%s",
            session_id, faculty_id, device_id,
        )

        return {
            "status": "activated",
            "session_id": session_id,
            "session_secret": session_secret,
            "server_timestamp_ms": int(time.time() * 1000),
            "message": "Session activated successfully",
        }


async def _dispatch_otp(faculty_id: str, otp: str) -> None:
    """Dispatch OTP to the faculty device.

    Currently logs the OTP and delegates to the existing email dispatch.
    In development mode, the OTP is already returned in the Phase 1 response
    so the faculty can see it directly on their phone.
    """
    try:
        from app.utils.email_utils import send_otp_email
        await send_otp_email(faculty_id, otp, "IntelliAttend - Session Ignition PIN")
    except Exception as e:
        logger.warning("OTP email dispatch failed for %s: %s", faculty_id, e)


async def _post_activation_work(
    session_id: str,
    session_secret: str,
    faculty_id: str,
    classroom_id: str,
    section_id: str,
    subject_id: str,
    device_id: str,
) -> None:
    """Background tasks that run after successful OTP verification.

    These are fire-and-forget — the Sentinel already has its secret.
    If any task fails, it logs but does not revert the activation.
    """
    tasks = [
        _mark_faculty_present(session_id, faculty_id, classroom_id),
        _activate_firestore_session(
            session_id, session_secret, faculty_id, classroom_id,
            section_id, subject_id, device_id,
        ),
        _hydrate_thundering_bird(
            session_id, session_secret, classroom_id, section_id,
        ),
    ]
    for task in tasks:
        try:
            await task
        except Exception as e:
            logger.error("Post-activation task failed for %s: %s", session_id, e)


async def _mark_faculty_present(
    session_id: str,
    faculty_id: str,
    classroom_id: str,
) -> None:
    """Record faculty attendance in Firestore.

    This is the audit trail — proof that the faculty member was physically
    present to type the OTP on the Sentinel.
    """
    from app.core.firebase import SERVER_TIMESTAMP, db

    attendance_id = f"{faculty_id}_{session_id}"
    await db.collection("faculty_attendance").document(attendance_id).set(
        {
            "faculty_id": faculty_id,
            "session_id": session_id,
            "classroom_id": classroom_id,
            "status": "present",
            "verified_by": "otp_ignition",
            "timestamp": SERVER_TIMESTAMP,
        },
        merge=True,
    )
    logger.info("Faculty presence recorded: %s in session %s", faculty_id, session_id)


async def _activate_firestore_session(
    session_id: str,
    session_secret: str,
    faculty_id: str,
    classroom_id: str,
    section_id: str,
    subject_id: str,
    device_id: str,
) -> None:
    """Update ActiveSessions document to ACTIVE and store the secret.

    The Sentinel's Firestore listener detects this change and begins
    QR generation.
    """
    from app.core.firebase import SERVER_TIMESTAMP, db

    # session_secret is intentionally excluded from Firestore — it stays in Redis
    # (session_secret:{id} hydrated by _hydrate_thundering_bird).  The SmartBoard
    # already received its copy via the T-0 HTTP response.  Firestore stores only
    # session metadata, never the key.
    await db.collection("ActiveSessions").document(session_id).set(
        {
            "session_id": session_id,
            "status": "active",
            "faculty_id": faculty_id,
            "classroom_id": classroom_id,
            "section_id": section_id,
            "subject_id": subject_id,
            "smart_board_id": device_id,
            "present_count": 0,
            "rotation_sequence": 0,
            "ignited_at": SERVER_TIMESTAMP,
        },
        merge=True,
    )
    logger.info("Firestore ActiveSession updated: %s", session_id)


async def _hydrate_thundering_bird(
    session_id: str,
    session_secret: str,
    classroom_id: str,
    section_id: str,
) -> None:
    """Pre-load session context into Thundering Bird for O(1) student scans.

    This is the State Hydration step:
      - Session rules (crypto key, geofence)
      - Student roster (SET for O(1) membership check)
      - Device fingerprints (HASH for O(1) lookup)
    """
    if not redis_client:
        logger.warning("Thundering Bird unavailable — skipping hydration for %s", session_id)
        return

    try:
        from app.core.firebase import db

        session_rules = {
            "session_secret": session_secret,
            "classroom_id": classroom_id,
            "section_id": section_id,
            "status": "active",
            "expected_count": 0,
        }

        # Fetch classroom geofence (lat/lng/radius) for Trust Engine GPS checks
        try:
            classroom_doc = await db.collection("classrooms").document(classroom_id).get()
            if classroom_doc.exists:
                cd = classroom_doc.to_dict()
                lat = cd.get("latitude") or (cd.get("coordinates") or {}).get("latitude")
                lng = cd.get("longitude") or (cd.get("coordinates") or {}).get("longitude")
                if lat is not None and lng is not None:
                    session_rules["latitude"] = float(lat)
                    session_rules["longitude"] = float(lng)
                    session_rules["gps_radius_meters"] = cd.get("gps_override_radius", 50)
        except Exception:
            logger.warning("Failed to fetch classroom geofence for %s", classroom_id)

        pipeline = redis_client.pipeline()

        # Session rules
        pipeline.set(
            f"session:{session_id}",
            json.dumps(session_rules),
            ex=7200,
        )

        # Student roster — query Firestore for section enrollment
        roster = set()
        async for doc in db.collection("students").where("section_id", "==", section_id).stream():
            roster.add(doc.id)

        if roster:
            pipeline.sadd(f"roster:{session_id}", *roster)
            pipeline.expire(f"roster:{session_id}", 7200)
            session_rules["expected_count"] = len(roster)

        # Device fingerprints — pre-load for O(1) hardware binding check
        device_map = {}
        async for doc in db.collection("users").where("section_id", "==", section_id).stream():
            data = doc.to_dict()
            device_id = data.get("device_id") or data.get("deviceId")
            if device_id:
                device_map[doc.id] = device_id

        if device_map:
            pipeline.hset(f"devices:{session_id}", mapping=device_map)
            pipeline.expire(f"devices:{session_id}", 7200)

        await pipeline.execute()
        logger.info(
            "Thundering Bird hydrated: session=%s roster=%d devices=%d",
            session_id, len(roster), len(device_map),
        )
    except Exception as e:
        logger.warning("State hydration failed for %s: %s", session_id, e)
