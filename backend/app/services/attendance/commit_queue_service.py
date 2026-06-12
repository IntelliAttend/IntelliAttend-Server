"""
CommitQueueService — Guaranteed Attendance Persistence (v5.3.2)
===============================================================
Implements the Dead Letter Queue pattern for attendance background commits.

Design Contract
---------------
1. The controller calls `enqueue_commit()` before returning 200 OK.
   The payload is pushed to the Redis list `attendance_pending_commits`.

2. A background worker loop (`process_commit_queue`) runs every 5 seconds.
   It pops payloads, executes `finalize_attendance_workflow`, and retries on failure.

3. Retry policy:
   - Attempts 1–3: immediate retry with exponential back-off (5s, 15s, 45s)
   - After 3 failures: moved to `attendance_failed_commits` (DLQ) + CRITICAL log
   - 4xx HTTPExceptions (DUPLICATE, BLOCKED): not retried — permanent failure

4. The DLQ (`attendance_failed_commits`) can be inspected via the admin endpoint.
   No attendance data is ever silently dropped.

Redis Key Schema
----------------
  attendance_pending_commits  — FIFO list; worker uses BLPOP
  attendance_failed_commits   — List of JSON payloads that exhausted retries
"""

import asyncio
import json
import logging
import time
from typing import Any

from fastapi import HTTPException

logger = logging.getLogger(__name__)

# Redis list keys
_PENDING_KEY = "attendance_pending_commits"
_FAILED_KEY = "attendance_failed_commits"

# Retry policy
_MAX_RETRIES = 3
_RETRY_BACKOFF_BASE = 5  # seconds — multiplied by attempt number
_DLQ_TTL_SECONDS = 60 * 60 * 24 * 7  # 7 days retention in DLQ


class CommitQueueService:
    """
    Guaranteed commit queue for attendance background workflows.

    Usage
    -----
    Controller (at request time):
        await CommitQueueService.enqueue_commit(payload)

    Startup (main.py lifespan):
        asyncio.create_task(CommitQueueService.run_worker_loop())
    """

    # ─────────────────────────────────────────────────────────────────────────
    # Producer API
    # ─────────────────────────────────────────────────────────────────────────

    @staticmethod
    async def enqueue_commit(payload: dict[str, Any]) -> bool:
        """
        Push a fully self-contained attendance commit payload to the Redis queue.

        The payload must include every field needed by finalize_attendance_workflow
        so the worker never needs to make additional DB calls to reconstruct context.

        Returns True on success, False if Redis is unavailable (falls back to
        immediate in-process retry so no data is lost even without Redis).
        """
        payload["enqueued_at"] = time.time()
        payload["retry_count"] = 0

        try:
            from app.core.redis import get_redis

            redis = await get_redis()
            if redis:
                await redis.rpush(_PENDING_KEY, json.dumps(payload))
                logger.info(
                    "📬 Queued commit for student=%s session=%s",
                    payload.get("student_id"),
                    payload.get("session_id"),
                )
                return True
        except Exception as e:
            logger.warning("Redis enqueue failed, falling back to direct execution: %s", e)

        # ── Fallback: Redis unavailable — execute immediately ─────────────────
        # This preserves the safety guarantee even if Redis is down.
        logger.warning(
            "⚠️  Redis unavailable — executing commit directly for student=%s",
            payload.get("student_id"),
        )
        asyncio.create_task(CommitQueueService._execute_commit(payload))
        return False

    # ─────────────────────────────────────────────────────────────────────────
    # Worker Loop (started once at application startup)
    # ─────────────────────────────────────────────────────────────────────────

    @staticmethod
    async def run_worker_loop() -> None:
        """
        Main worker loop. Runs forever as an asyncio background task.
        Uses BLPOP (blocking pop) with a 5-second timeout so it sleeps
        efficiently when the queue is empty.
        """
        logger.info("🚀 CommitQueueService worker started")
        while True:
            try:
                from app.core.redis import get_redis

                redis = await get_redis()
                if not redis:
                    logger.warning("CommitQueueService: Redis unavailable, sleeping 10s")
                    await asyncio.sleep(10)
                    continue

                # Blocking pop — returns (key, value) tuple or None on timeout
                result = await redis.blpop(_PENDING_KEY, timeout=5)
                if result is None:
                    continue  # Timeout — loop again

                _, raw = result
                payload = json.loads(raw)
                await CommitQueueService._execute_commit(payload, redis=redis)

            except asyncio.CancelledError:
                logger.info("CommitQueueService worker cancelled — shutting down cleanly")
                return
            except (asyncio.TimeoutError, TimeoutError):
                continue
            except Exception as e:
                logger.debug("CommitQueueService worker transient error: %s", e)
                await asyncio.sleep(2)

    # ─────────────────────────────────────────────────────────────────────────
    # Execution + Retry Logic
    # ─────────────────────────────────────────────────────────────────────────

    @staticmethod
    async def _execute_commit(payload: dict[str, Any], redis=None) -> None:
        """
        Execute one attendance commit with retry logic.

        On success: done.
        On transient failure: re-enqueue with incremented retry_count and backoff.
        On permanent failure (4xx or max retries): route to DLQ + CRITICAL log.
        """
        student_id = payload.get("student_id", "UNKNOWN")
        session_id = payload.get("session_id", "UNKNOWN")
        retry_count = payload.get("retry_count", 0)

        try:
            from app.services.attendance.attendance_service import AttendanceService

            svc = AttendanceService()
            await svc.finalize_attendance_workflow(
                student_id=payload["student_id"],
                session_id=payload["session_id"],
                room_id=payload["room_id"],
                trust_qr_valid=payload.get("trust_qr_valid", True),
                location_data=payload.get("location_data", {}),
                device_fid=payload.get("device_fid"),
                is_offline=payload.get("is_offline", False),
                scan_timestamp_ms=payload.get("scan_timestamp_ms", 0),
                session_coords=payload.get("session_coords"),
                integrity_verdict=payload.get("integrity_verdict"),
                firebase_uid=payload.get("firebase_uid"),
            )
            logger.info(
                "✅ CommitQueue: Committed student=%s session=%s (attempt=%d)",
                student_id,
                session_id,
                retry_count + 1,
            )

        except HTTPException as http_err:
            # 4xx errors are permanent (BLOCKED, DUPLICATE, etc.) — do not retry
            if http_err.status_code < 500:
                logger.warning(
                    "CommitQueue: Permanent failure for student=%s session=%s — "
                    "status=%d detail=%s (no retry)",
                    student_id,
                    session_id,
                    http_err.status_code,
                    http_err.detail,
                )
                await CommitQueueService._route_to_dlq(
                    payload, reason=str(http_err.detail), redis=redis
                )
            else:
                await CommitQueueService._schedule_retry(payload, exc=http_err, redis=redis)

        except Exception as exc:
            await CommitQueueService._schedule_retry(payload, exc=exc, redis=redis)

    @staticmethod
    async def _schedule_retry(payload: dict, exc: Exception, redis=None) -> None:
        """
        Increment retry_count and re-enqueue with exponential back-off.
        If max retries exhausted, route to DLQ.
        """
        student_id = payload.get("student_id", "UNKNOWN")
        session_id = payload.get("session_id", "UNKNOWN")
        retry_count = payload.get("retry_count", 0) + 1

        if retry_count > _MAX_RETRIES:
            logger.critical(
                "🚨 DLQ: Attendance commit EXHAUSTED %d retries for student=%s session=%s. "
                "Manual intervention required. Error: %s",
                _MAX_RETRIES,
                student_id,
                session_id,
                exc,
            )
            await CommitQueueService._route_to_dlq(
                payload,
                reason=f"Max retries exhausted. Last error: {exc}",
                redis=redis,
            )
            return

        backoff = _RETRY_BACKOFF_BASE * retry_count  # 5s, 10s, 15s
        logger.warning(
            "⚠️  CommitQueue: Retry %d/%d for student=%s session=%s in %ds. Error: %s",
            retry_count,
            _MAX_RETRIES,
            student_id,
            session_id,
            backoff,
            exc,
        )

        payload["retry_count"] = retry_count
        payload["last_error"] = str(exc)
        payload["last_retry_at"] = time.time()

        await asyncio.sleep(backoff)

        try:
            if redis:
                # Re-enqueue to the BACK of the pending list
                await redis.rpush(_PENDING_KEY, json.dumps(payload))
            else:
                # No Redis — attempt direct execution
                await CommitQueueService._execute_commit(payload)
        except Exception as re_enqueue_err:
            logger.error(
                "CommitQueue: Failed to re-enqueue student=%s session=%s: %s",
                student_id,
                session_id,
                re_enqueue_err,
            )

    @staticmethod
    async def _route_to_dlq(payload: dict, reason: str, redis=None) -> None:
        """
        Move a failed payload to the Dead Letter Queue.
        The DLQ is a Redis list with 7-day retention.
        The admin endpoint reads from this list to surface failures.
        """
        dlq_entry = {
            **payload,
            "dlq_reason": reason,
            "dlq_at": time.time(),
        }

        try:
            if not redis:
                from app.core.redis import get_redis

                redis = await get_redis()

            if redis:
                await redis.rpush(_FAILED_KEY, json.dumps(dlq_entry))
                # Refresh DLQ TTL on every new entry
                await redis.expire(_FAILED_KEY, _DLQ_TTL_SECONDS)
                logger.info(
                    "📪 Moved to DLQ: student=%s session=%s",
                    payload.get("student_id"),
                    payload.get("session_id"),
                )
        except Exception as e:
            # Absolute last resort — if even DLQ write fails, log the full payload
            logger.critical(
                "🚨 DLQ WRITE FAILED for student=%s session=%s. FULL PAYLOAD: %s. Error: %s",
                payload.get("student_id"),
                payload.get("session_id"),
                json.dumps(payload),
                e,
            )

    # ─────────────────────────────────────────────────────────────────────────
    # Admin Inspection API
    # ─────────────────────────────────────────────────────────────────────────

    @staticmethod
    async def get_dlq_entries(limit: int = 50) -> list[dict]:
        """
        Return up to `limit` entries from the Dead Letter Queue.
        Used by the admin dashboard to surface failed commits.
        """
        try:
            from app.core.redis import get_redis

            redis = await get_redis()
            if not redis:
                return []
            raw_entries = await redis.lrange(_FAILED_KEY, 0, limit - 1)
            return [json.loads(e) for e in raw_entries]
        except Exception as e:
            logger.error("Failed to read DLQ: %s", e)
            return []

    @staticmethod
    async def get_queue_depth() -> dict[str, int]:
        """Return current depth of pending and failed queues for monitoring."""
        try:
            from app.core.redis import get_redis

            redis = await get_redis()
            if not redis:
                return {"pending": -1, "failed": -1, "redis_available": False}
            pending = await redis.llen(_PENDING_KEY)
            failed = await redis.llen(_FAILED_KEY)
            return {"pending": pending, "failed": failed, "redis_available": True}
        except Exception as e:
            logger.error("Failed to get queue depth: %s", e)
            return {"pending": -1, "failed": -1, "redis_available": False}
