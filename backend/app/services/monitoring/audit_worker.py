"""
AuditWorker — Durable Firestore audit consumer for v2 scan path.

Replaces the unsafe asyncio.create_task fire-and-forget pattern with a
persistent Redis BRPOP consumer.  If Firestore is down, the payload stays
in the queue and is retried.

Architecture
------------
Hot path (student_scan_service.py):
    LPUSH attendance_audit_queue <json>   # ~0.5ms, never blocks

Background (this module):
    BRPOP attendance_audit_queue 0        # blocks until work arrives
        → batch write to Firestore:
            1. student_attendance/{audit_id}
            2. ActiveSessions/{sid}/Attendance/{student_id}
        → on failure: RPUSH back + sleep 5s
"""

import asyncio
import json
import logging
import time
from datetime import UTC, datetime
from typing import Any

logger = logging.getLogger(__name__)

_QUEUE_KEY = "attendance_audit_queue"
_RETRY_BACKOFF_SECONDS = 5


class AuditWorker:

    @staticmethod
    async def run_worker_loop() -> None:
        """Forever loop: BRPOP → batch Firestore write → re-queue on error."""
        logger.info("AuditWorker started — listening on %s", _QUEUE_KEY)
        while True:
            try:
                from app.core.redis import get_redis

                redis = await get_redis()
                if not redis:
                    logger.warning("AuditWorker: Redis unavailable, sleeping 10s")
                    await asyncio.sleep(10)
                    continue

                # Blocking pop — waits up to 5s for work
                result = await redis.brpop(_QUEUE_KEY, timeout=5)
                if result is None:
                    continue

                _, raw = result
                payload = json.loads(raw)
                await AuditWorker._commit(payload, redis=redis)

            except asyncio.CancelledError:
                logger.info("AuditWorker cancelled — shutting down")
                return
            except json.JSONDecodeError:
                logger.error("AuditWorker: malformed payload, skipping")
                continue
            except Exception as e:
                logger.error("AuditWorker: unexpected error: %s", e)
                await asyncio.sleep(2)

    # ── Private ─────────────────────────────────────────────────────────────

    @staticmethod
    async def _commit(payload: dict[str, Any], redis=None) -> None:
        """Write one audit payload to Firestore. Re-queue on failure."""
        session_id = payload.get("session_id", "UNKNOWN")
        student_id = payload.get("student_id", "UNKNOWN")

        try:
            from app.core.firebase import SERVER_TIMESTAMP, db

            audit_id = f"{student_id}_{session_id}"
            record = {
                "student_id": student_id,
                "session_id": session_id,
                "timestamp": payload.get("timestamp", SERVER_TIMESTAMP),
                "device_id": payload.get("device_id", "unknown"),
                "scan_coordinates": payload.get("scan_coordinates"),
                "validation_method": payload.get("validation_method", "QR_TOTP"),
                "status": "present",
                "qr_valid": payload.get("qr_valid", True),
                "gps_distance_meters": payload.get("gps_distance_meters"),
                "gps_valid": payload.get("gps_valid"),
                "device_match": payload.get("device_match", False),
                "is_mocked": payload.get("is_mocked", False),
                "trust_score": payload.get("trust_score", 0),
                "flags": payload.get("flags", []),
                "verified_by": payload.get("verified_by", "v2_fast_scan"),
                "recorded_at": SERVER_TIMESTAMP,
            }

            batch = db.batch()

            # 1. Master audit log
            batch.set(
                db.collection("student_attendance").document(audit_id),
                record,
                merge=True,
            )

            # 2. Sentinel live UI subcollection — wakes up the Firestore listener
            # REMOVED for cost optimization (P0). Using WebSocket broadcast instead.
            # batch.set(...)

            # 3. Hierarchical audit trail: classes/{course_id}/sessions/{session_id}/attendance/{student_id}
            # REMOVED for cost optimization (P0). student_attendance is the single source of truth.

            await batch.commit()

            # Real-time UI notification via WebSocket (Zero-Cost)
            try:
                from app.services.system.websocket_manager import manager
                await manager.broadcast_to_room(
                    room_id=f"session_{session_id}",
                    message={
                        "type": "ATTENDANCE_MARKED",
                        "student_id": student_id,
                        "status": "PRESENT",
                        "trust_score": payload.get("trust_score", 0),
                        "recorded_at": datetime.now(UTC).isoformat(),
                    }
                )
            except Exception as e:
                logger.warning("WebSocket broadcast failed in worker for %s: %s", student_id, e)

            logger.debug(
                "Audit committed: %s in session %s (trust=%d)",
                student_id, session_id, payload.get("trust_score", 0),
            )

        except Exception as e:
            logger.warning(
                "Audit commit failed for %s/%s — re-queuing. Error: %s",
                student_id, session_id, e,
            )
            await AuditWorker._requeue(payload, redis=redis)

    @staticmethod
    async def _requeue(payload: dict[str, Any], redis=None) -> None:
        """Push the payload back to the queue with exponential back-off."""
        retry_count = payload.get("retry_count", 0) + 1
        payload["retry_count"] = retry_count
        payload["last_error"] = payload.get("last_error", "")
        payload["last_retry_at"] = time.time()

        backoff = _RETRY_BACKOFF_SECONDS * min(retry_count, 6)  # 5, 10, 15, 20, 25, 30
        await asyncio.sleep(backoff)

        try:
            if redis:
                await redis.rpush(_QUEUE_KEY, json.dumps(payload))
                logger.info(
                    "Re-queued audit (attempt %d): %s/%s",
                    retry_count,
                    payload.get("session_id", "?"),
                    payload.get("student_id", "?"),
                )
        except Exception as e:
            logger.error(
                "Failed to re-queue audit payload: %s — DATA LOSS RISK: %s",
                payload.get("student_id"), e,
            )
