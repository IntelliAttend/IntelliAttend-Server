"""
ActiveSessions Service - Manages Redis-backed real-time token synchronization
Handles token rotation, storage, and cleanup for active attendance sessions.
PostgreSQL is the source of truth; Redis provides the fast path.
"""

import json
import logging
from datetime import UTC, datetime

from app.core import redis as redis_core
from app.core.constants import SessionStatus
from app.utils.token_generator import TokenGenerator

logger = logging.getLogger(__name__)


class ActiveSessionsService:
    """
    Manages active sessions for real-time QR token distribution.
    Optimized with Redis for <5ms token validation.
    PostgreSQL (via session repository) is the source of truth.
    """

    REDIS_PREFIX = "active_session:"

    @staticmethod
    async def create_active_session(
        session_id: str,
        class_id: str = "UNKNOWN",
        room_id: str = "UNKNOWN",
        subject_id: str = "UNKNOWN",
        subject_name: str = "UNKNOWN",
        faculty_id: str = "UNKNOWN",
        faculty_name: str = "UNKNOWN",
        expected_count: int = 0,
        session_secret: str | None = None,
    ) -> dict:
        """Initialize ActiveSession in Redis for a new session."""

        token_data = TokenGenerator.generate_token(
            session_id=session_id,
            session_secret=session_secret,
            class_id=class_id,
            room_id=room_id,
            subject_id=subject_id,
            sequence=1,
        )

        doc_data = {
            "session_id": session_id,
            "session_secret": session_secret,
            "current_token": token_data["token"],
            "previous_token": None,
            "current_token_generated_at": token_data["timestamp"],
            "previous_token_generated_at": None,
            "current_token_expires_at": token_data["expiry"],
            "previous_token_expires_at": None,
            "rotation_sequence": 1,
            "status": SessionStatus.ACTIVE,
            "section_id": class_id,
            "class_id": class_id,
            "room_id": room_id,
            "subject_id": subject_id,
            "subject_name": subject_name,
            "faculty_id": faculty_id,
            "faculty_name": faculty_name,
            "present_count": 0,
            "expected_count": expected_count,
            "created_at": datetime.now(UTC).isoformat(),
        }

        # Write to Redis (Fast Path)
        if redis_core.redis_client:
            try:
                await redis_core.redis_client.set(
                    f"{ActiveSessionsService.REDIS_PREFIX}{session_id}",
                    json.dumps(doc_data),
                    ex=7200,
                )
                logger.info("ActiveSession cached in Redis: %s", session_id)
            except Exception as e:
                logger.error("Failed to cache ActiveSession in Redis: %s", e)

        return token_data

    @staticmethod
    async def get_all_active_sessions() -> list[str]:
        """Fetch all active session IDs from Redis."""
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def rotate_token(session_id: str) -> dict | None:
        """Rotate token for a session — Redis only."""

        active_data = None
        if redis_core.redis_client:
            cached = await redis_core.redis_client.get(
                f"{ActiveSessionsService.REDIS_PREFIX}{session_id}"
            )
            if cached:
                active_data = json.loads(cached)

        if not active_data:
            return None

        if SessionStatus.normalize(active_data.get("status")) != SessionStatus.ACTIVE:
            return None

        next_sequence = active_data.get("rotation_sequence", 0) + 1
        new_token_data = TokenGenerator.generate_token(
            session_id=session_id,
            session_secret=active_data.get("session_secret"),
            class_id=active_data.get("class_id", "UNKNOWN"),
            room_id=active_data.get("room_id", "UNKNOWN"),
            subject_id=active_data.get("subject_id", "UNKNOWN"),
            sequence=next_sequence,
        )

        active_data.update(
            {
                "previous_token": active_data.get("current_token"),
                "previous_token_generated_at": active_data.get("current_token_generated_at"),
                "previous_token_expires_at": active_data.get("current_token_expires_at"),
                "current_token": new_token_data["token"],
                "current_token_generated_at": new_token_data["timestamp"],
                "current_token_expires_at": new_token_data["expiry"],
                "rotation_sequence": next_sequence,
            }
        )

        # Update Redis
        if redis_core.redis_client:
            await redis_core.redis_client.set(
                f"{ActiveSessionsService.REDIS_PREFIX}{session_id}",
                json.dumps(active_data),
                ex=7200,
            )
            logger.info(
                "Redis Update: %s (Seq: %d)",
                f"{ActiveSessionsService.REDIS_PREFIX}{session_id}",
                next_sequence,
            )

        return new_token_data

    @staticmethod
    async def get_active_session(session_id: str) -> dict | None:
        """Read active session from Redis."""
        if redis_core.redis_client:
            cached = await redis_core.redis_client.get(
                f"{ActiveSessionsService.REDIS_PREFIX}{session_id}"
            )
            if cached:
                return json.loads(cached)
        return None

    @staticmethod
    async def end_active_session(session_id: str) -> bool:
        """End a session and evict from Redis."""
        if redis_core.redis_client:
            try:
                await redis_core.redis_client.delete(
                    f"{ActiveSessionsService.REDIS_PREFIX}{session_id}"
                )
                logger.info("Redis: Session %s evicted from cache", session_id)
            except Exception as e:
                logger.error("Redis eviction failed: %s", e)

        return True

    @staticmethod
    async def validate_token_against_session(
        token: str, session_id: str
    ) -> tuple[bool, str | None, dict | None]:
        """Validate a token against the cached session data."""
        active_session_data = await ActiveSessionsService.get_active_session(session_id)
        if (
            not active_session_data
            or SessionStatus.normalize(active_session_data.get("status")) != SessionStatus.ACTIVE
        ):
            return False, "Session is not active", None

        if token.startswith(TokenGenerator.QR_TOKEN_PREFIX):
            session_secret = active_session_data.get("session_secret")

            is_valid, payload, error_msg = TokenGenerator.validate_token(token, session_secret)
            if not is_valid:
                return False, error_msg, active_session_data

            if payload.get("session_id") != session_id:
                return False, "Token session mismatch", active_session_data

            return True, None, active_session_data

        if len(token) == 64 and all(c in "0123456789abcdefABCDEF" for c in token):
            from app.utils.totp_validator import TOTPValidator

            session_secret = active_session_data.get("session_secret")
            if not session_secret:
                return False, "Session secret missing for legacy validation", active_session_data

            is_valid = TOTPValidator.validate_token(session_secret, token)
            if is_valid:
                return True, None, active_session_data

            return False, "Legacy TOTP validation failed", active_session_data

        return False, "Invalid token protocol", active_session_data

    @staticmethod
    async def increment_attendance_and_check_completion(session_id: str) -> bool:
        """Increment present_count in Redis and end session if full."""
        present_count = 1
        expected_count = 0

        if redis_core.redis_client:
            try:
                present_count = await redis_core.redis_client.incr(f"present_count:{session_id}")
                await redis_core.redis_client.expire(f"present_count:{session_id}", 14400)

                expected_raw = await redis_core.redis_client.hget(
                    f"session:{session_id}",
                    "expected_count",
                )
                if expected_raw:
                    expected_count = int(expected_raw)
            except Exception as e:
                logger.error("Redis INCR failed for session %s: %s", session_id, e)
                return False
        else:
            logger.warning("Redis unavailable, skipping present_count tracking for %s", session_id)
            return False

        if expected_count > 0 and present_count >= expected_count:
            logger.info(
                "Session %s is FULL (%d/%d). Ending session.",
                session_id,
                present_count,
                expected_count,
            )
            await ActiveSessionsService.end_active_session(session_id)
            return True

        # Update Redis cache
        if redis_core.redis_client:
            cached = await redis_core.redis_client.get(
                f"{ActiveSessionsService.REDIS_PREFIX}{session_id}"
            )
            if cached:
                cached_data = json.loads(cached)
                cached_data["present_count"] = present_count
                await redis_core.redis_client.set(
                    f"{ActiveSessionsService.REDIS_PREFIX}{session_id}",
                    json.dumps(cached_data),
                    ex=7200,
                )

        return False
