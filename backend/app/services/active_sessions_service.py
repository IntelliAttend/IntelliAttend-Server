"""
ActiveSessions Service — Firestore source of truth for session metadata.

Redis keys owned by this service (NOT split-brain):
  - session_secret:{id}    TOTP crypto key for validation path
  - active_sessions:ids    SET of active session IDs for fast enumeration
  - present_count:{id}     Atomic INCR counter (legacy v1 path)

The canonical session data key is session:{id}, written exclusively by
ignition_service._hydrate_thundering_bird().  ActiveSessions does NOT
write to the legacy active_session:{id} key — that split-brain has been
eliminated.
"""

import json
import logging
from datetime import UTC, datetime

from fastapi import HTTPException, status
from google.cloud.firestore import FieldFilter

logger = logging.getLogger(__name__)

from app.core import redis as redis_core


class ActiveSessionsService:

    COLLECTION_NAME = "ActiveSessions"
    ACTIVE_SESSIONS_SET = "active_sessions:ids"

    @staticmethod
    async def create_active_session(
        session_id: str,
        class_id: str = "UNKNOWN",
        room_id: str = "UNKNOWN",
        smart_board_id: str | None = None,
        subject_id: str = "UNKNOWN",
        subject_name: str = "UNKNOWN",
        faculty_id: str = "UNKNOWN",
        faculty_name: str = "UNKNOWN",
        expected_count: int = 0,
        session_secret_half1: str | None = None,
    ) -> None:
        """
        Initialize ActiveSessions document with metadata only — status "pending".
        No session_secret in Firestore (split-knowledge architecture).
        No Redis write (the canonical session:{id} is set by ignition).
        """
        from app.core.firebase import SERVER_TIMESTAMP, db

        doc_data = {
            "session_id": session_id,
            "session_secret_half1": session_secret_half1,
            "status": "pending",
            "section_id": class_id,
            "class_id": class_id,
            "room_id": room_id,
            "smart_board_id": smart_board_id,
            "subject_id": subject_id,
            "subject_name": subject_name,
            "faculty_id": faculty_id,
            "faculty_name": faculty_name,
            "present_count": 0,
            "expected_count": expected_count,
            "created_at": datetime.now(UTC).isoformat(),
        }

        firestore_data = {**doc_data, "server_time": SERVER_TIMESTAMP}
        await db.collection(ActiveSessionsService.COLLECTION_NAME).document(
            session_id
        ).set(firestore_data)

        if redis_core.redis_client:
            try:
                await redis_core.redis_client.set(f"present_count:{session_id}", 0)
            except Exception as e:
                logger.error("Failed to seed present_count in Redis: %s", e)

    @staticmethod
    async def activate_session(session_id: str, full_secret: str) -> None:
        """
        Activate a pending session.

        Writes session_secret to Redis (session_secret:{id}) and marks
        status=active in Firestore.  The canonical session data key
        (session:{id}) is hydrated by ignition_service; this method does
        NOT write to it — no split-brain.
        """
        from app.core.firebase import SERVER_TIMESTAMP, db

        existing = await ActiveSessionsService.get_active_session(session_id)
        if not existing:
            logger.error("activate_session failed: session %s not found", session_id)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={"error_code": "SESSION_NOT_FOUND", "message": "ActiveSession record not found."},
            )

        updates = {"status": "active"}

        try:
            active_session_ref = db.collection(ActiveSessionsService.COLLECTION_NAME).document(session_id)
            await active_session_ref.update({**updates, "server_time": SERVER_TIMESTAMP})
        except Exception as e:
            logger.error("Firestore update failed for session %s: %s", session_id, e)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={"error_code": "ACTIVATION_FAILED", "message": "Session activation failed. Please retry."},
            )

        try:
            from app.core.redis import get_redis

            redis = await get_redis()
            if redis:
                cache_key = f"session_secret:{session_id}"
                cache_data = {
                    "secret": full_secret,
                    "room_id": existing.get("room_id", "UNKNOWN"),
                    "latitude": None,
                    "longitude": None,
                    "radius_meters": 50,
                    "campus_id": None,
                    "block_id": None,
                    "floor_id": None,
                }
                await redis.setex(cache_key, 7200, json.dumps(cache_data))
        except Exception as e:
            logger.warning("Failed to cache session_secret in Redis: %s", e)

        if redis_core.redis_client:
            try:
                await redis_core.redis_client.sadd(ActiveSessionsService.ACTIVE_SESSIONS_SET, session_id)
                logger.debug("Session %s added to active sessions SET", session_id)
            except Exception as e:
                logger.warning("Failed to add session %s to Redis SET: %s", session_id, e)

        logger.info("Session %s activated — status=active, secret in Redis (not Firestore)", session_id)

    @staticmethod
    async def get_all_active_sessions() -> list[str]:
        """Fetch all active session IDs from Redis SET (Firestore fallback)."""
        if redis_core.redis_client:
            try:
                members = await redis_core.redis_client.smembers(ActiveSessionsService.ACTIVE_SESSIONS_SET)
                if members:
                    return list(members)
            except Exception as e:
                logger.warning("Redis SMEMBERS failed for active sessions: %s", e)

        from app.core.firebase import db

        active_sessions = (
            db.collection(ActiveSessionsService.COLLECTION_NAME)
            .where(filter=FieldFilter("status", "==", "active"))
            .stream()
        )
        ids = [doc.id async for doc in active_sessions]

        if ids and redis_core.redis_client:
            try:
                await redis_core.redis_client.sadd(ActiveSessionsService.ACTIVE_SESSIONS_SET, *ids)
                logger.debug("Repopulated active sessions Redis SET with %d ids", len(ids))
            except Exception as e:
                logger.warning("Failed to repopulate Redis SET: %s", e)

        return ids

    @staticmethod
    async def rotate_token(session_id: str, sync_to_firestore: bool = True) -> dict | None:
        """DEPRECATED — TOTP eliminates server-side rotation. Returns Firestore session data."""
        import warnings
        warnings.warn(
            "rotate_token is deprecated under TOTP. Use get_active_session() instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        return await ActiveSessionsService.get_active_session(session_id)

    @staticmethod
    async def get_active_session(session_id: str) -> dict | None:
        """Read session metadata from Firestore (source of truth).

        NOTE: This does NOT return session_secret — it lives in Redis
        (session_secret:{id} or session:{id}).  Use the v2 fast path
        (student_scan_service) for TOTP validation.
        """
        from app.core.firebase import db

        doc = await db.collection(ActiveSessionsService.COLLECTION_NAME).document(session_id).get()
        return doc.to_dict() if doc.exists else None

    @staticmethod
    async def end_active_session(session_id: str, completion_status: str = "expired") -> bool:
        """
        End a session — wipe all Redis keys and update Firestore.

        Cleans up BOTH the legacy (active_session:{id}) and v2 fast-path
        keys (session:{id}, session_secret:{id}, roster:{id}, devices:{id},
        present_students:{id}) to prevent ghost sessions.
        """
        if redis_core.redis_client:
            try:
                keys_to_delete = [
                    f"active_session:{session_id}",
                    f"session:{session_id}",
                    f"session_secret:{session_id}",
                    f"roster:{session_id}",
                    f"devices:{session_id}",
                    f"present_students:{session_id}",
                    f"present_count:{session_id}",
                ]
                await redis_core.redis_client.delete(*keys_to_delete)
                await redis_core.redis_client.srem(ActiveSessionsService.ACTIVE_SESSIONS_SET, session_id)
                logger.info("Redis: Session %s evicted (%d keys)", session_id, len(keys_to_delete))
            except Exception as e:
                logger.error("Redis eviction failed for %s: %s", session_id, e)

        from app.core.firebase import SERVER_TIMESTAMP, db

        batch = db.batch()

        as_ref = db.collection(ActiveSessionsService.COLLECTION_NAME).document(session_id)
        batch.update(as_ref, {"status": completion_status, "endedAt": SERVER_TIMESTAMP})

        reactive_ref = db.collection("ActiveSessions").document(session_id)
        batch.update(reactive_ref, {"status": completion_status, "ended_at": SERVER_TIMESTAMP})

        audit_ref = db.collection("sessions").document(session_id)
        batch.update(audit_ref, {"status": "ended", "ended_at": SERVER_TIMESTAMP})

        try:
            await batch.commit()
            logger.info("Firestore: Session %s marked as ended", session_id)
            return True
        except Exception as e:
            logger.error("Failed to commit session end batch for %s: %s", session_id, e)
            return False

    @staticmethod
    async def validate_token_against_session(
        token: str,
        session_id: str,
        current_timestamp_ms: int | None = None,
    ) -> tuple[bool, str | None, dict | None]:
        """
        Validate a TOTP token against the canonical session:{id} key.

        Reads session_secret from session:{id} (the v2 fast-path key,
        written by ignition_service._hydrate_thundering_bird).  This is
        the single source of truth — no split-brain with active_session:{id}.
        """
        from app.core.redis import redis_client as r

        session_raw = await r.get(f"session:{session_id}") if r else None
        if not session_raw:
            return False, "Session not found in Redis cache", None

        session_data = json.loads(session_raw)
        if session_data.get("status") != "active":
            return False, "Session is not active", session_data

        session_secret = session_data.get("session_secret")
        if not session_secret:
            return False, "Session secret missing", session_data

        from app.utils.totp_validator import TOTPValidator

        is_valid = TOTPValidator.validate_token(
            session_secret, token,
            current_timestamp_ms=current_timestamp_ms,
        )
        if is_valid:
            return True, None, session_data

        return False, "TOTP validation failed", session_data

    @staticmethod
    async def increment_attendance_and_check_completion(session_id: str) -> bool:
        """
        Atomically increment present_count and end session if full.

        Reads expected_count from the canonical session:{id} key
        (v2 fast path) instead of the legacy active_session:{id} key.
        """
        present_count = 1
        expected_count = 0

        if redis_core.redis_client:
            try:
                present_count = await redis_core.redis_client.incr(f"present_count:{session_id}")

                cached = await redis_core.redis_client.get(f"session:{session_id}")
                if cached:
                    cached_data = json.loads(cached)
                    expected_count = cached_data.get("expected_count", 0)
            except Exception as e:
                logger.error("Redis INCR failed for session %s: %s", session_id, e)
                return False
        else:
            logger.warning("Redis unavailable, skipping present_count tracking for %s", session_id)
            return False

        if expected_count > 0 and present_count >= expected_count:
            logger.info("Session %s is FULL (%d/%d). Ending session.", session_id, present_count, expected_count)
            await ActiveSessionsService.end_active_session(session_id)
            return True

        return False
