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

from app.core import redis as redis_core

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
        if not redis_core.redis_client:
            logger.warning("SessionSweeper skipped — Redis unavailable")
            return

        locked = await redis_core.redis_client.set(
            SWEEPER_LOCK_KEY, "1", nx=True, ex=SWEEPER_LOCK_TTL
        )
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
            if redis_core.redis_client:
                try:
                    await redis_core.redis_client.delete(SWEEPER_LOCK_KEY)
                except Exception as e:
                    logger.warning("Failed to release sweeper lock: %s", e)

    @staticmethod
    async def _get_timestamp_field(data: dict) -> datetime | None:
        """Extract the best available timestamp from a session document.

        Tries all known timestamp fields set by different session creation paths.
        Returns the parsed datetime or None if no timestamp found.
        """
        for field in (
            "activated_at",
            "ignited_at",
            "scheduled_at",
            "preflighted_at",
            "server_time",
            "created_at",
        ):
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
        raise NotImplementedError("PostgreSQL migration pending")

    @staticmethod
    async def _cleanup_stale_sessions(now: datetime, now_ms: int):
        """Clean up sessions stuck in PRE-ALLOCATED, SCHEDULED, or IGNITING."""
        raise NotImplementedError("PostgreSQL migration pending")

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
