"""
Session Sweeper — standalone background task for session lifecycle management.

Operates independently of WarmingService. Handles edge cases that the
WarmingService lifecycle loop might miss:
  - Zombie active sessions past timetable end time + grace
  - Sessions stuck in PRE-ALLOCATED/SCHEDULED/IGNITING that never activated
  - Server restart recovery (checks state fresh on each cycle)

Can run as:
  1. Background asyncio task in main.py lifespan
  2. Standalone script via Cloud Scheduler

Safety: Every termination checks current status before acting to prevent
race conditions with the SmartBoard or faculty-initiated ends.
"""

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta

from app.core.firebase import SERVER_TIMESTAMP, db
from app.core.redis import redis_client

logger = logging.getLogger(__name__)

SWEEPER_LOCK_KEY = "sweeper:lifecycle:lock"
SWEEPER_LOCK_TTL = 180
SCAN_INTERVAL_SECONDS = 180
ACTIVE_SESSION_TIMEOUT_MINUTES = 180  # 3 hours max for any active session
SCHEDULED_STALE_MINUTES = 15  # sessions stuck in scheduled >15min past start
IGNITING_STALE_MINUTES = 10  # sessions stuck in igniting >10min
GRACE_AFTER_END_MINUTES = 10  # grace period after timetable end_time


class SessionSweeper:

    @staticmethod
    async def run_forever():
        """Main loop — runs sweeps at SCAN_INTERVAL_SECONDS."""
        logger.info("SessionSweeper started (interval=%ss)", SCAN_INTERVAL_SECONDS)
        while True:
            try:
                await SessionSweeper._sweep_once()
            except asyncio.CancelledError:
                logger.info("SessionSweeper cancelled")
                raise
            except Exception as e:
                logger.error("SessionSweeper error: %s", e)
            await asyncio.sleep(SCAN_INTERVAL_SECONDS)

    @staticmethod
    async def _sweep_once():
        """Single sweep cycle — acquire distributed lock, then sweep."""
        if not redis_client:
            logger.warning("SessionSweeper skipped — Redis unavailable")
            return

        locked = await redis_client.set(SWEEPER_LOCK_KEY, "1", nx=True, ex=SWEEPER_LOCK_TTL)
        if not locked:
            logger.debug("SessionSweeper lock held by another instance")
            return

        try:
            now = datetime.now(UTC)
            now_ms = int(time.time() * 1000)

            await SessionSweeper._terminate_expired_active(now, now_ms)
            await SessionSweeper._cleanup_stale_sessions(now, now_ms)

        except Exception as e:
            logger.error("SessionSweeper sweep failed: %s", e)
        finally:
            if redis_client:
                try:
                    await redis_client.delete(SWEEPER_LOCK_KEY)
                except Exception:
                    pass

    @staticmethod
    async def _get_timestamp_field(data: dict) -> datetime | None:
        """Extract the best available timestamp from a session document.

        Tries all known timestamp fields set by different session creation paths.
        Returns the parsed datetime or None if no timestamp found.
        """
        for field in ("activated_at", "ignited_at", "scheduled_at", "preflighted_at", "server_time", "created_at"):
            raw = data.get(field)
            if raw:
                try:
                    if isinstance(raw, str):
                        return datetime.fromisoformat(raw)
                    return raw.replace(tzinfo=UTC) if raw.tzinfo is None else raw
                except Exception:
                    continue
        return None

    @staticmethod
    async def _terminate_expired_active(now: datetime, now_ms: int):
        """End active sessions that exceed timetable end_time + grace.

        Two termination paths:
          1. Sessions with timetable end_time → end_time + 10min grace
          2. Sessions without end_time (ad-hoc) → activated_at + 180min absolute timeout
        """
        from google.cloud.firestore import FieldFilter

        logger.debug("Sweeping expired active sessions...")
        count = 0

        try:
            active_docs = db.collection("sessions").where(
                filter=FieldFilter("status", "==", "active")
            ).stream()

            async for doc in active_docs:
                try:
                    data = doc.to_dict()
                    session_id = doc.id
                    end_time = data.get("end_time")

                    if end_time:
                        if isinstance(end_time, str):
                            end_dt = datetime.fromisoformat(end_time)
                        else:
                            end_dt = end_time.replace(tzinfo=UTC) if end_time.tzinfo is None else end_time
                        deadline = end_dt + timedelta(minutes=GRACE_AFTER_END_MINUTES)
                    else:
                        created_dt = await SessionSweeper._get_timestamp_field(data)
                        if not created_dt:
                            logger.warning(
                                "Sweeper skipping active session %s — no end_time or timestamp field",
                                session_id,
                            )
                            continue
                        deadline = created_dt + timedelta(minutes=ACTIVE_SESSION_TIMEOUT_MINUTES)
                        logger.debug(
                            "Sweeper using absolute timeout for ad-hoc session %s (activated_at=%s, deadline=%s)",
                            session_id, created_dt.isoformat(), deadline.isoformat(),
                        )

                    if now < deadline:
                        continue

                    logger.info(
                        "Sweeper terminating expired session %s (ended at %s, grace ended %s)",
                        session_id, end_dt.isoformat() if end_time else "N/A", deadline.isoformat(),
                    )
                    await SessionSweeper._end_session(session_id, "expired")
                    count += 1

                except Exception as e:
                    logger.warning("Sweeper failed to process active session %s: %s", doc.id, e)

        except Exception as e:
            logger.error("Sweeper active session query failed: %s", e)

        if count:
            logger.info("SessionSweeper terminated %d expired active sessions", count)

    @staticmethod
    async def _cleanup_stale_sessions(now: datetime, now_ms: int):
        """Clean up sessions stuck in PRE-ALLOCATED, SCHEDULED, or IGNITING."""
        from google.cloud.firestore import FieldFilter

        for stale_status, max_age_minutes, terminal_status in [
            ("pre-allocated", SCHEDULED_STALE_MINUTES, "expired"),
            ("scheduled", SCHEDULED_STALE_MINUTES, "expired"),
            ("igniting", IGNITING_STALE_MINUTES, "expired"),
        ]:
            count = 0
            try:
                docs = db.collection("sessions").where(
                    filter=FieldFilter("status", "==", stale_status)
                ).stream()

                async for doc in docs:
                    try:
                        data = doc.to_dict()
                        session_id = doc.id
                        created_dt = await SessionSweeper._get_timestamp_field(data)

                        if not created_dt:
                            logger.warning(
                                "Sweeper skipping stale %s session %s — no timestamp field found",
                                stale_status, session_id,
                            )
                            continue

                        age_minutes = (now - created_dt).total_seconds() / 60

                        if age_minutes < max_age_minutes:
                            continue

                        logger.info(
                            "Sweeper cleaning stale %s session %s (age=%.1fmin, limit=%dmin)",
                            stale_status, session_id, age_minutes, max_age_minutes,
                        )
                        await SessionSweeper._end_session(session_id, terminal_status)
                        count += 1

                    except Exception as e:
                        logger.warning("Sweeper stale session error %s: %s", doc.id, e)

            except Exception as e:
                logger.error("Sweeper query for stale %s failed: %s", stale_status, e)

            if count:
                logger.info("SessionSweeper cleaned %d stale %s sessions", count, stale_status)

    @staticmethod
    async def _end_session(session_id: str, status: str = "expired"):
        """End a session — updates Firestore, cleans Redis."""
        from app.services.auth.active_sessions_service import ActiveSessionsService

        try:
            await ActiveSessionsService.end_active_session(session_id, completion_status=status)
        except Exception as e:
            logger.error("Sweeper end_session failed for %s: %s", session_id, e)

    @staticmethod
    async def sweep_once_now() -> dict:
        """Expose sweep for manual/Cloud Scheduler invocation."""
        await SessionSweeper._sweep_once()
        return {"status": "ok", "swept_at": datetime.now(UTC).isoformat()}
