"""
BoardAttendanceWorker — Deferred PostgreSQL writer for SmartBoard live scans.

Architecture
------------
Hot path (attendance_service.py::record_board_attendance):
    LPUSH board_attendance_queue <json>   # ~0.5ms, never blocks on Firestore

Background (this module):
    BLPOP board_attendance_queue 0         # blocks until work arrives
        → deserialize → AttendanceService.record_attendance()
            → BatchWriter enqueue (1ms Redis write)
            → WebSocket broadcast
        → on transient failure: re-queue with backoff
        → on permanent failure (4xx): drop (already validated at request time)
"""

import asyncio
import json
import logging
import time
from typing import Any

logger = logging.getLogger(__name__)

_QUEUE_KEY = "board_attendance_queue"
_RETRY_BACKOFF_SECONDS = 5
_MAX_RETRIES = 3


class BoardAttendanceWorker:
    @staticmethod
    async def run_worker_loop() -> None:
        """Forever loop: BLPOP → record_attendance → re-queue on error."""
        logger.info("BoardAttendanceWorker started — listening on %s", _QUEUE_KEY)
        while True:
            try:
                from app.core.redis import get_redis

                redis = await get_redis()
                if not redis:
                    logger.warning("BoardAttendanceWorker: Redis unavailable, sleeping 10s")
                    await asyncio.sleep(10)
                    continue

                result = await redis.blpop(_QUEUE_KEY, timeout=5)
                if result is None:
                    continue

                _, raw = result
                payload = json.loads(raw)
                await BoardAttendanceWorker._process(payload, redis=redis)

            except asyncio.CancelledError:
                logger.info("BoardAttendanceWorker cancelled — shutting down")
                return
            except json.JSONDecodeError:
                logger.error("BoardAttendanceWorker: malformed payload, skipping")
                continue
            except Exception as e:
                logger.error("BoardAttendanceWorker: unexpected error: %s", e)
                await asyncio.sleep(2)

    @staticmethod
    async def _process(payload: dict[str, Any], redis=None) -> None:
        """Process one board attendance payload by calling record_attendance."""
        from app.services.attendance.attendance_service import AttendanceService

        student_id = payload.get("student_id", "UNKNOWN")
        session_id = payload.get("session", {}).get("id", "UNKNOWN")

        try:
            svc = AttendanceService()
            await svc.record_attendance(
                student_id=payload["student_id"],
                session=payload["session"],
                trust_result=payload["trust_result"],
                location_data=payload.get("location_data"),
                device_fid=payload.get("device_fid"),
                is_offline=payload.get("is_offline", False),
            )
            logger.debug(
                "Board attendance committed: %s in session %s",
                student_id,
                session_id,
            )

        except Exception as e:
            logger.warning(
                "Board attendance failed for %s/%s — error: %s",
                student_id,
                session_id,
                e,
            )
            await BoardAttendanceWorker._requeue(payload, redis=redis)

    @staticmethod
    async def _requeue(payload: dict[str, Any], redis=None) -> None:
        """Push the payload back to the queue with exponential back-off."""
        retry_count = payload.get("retry_count", 0) + 1
        payload["retry_count"] = retry_count
        payload["last_error"] = str(payload.get("last_error", ""))
        payload["last_retry_at"] = time.time()

        if retry_count > _MAX_RETRIES:
            logger.error(
                "Board attendance DROPPED after %d retries: %s/%s",
                _MAX_RETRIES,
                payload.get("session", {}).get("id", "?"),
                payload.get("student_id", "?"),
            )
            return

        backoff = _RETRY_BACKOFF_SECONDS * min(retry_count, 6)
        await asyncio.sleep(backoff)

        try:
            if redis:
                await redis.rpush(_QUEUE_KEY, json.dumps(payload, default=str))
                logger.info(
                    "Re-queued board attendance (attempt %d): %s/%s",
                    retry_count,
                    payload.get("session", {}).get("id", "?"),
                    payload.get("student_id", "?"),
                )
        except Exception as e:
            logger.error(
                "Failed to re-queue board attendance payload: %s — DATA LOSS RISK: %s",
                payload.get("student_id"),
                e,
            )
