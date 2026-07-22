"""
ActiveSessions Service — Redis source of truth for session metadata.

Redis keys owned by this service:
  - session_secret:{id}    TOTP crypto key for validation path
  - active_sessions:ids    SET of active session IDs for fast enumeration
  - present_count:{id}     Atomic INCR counter (legacy v1 path)

The canonical session data key is session:{id}.
"""

import hashlib
import json
import logging
from datetime import UTC, datetime

from fastapi import HTTPException, status

logger = logging.getLogger(__name__)

from app.core import redis as redis_core


class ActiveSessionsService:
    COLLECTION_NAME = "sessions"
    ACTIVE_SESSIONS_SET = "active_sessions:ids"

    @staticmethod
    async def activate_session(session_id: str, full_secret: str) -> None:
        """
        Activate a pending session.
        Writes session_secret to Redis and marks session as active in Redis SET.
        """

        existing = await ActiveSessionsService.get_active_session(session_id)
        if not existing:
            logger.error("activate_session failed: session %s not found", session_id)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={
                    "error_code": "SESSION_NOT_FOUND",
                    "message": "ActiveSession record not found.",
                },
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
                    "radius_meters": 200,
                    "campus_id": None,
                    "block_id": None,
                    "floor_id": None,
                }
                await redis.setex(cache_key, 7200, json.dumps(cache_data))
        except Exception as e:
            logger.warning("Failed to cache session_secret in Redis: %s", e)

        if redis_core.redis_client:
            try:
                await redis_core.redis_client.sadd(
                    ActiveSessionsService.ACTIVE_SESSIONS_SET, session_id
                )
                await redis_core.redis_client.expire(
                    ActiveSessionsService.ACTIVE_SESSIONS_SET, 14400
                )
                logger.debug("Session %s added to active sessions SET with 4h TTL", session_id)
            except Exception as e:
                logger.warning("Failed to add session %s to Redis SET: %s", session_id, e)

        logger.info("Session %s activated — status=active, secret in Redis", session_id)

    @staticmethod
    async def get_all_active_sessions() -> list[str]:
        """Fetch all active session IDs from Redis SET (empty if Redis unavailable)."""
        if redis_core.redis_client:
            try:
                members = await redis_core.redis_client.smembers(
                    ActiveSessionsService.ACTIVE_SESSIONS_SET
                )
                if members:
                    return list(members)
            except Exception as e:
                logger.warning("Redis SMEMBERS failed for active sessions: %s", e)

        return []

    @staticmethod
    async def rotate_token(session_id: str, sync_to_firestore: bool = True) -> dict | None:
        """DEPRECATED — TOTP eliminates server-side rotation."""
        import warnings

        warnings.warn(
            "rotate_token is deprecated under TOTP. Use get_active_session() instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        return await ActiveSessionsService.get_active_session(session_id)

    @staticmethod
    async def get_active_session(session_id: str) -> dict | None:
        """Read session metadata from Redis session:{id} HSET."""
        if not redis_core.redis_client:
            logger.warning("Redis unavailable for get_active_session")
            return None

        try:
            data = await redis_core.redis_client.hgetall(f"session:{session_id}")
            if data:
                return {
                    k.decode() if isinstance(k, bytes) else k: v.decode()
                    if isinstance(v, bytes)
                    else v
                    for k, v in data.items()
                }
        except Exception as e:
            logger.warning("Failed to read session %s from Redis: %s", session_id, e)

        return None

    @staticmethod
    async def end_active_session(session_id: str, completion_status: str = "expired") -> bool:
        """
        End a session — wipe all Redis keys and broadcast WebSocket events.

        Redis invalidation:
          Deletes session:{id}, devices:{id}, roster:{id},
          present_students:{id}, present_count:{id}, session_secret:{id},
          and active_session:{id} keys.
        """
        from app.core.session_cache import invalidate_session

        invalidate_session(session_id)

        if redis_core.redis_client:
            try:
                await redis_core.redis_client.publish(
                    "session:events",
                    json.dumps({"event": "ended", "session_id": session_id}),
                )
                await redis_core.redis_client.publish(
                    "student:events",
                    json.dumps(
                        {
                            "event": "session_ended",
                            "session_id": session_id,
                            "status": completion_status,
                            "timestamp": datetime.now(UTC).isoformat(),
                        }
                    ),
                )
            except Exception:
                pass
            try:
                sid_hash = hashlib.sha256(session_id.encode("utf-8")).digest()[:6]
                sid_hash_hex = sid_hash.hex()

                heavy_keys = [
                    f"active_session:{session_id}",
                    f"roster:{session_id}",
                    f"devices:{session_id}",
                    f"present_students:{session_id}",
                    f"present_count:{session_id}",
                    f"precreated:{session_id}",
                ]

                _now = datetime.now(UTC)
                eod = datetime(_now.year, _now.month, _now.day, 23, 59, 59, tzinfo=UTC)
                eod_ttl = int((eod - _now).total_seconds())
                crypto_keys = [
                    f"session:{session_id}",
                    f"session_secret:{session_id}",
                    f"v7:sid_hash:{sid_hash_hex}",
                ]

                pipe = redis_core.redis_client.pipeline()
                if heavy_keys:
                    pipe.delete(*heavy_keys)
                for key in crypto_keys:
                    pipe.expire(key, max(eod_ttl, 3600))
                pipe.srem(ActiveSessionsService.ACTIVE_SESSIONS_SET, session_id)
                await pipe.execute()

                logger.info(
                    "Redis: Session %s — %d heavy keys deleted, %d crypto keys "
                    "extended to EOD (TTL=%ds)",
                    session_id,
                    len(heavy_keys),
                    len(crypto_keys),
                    max(eod_ttl, 3600),
                )
            except Exception as e:
                logger.error("Redis eviction failed for %s: %s", session_id, e)

        try:
            from app.services.system.broadcast_helper import build_section_event
            from app.services.system.websocket_manager import manager

            await manager.broadcast_to_attendance(
                session_id,
                {
                    "event": "session_ended",
                    "session_id": session_id,
                    "status": completion_status,
                    "timestamp": datetime.now(UTC).isoformat(),
                },
            )

            session_data = await ActiveSessionsService.get_active_session(session_id)
            section_id = session_data.get("section_id") if session_data else None
            faculty_id = session_data.get("faculty_id") if session_data else None

            if section_id:
                section_payload = build_section_event("attendance_closed")
                await manager.broadcast_to_section(section_id, section_payload)

            if faculty_id:
                await manager.broadcast_to_faculty(
                    faculty_id,
                    {"event": "session_ended", "session_id": session_id},
                )

            board_id = (
                session_data.get("smartboard_id") or session_data.get("smart_board_id")
                if session_data
                else None
            )
            if board_id:
                await manager.broadcast_to_board(
                    board_id,
                    {
                        "event": "session_ended",
                        "session_id": session_id,
                        "status": completion_status,
                        "timestamp": datetime.now(UTC).isoformat(),
                    },
                )
        except Exception as ws_err:
            logger.warning("WebSocket broadcast failed for session %s: %s", session_id, ws_err)

        return True

    @staticmethod
    async def validate_token_against_session(
        token: str,
        session_id: str,
        current_timestamp_ms: int | None = None,
    ) -> tuple[bool, str | None, dict | None]:
        """
        Validate a TOTP token against the canonical session:{id} HSET.
        Redis-only — no Firestore dependency.
        """
        from app.core.session_cache import get_session_hset

        session_data = await get_session_hset(session_id, redis_core.redis_client)
        if not session_data:
            return False, "Session not found in Redis cache", None

        half1 = session_data.get("session_secret_half1")
        hw_id = session_data.get("hardware_id")
        if not half1 or not hw_id:
            return False, "Session crypto data missing", session_data

        from app.utils.totp_validator import TOTPValidator

        full_secret = TOTPValidator.derive_full_secret(half1, hw_id)
        is_valid = TOTPValidator.validate_token(
            full_secret,
            token,
            current_timestamp_ms=current_timestamp_ms,
        )
        if is_valid:
            return True, None, session_data

        return False, "TOTP validation failed", session_data

    @staticmethod
    async def increment_attendance_and_check_completion(session_id: str) -> bool:
        """
        Atomically increment present_count and end session if full.
        Redis-only — no Firestore dependency.
        """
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
            await ActiveSessionsService.end_active_session(
                session_id, completion_status="completed"
            )
            return True

        return False
