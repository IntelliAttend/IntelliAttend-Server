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
          1. Sessions with timetable slot end_time → end_time + grace
          2. Sessions without slot (ad-hoc) → started_at + ACTIVE_SESSION_TIMEOUT_MINUTES
        """
        from sqlalchemy import and_, select

        from app.core.database import get_session_factory
        from app.core.constants import SessionStatus
        from app.models.attendance_session import AttendanceSession

        factory = get_session_factory()
        async with factory() as db:
            # Find ACTIVE sessions
            stmt = select(AttendanceSession).where(
                AttendanceSession.status == SessionStatus.ACTIVE
            )
            result = await db.execute(stmt)
            active_sessions = result.scalars().all()

            expired_ids = []
            for s in active_sessions:
                # Path 1: Has slot → use slot end_time + grace
                if s.slot_id and s.started_at:
                    slot_stmt = select(
                        # Import here to avoid circular
                    ).select_from(
                        __import__("app.models.timetable_slot", fromlist=["TimetableSlot"]).TimetableSlot
                    ).where(
                        __import__("app.models.timetable_slot", fromlist=["TimetableSlot"]).TimetableSlot.id == s.slot_id
                    )
                    # Simpler: query raw
                    from app.models.timetable_slot import TimetableSlot
                    slot_result = await db.execute(
                        select(TimetableSlot).where(TimetableSlot.id == s.slot_id)
                    )
                    slot = slot_result.scalar_one_or_none()

                    if slot and slot.end_time:
                        # Combine session date with slot end_time to get absolute deadline
                        slot_end_dt = datetime.combine(
                            s.started_at.date(), slot.end_time
                        ).replace(tzinfo=UTC)
                        deadline = slot_end_dt + timedelta(minutes=GRACE_AFTER_END_MINUTES)
                        if now > deadline:
                            expired_ids.append(s.id)
                            logger.info(
                                "Sweeper: session %s expired (slot end %s + %sm grace)",
                                s.id, slot_end_dt.isoformat(), GRACE_AFTER_END_MINUTES,
                            )
                    else:
                        # No slot end_time — use absolute timeout
                        if s.started_at and (now - s.started_at) > timedelta(minutes=ACTIVE_SESSION_TIMEOUT_MINUTES):
                            expired_ids.append(s.id)
                            logger.info(
                                "Sweeper: session %s expired (no slot, >%sm active)",
                                s.id, ACTIVE_SESSION_TIMEOUT_MINUTES,
                            )

                # Path 2: No slot — use absolute timeout from started_at
                elif s.started_at and (now - s.started_at) > timedelta(minutes=ACTIVE_SESSION_TIMEOUT_MINUTES):
                    expired_ids.append(s.id)
                    logger.info(
                        "Sweeper: session %s expired (no slot, >%sm active)",
                        s.id, ACTIVE_SESSION_TIMEOUT_MINUTES,
                    )

            # Terminate expired sessions
            for session_id in expired_ids:
                await SessionSweeper._end_session(session_id, status="expired")

            if expired_ids:
                logger.info("Sweeper: terminated %d expired active sessions", len(expired_ids))

    @staticmethod
    async def _cleanup_stale_sessions(now: datetime, now_ms: int):
        """Clean up sessions stuck in IDLE/PREPARING/IGNITING."""
        from sqlalchemy import select

        from app.core.database import get_session_factory
        from app.core.constants import SessionStatus
        from app.models.attendance_session import AttendanceSession

        factory = get_session_factory()
        stale_statuses = [SessionStatus.IDLE, SessionStatus.PREPARING, SessionStatus.IGNITING]
        stale_limits = {
            SessionStatus.IDLE: timedelta(minutes=SCHEDULED_STALE_MINUTES),
            SessionStatus.PREPARING: timedelta(minutes=SCHEDULED_STALE_MINUTES),
            SessionStatus.IGNITING: timedelta(minutes=IGNITING_STALE_MINUTES),
        }

        async with factory() as db:
            stmt = select(AttendanceSession).where(
                AttendanceSession.status.in_(stale_statuses)
            )
            result = await db.execute(stmt)
            stale_sessions = result.scalars().all()

            stale_ids = []
            for s in stale_sessions:
                limit = stale_limits.get(s.status, timedelta(minutes=15))
                # Check against created_at (when the session was created)
                if s.created_at and (now - s.created_at) > limit:
                    stale_ids.append(s.id)
                    logger.info(
                        "Sweeper: session %s stale in %s (created %s, limit %s)",
                        s.id, s.status, s.created_at.isoformat(), limit,
                    )

            for session_id in stale_ids:
                await SessionSweeper._end_session(session_id, status="stale")

            if stale_ids:
                logger.info("Sweeper: cleaned up %d stale sessions", len(stale_ids))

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
