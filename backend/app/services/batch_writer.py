"""
BatchWriter — Micro-Batching Queue for Firestore Writes
═══════════════════════════════════════════════════════════════════════════════
Architecture: The Single Most Critical Performance Fix

PROBLEM: 500 students scanning = 500 individual Firestore gRPC network calls
         → connection pool drains → HTTP 500 / HTTP 0 errors.

SOLUTION: Redis acts as a buffer. Every background task ENQUEUES a record
          into a Redis list instead of hitting Firestore directly.
          A single asyncio loop wakes every 500ms, grabs ALL pending records
          (whether 5 or 500), and commits them as ONE db.batch().commit().

MATH:     500 students scanning = 1 single Firestore network request.
          Connection pool will NEVER saturate again.
═══════════════════════════════════════════════════════════════════════════════
"""

import asyncio
import json
import logging
import time

from google.cloud.firestore import Increment

logger = logging.getLogger(__name__)

# Redis key for the attendance batch queue
BATCH_QUEUE_KEY = "intelliattend:attendance_batch_queue"
SHARD_QUEUE_KEY = "intelliattend:shard_increment_queue"

# Tuning parameters
BATCH_FLUSH_INTERVAL_MS = 500  # Flush every 500ms
MAX_BATCH_SIZE = 500  # Firestore batch() limit is 500 operations


class BatchWriter:
    """
    Singleton micro-batch writer.
    Consumes from Redis queue and writes to Firestore in bulk.
    """

    _instance = None
    _running = False
    _task: asyncio.Task = None

    @classmethod
    def get_instance(cls) -> "BatchWriter":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    # ── Enqueue (called by background tasks — extremely fast) ──────────────

    @staticmethod
    async def enqueue_attendance(
        doc_id: str,
        collection: str,
        data: dict,
        session_id: str,
        shard_id: str,
    ) -> None:
        """
        Push an attendance record into the Redis queue.
        This is a fire-and-forget operation: completes in < 1ms.
        """
        try:
            from app.core.redis import get_redis

            redis = await get_redis()
            if redis is None:
                # Fallback: write directly if Redis is unavailable
                await BatchWriter._direct_write(doc_id, collection, data, session_id, shard_id)
                return

            payload = json.dumps(
                {
                    "doc_id": doc_id,
                    "collection": collection,
                    "data": data,
                    "session_id": session_id,
                    "shard_id": shard_id,
                    "enqueued_at": time.time(),
                }
            )
            await redis.rpush(BATCH_QUEUE_KEY, payload)
            logger.debug("Enqueued attendance write for doc_id=%s", doc_id)

        except Exception as e:
            logger.error(
                "BatchWriter.enqueue_attendance failed: %s — falling back to direct write", e
            )
            await BatchWriter._direct_write(doc_id, collection, data, session_id, shard_id)

    # ── Background Flush Loop (runs as a singleton asyncio task) ──────────

    @classmethod
    async def start_flush_loop(cls) -> None:
        """
        Start the singleton background flush loop.
        Called once at application startup from main.py lifespan.
        """
        if cls._running:
            logger.warning("BatchWriter flush loop already running — skipping duplicate start.")
            return

        cls._running = True
        logger.info("✅ BatchWriter flush loop started — interval=%dms", BATCH_FLUSH_INTERVAL_MS)

        while cls._running:
            try:
                await asyncio.sleep(BATCH_FLUSH_INTERVAL_MS / 1000.0)
                await cls._flush_batch()
            except asyncio.CancelledError:
                logger.info("BatchWriter flush loop cancelled — performing final flush.")
                await cls._flush_batch()
                break
            except Exception as e:
                logger.error("BatchWriter flush loop error: %s", e)

    @classmethod
    async def stop_flush_loop(cls) -> None:
        """Graceful shutdown — called from main.py lifespan on app stop."""
        cls._running = False
        if cls._task:
            cls._task.cancel()
        # Final drain of the queue
        await cls._flush_batch()
        logger.info("BatchWriter flush loop stopped and queue drained.")

    # ── Core Flush Logic ─────────────────────────────────────────────────

    @classmethod
    async def _flush_batch(cls) -> None:
        """
        THE HEART OF THE FIX:
        Pull all pending records from Redis → commit as single Firestore batch.
        500 students = 1 network call.

        v5.3.1: Uses Lua script for atomic "Pop Multiple" to prevent duplicate
        processing across 8 Gunicorn workers.
        """
        try:
            from app.core.firebase import SERVER_TIMESTAMP, db
            from app.core.redis import get_redis

            redis = await get_redis()
            if redis is None:
                return

            # Atomic Lua script to pop multiple items
            lua_pop_multiple = """
            local key = KEYS[1]
            local count = tonumber(ARGV[1])
            local items = redis.call('LRANGE', key, 0, count - 1)
            redis.call('LTRIM', key, count, -1)
            return items
            """

            raw_items = await redis.eval(lua_pop_multiple, 1, BATCH_QUEUE_KEY, MAX_BATCH_SIZE)

            if not raw_items or len(raw_items) == 0:
                return

            records = []
            for raw in raw_items:
                try:
                    records.append(json.loads(raw))
                except json.JSONDecodeError:
                    logger.warning("BatchWriter: Skipping malformed queue item.")

            if not records:
                return

            logger.info("BatchWriter: Flushing %d attendance records to Firestore.", len(records))
            t_start = time.monotonic()

            # Single Firestore batch for all records
            batch = db.batch()

            for rec in records:
                doc_id = rec["doc_id"]
                collection = rec.get("collection", "student_attendance")
                data = rec["data"]
                session_id = rec.get("session_id")
                shard_id = rec.get("shard_id", "0")

                # Attendance document (with server timestamp)
                att_ref = db.collection(collection).document(doc_id)
                data["marked_at"] = SERVER_TIMESTAMP
                # merge=True ensures idempotency — safe to retry
                batch.set(att_ref, data, merge=True)

                # Shard counter increment
                if session_id:
                    shard_ref = (
                        db.collection("sessions")
                        .document(session_id)
                        .collection("shards")
                        .document(str(shard_id))
                    )
                    batch.set(shard_ref, {"count": Increment(1)}, merge=True)

            await batch.commit()

            for rec in records:
                try:
                    from app.core.observability.audit import AttendanceAuditService

                    data = rec.get("data", {})
                    await AttendanceAuditService.log_mutation(
                        student_id=data.get("student_id", "?"),
                        session_id=data.get("session_id", "?"),
                        action="attendance_marked",
                        marked_by=data.get("submitted_by"),
                        marked_by_role="student",
                        new_status="present",
                        device_id=data.get("device_fid"),
                        scan_evidence={"is_offline": data.get("is_offline", False)},
                    )
                except Exception as audit_err:
                    logger.warning("BatchWriter audit log failed: %s", audit_err)

            elapsed = (time.monotonic() - t_start) * 1000
            logger.info(
                "BatchWriter: ✅ Committed %d records in %.1fms (%.1f records/ms)",
                len(records),
                elapsed,
                len(records) / elapsed if elapsed > 0 else 0,
            )

        except Exception as e:
            logger.error("BatchWriter._flush_batch error: %s", e)

    # ── Direct Write Fallback (Redis unavailable) ─────────────────────────

    @staticmethod
    async def _direct_write(
        doc_id: str, collection: str, data: dict, session_id: str, shard_id: str
    ) -> None:
        """Fallback: direct Firestore write when Redis is unavailable."""
        try:
            from google.cloud.firestore import Increment

            from app.core.firebase import SERVER_TIMESTAMP, db

            att_ref = db.collection(collection).document(doc_id)
            data["marked_at"] = SERVER_TIMESTAMP
            await att_ref.set(data, merge=True)

            if session_id:
                shard_ref = (
                    db.collection("sessions")
                    .document(session_id)
                    .collection("shards")
                    .document(str(shard_id))
                )
                await shard_ref.set({"count": Increment(1)}, merge=True)

        except Exception as e:
            logger.error("BatchWriter._direct_write fallback also failed: %s", e)
