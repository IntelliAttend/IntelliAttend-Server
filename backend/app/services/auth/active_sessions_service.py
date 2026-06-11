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

import hashlib
import json
import logging
from datetime import UTC, datetime

from fastapi import HTTPException, status
from google.cloud.firestore import FieldFilter

logger = logging.getLogger(__name__)

from app.core import redis as redis_core


class ActiveSessionsService:

    COLLECTION_NAME = "sessions"
    ACTIVE_SESSIONS_SET = "active_sessions:ids"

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
                await redis_core.redis_client.sadd(ActiveSessionsService.ACTIVE_SESSIONS_SET, session_id)
                # Optimization (P3): Add a 4-hour safety TTL to the SET (refreshed on every activation)
                await redis_core.redis_client.expire(ActiveSessionsService.ACTIVE_SESSIONS_SET, 14400)
                logger.debug("Session %s added to active sessions SET with 4h TTL", session_id)
            except Exception as e:
                logger.warning("Failed to add session %s to Redis SET: %s", session_id, e)

        logger.info("Session %s activated — status=active, secret in Redis (not Firestore)", session_id)

        # Reconcile any orphaned scans that were buffered before activation
        try:
            from app.services.attendance.pending_scans_service import PendingScansService

            pending_service = PendingScansService()
            reconciled = await pending_service.reconcile_session(session_id)
            if reconciled > 0:
                logger.info(
                    "Reconciled %d orphaned scans on session activation %s", reconciled, session_id
                )
        except Exception as e:
            logger.warning("Failed to reconcile pending scans on session activation: %s", e)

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
        End a session — wipe all Redis keys and update both Firestore collections.

        Redis invalidation (Guardrail 2):
          Explicitly deletes session:{id}, devices:{id}, roster:{id},
          present_students:{id}, present_count:{id}, session_secret:{id},
          and active_session:{id} keys.  This is the single point of truth
          for cache invalidation on ALL terminal states:
            - "ended"     (faculty/board initiated)
            - "expired"   (admin sweep / time-based)
            - "completed" (auto-completion at 100% attendance)
          Uses safe DELETE (ignores missing keys / auto-expired TTLs).

        Firestore archival:
          - ActiveSessions doc → terminal status (set for reactive listeners)
          - sessions doc      → archival write via set(merge=True), so it
                                creates the doc if it never existed there
                                (safe for v2-only sessions)
        """
        from app.core.firebase import SERVER_TIMESTAMP, db
        from app.core.session_cache import invalidate_session

        # ── Guard: skip if already terminal (prevents race between auto-complete,
        # sweeper, and manual end all firing at the same second).
        try:
            current_doc = await db.collection(ActiveSessionsService.COLLECTION_NAME).document(session_id).get()
            if current_doc.exists:
                current_status = current_doc.to_dict().get("status")
                if current_status in ("ended", "completed", "expired"):
                    logger.info(
                        "Session %s already %s — skipping redundant end (caller wanted %s)",
                        session_id, current_status, completion_status,
                    )
                    return True
        except Exception:
            pass  # Proceed on read failure — better to do redundant cleanup than miss

        invalidate_session(session_id)

        if redis_core.redis_client:
            try:
                await redis_core.redis_client.publish(
                    "session:events",
                    json.dumps({"event": "ended", "session_id": session_id}),
                )
                await redis_core.redis_client.publish(
                    "student:events",
                    json.dumps({
                        "event": "session_ended",
                        "session_id": session_id,
                        "status": completion_status,
                        "timestamp": datetime.now(UTC).isoformat(),
                    }),
                )
            except Exception:
                pass
            try:
                sid_hash = hashlib.sha256(session_id.encode("utf-8")).digest()[:6]
                sid_hash_hex = sid_hash.hex()

                # Heavy data — delete immediately to free Redis memory
                heavy_keys = [
                    f"active_session:{session_id}",
                    f"roster:{session_id}",
                    f"devices:{session_id}",
                    f"present_students:{session_id}",
                    f"present_count:{session_id}",
                    f"precreated:{session_id}",
                ]

                # Crypto keys — extend TTL to EOD so offline scans can still validate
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
                    "extended to EOD (TTL=%ds)", session_id, len(heavy_keys),
                    len(crypto_keys), max(eod_ttl, 3600),
                )
            except Exception as e:
                logger.error("Redis eviction failed for %s: %s", session_id, e)

        batch = db.batch()

        session_ref = db.collection(ActiveSessionsService.COLLECTION_NAME).document(session_id)
        batch.update(session_ref, {
            "status": completion_status,
            "endedAt": SERVER_TIMESTAMP,
            "ended_at": SERVER_TIMESTAMP
        })

        try:
            await batch.commit()
            logger.info("Firestore: Session %s marked as %s", session_id, completion_status)

            # Blind SmartBoard notification (Issue 5):
            # Push real-time session_ended event to any WebSocket clients connected
            # to this session's room (e.g. SmartBoard, Faculty app).
            # The SmartBoard listens for this message to immediately kill QR display.
            try:
                from app.services.system.websocket_manager import manager
                await manager.broadcast_to_room(
                    room_id=f"session_{session_id}",
                    message={
                        "type": "session_ended",
                        "session_id": session_id,
                        "status": completion_status,
                        "timestamp": datetime.now(UTC).isoformat(),
                    },
                )
            except Exception as ws_err:
                logger.warning("WebSocket broadcast failed for session %s: %s", session_id, ws_err)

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
        Validate a TOTP token against the canonical session:{id} HSET.

        Reconstructs the full secret from the split-knowledge pieces
        (session_secret_half1 + hardware_id) at validation time — the full
        secret never persists anywhere.

        Reads all fields with one HGETALL (no json.loads overhead).
        The HSET is hydrated by ignition_service._hydrate_thundering_bird
        with only validation-critical fields: session_secret_half1, hardware_id,
        lat, lng, radius.

        Key exists = session is active (end_active_session deletes the key).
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
            full_secret, token,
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
                # Safety TTL (P3): prevents key leak if session crashes without cleanup
                await redis_core.redis_client.expire(f"present_count:{session_id}", 14400)

                expected_raw = await redis_core.redis_client.hget(
                    f"session:{session_id}", "expected_count",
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
            logger.info("Session %s is FULL (%d/%d). Ending session.", session_id, present_count, expected_count)
            await ActiveSessionsService.end_active_session(session_id, completion_status="completed")
            return True

        return False
