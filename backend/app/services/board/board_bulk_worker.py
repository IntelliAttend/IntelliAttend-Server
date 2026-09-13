"""
BoardBulkWorker — Deferred PostgreSQL writer for SmartBoard bulk attendance.

Architecture
------------
Hot path (board_mark_service.py):
    Enqueues bulk submission payload to board_bulk_queue (Redis list)

Background (this module):
    BLPOP board_bulk_queue → deserialize → BoardMarkService.mark_students()
        → on transient failure: re-queue with backoff
        → on permanent failure: drop

Retry policy:
    - Max 3 retries with exponential backoff (5s, 10s, 20s)
    - After exhaustion: payload is dropped and logged as data loss
"""

import asyncio
import json
import logging
import time
from typing import Any

logger = logging.getLogger(__name__)

_QUEUE_KEY = "board_bulk_queue"
_RETRY_BACKOFF_SECONDS = 5
_MAX_RETRIES = 3


class BoardBulkWorker:
    @staticmethod
    async def enqueue_bulk(
        session_id: str,
        present_student_ids: list[str],
        absent_student_ids: list[str],
        board_id: str,
    ) -> None:
        """Enqueue a bulk attendance submission to the Redis queue.

        This is fire-and-forget — the function returns immediately after
        enqueueing. The background worker drains the queue and retries on failure.
        """
        from app.core.redis import redis_client

        if not redis_client:
            logger.warning("Redis unavailable — skipping bulk enqueue for session=%s", session_id)
            return

        payload = {
            "session_id": session_id,
            "present_student_ids": present_student_ids,
            "absent_student_ids": absent_student_ids,
            "board_id": board_id,
            "enqueued_at": time.time(),
            "retry_count": 0,
        }

        await redis_client.rpush(_QUEUE_KEY, json.dumps(payload, default=str))  # type: ignore
        logger.info(
            "Enqueued bulk attendance: session=%s present=%d absent=%d",
            session_id,
            len(present_student_ids),
            len(absent_student_ids),
        )

    @staticmethod
    async def run_worker_loop() -> None:
        """Forever loop: BLPOP → mark_students → re-queue on error."""
        logger.info("BoardBulkWorker started — listening on %s", _QUEUE_KEY)
        while True:
            try:
                from app.core.redis import get_redis

                redis = await get_redis()
                if not redis:
                    logger.warning("BoardBulkWorker: Redis unavailable, sleeping 10s")
                    await asyncio.sleep(10)
                    continue

                result = await redis.blpop(_QUEUE_KEY, timeout=5)  # type: ignore
                if result is None:
                    continue

                _, raw = result
                payload = json.loads(raw)
                await BoardBulkWorker._process(payload)

            except asyncio.CancelledError:
                logger.info("BoardBulkWorker cancelled — shutting down")
                return
            except json.JSONDecodeError:
                logger.error("BoardBulkWorker: malformed payload, skipping")
                continue
            except Exception as e:
                logger.error("BoardBulkWorker: unexpected error: %s", e)
                await asyncio.sleep(2)

    @staticmethod
    async def _process(payload: dict[str, Any]) -> None:
        """Process one bulk attendance payload by calling BoardMarkService."""
        from app.services.board.board_mark_service import BoardMarkService

        session_id = payload.get("session_id", "UNKNOWN")
        board_id = payload.get("board_id", "smartboard")
        present_ids = payload.get("present_student_ids", [])
        absent_ids = payload.get("absent_student_ids", [])

        try:
            result = await BoardMarkService.mark_students(
                session_id=session_id,
                present_student_ids=present_ids,
                absent_student_ids=absent_ids,
                board_id=board_id,
            )
            logger.debug(
                "Bulk attendance committed: session=%s present=%d absent=%d",
                session_id,
                result["present"],
                result["absent"],
            )
        except ValueError as e:
            error_code = str(e)
            if error_code in ("SESSION_NOT_FOUND", "SESSION_INACTIVE"):
                logger.warning(
                    "Bulk attendance dropped (permanent): session=%s error=%s",
                    session_id,
                    error_code,
                )
            else:
                await BoardBulkWorker._requeue(payload)
        except Exception as e:
            logger.warning(
                "Bulk attendance failed for session=%s: %s",
                session_id,
                e,
            )
            await BoardBulkWorker._requeue(payload)

    @staticmethod
    async def _requeue(payload: dict[str, Any]) -> None:
        """Push the payload back to the queue with exponential back-off."""
        retry_count = payload.get("retry_count", 0) + 1
        payload["retry_count"] = retry_count
        payload["last_error"] = str(payload.get("last_error", ""))
        payload["last_retry_at"] = time.time()

        if retry_count > _MAX_RETRIES:
            logger.error(
                "Bulk attendance DROPPED after %d retries: session=%s",
                _MAX_RETRIES,
                payload.get("session_id", "?"),
            )
            return

        backoff = _RETRY_BACKOFF_SECONDS * min(retry_count, 6)
        await asyncio.sleep(backoff)

        try:
            from app.core.redis import redis_client

            if redis_client:
                await redis_client.rpush(_QUEUE_KEY, json.dumps(payload, default=str))  # type: ignore
                logger.info(
                    "Re-queued bulk attendance (attempt %d): session=%s",
                    retry_count,
                    payload.get("session_id", "?"),
                )
        except Exception as e:
            logger.error(
                "Failed to re-queue bulk attendance: %s — DATA LOSS RISK",
                payload.get("session_id"),
                e,
            )
