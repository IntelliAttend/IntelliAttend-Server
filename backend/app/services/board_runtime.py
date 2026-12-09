"""
BoardManager — SmartBoard edge computer management.

Owns:
  - Board binding, identity verification, presence, hydration, offline sync
  - Board presence tracking (heartbeat TTL)
  - Stale board detection and session termination
"""

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.core import redis as redis_core
from app.core.tenancy.repository import scope_select

logger = logging.getLogger(__name__)

STALE_THRESHOLD_SECONDS = 2100  # 35 minutes


@dataclass
class HydrationData:
    """Board hydration payload for local caching."""

    board_id: str
    session_id: str
    roster: list[dict]
    timetable: dict | None
    geofence: dict | None
    expected_count: int


@dataclass
class AttendanceMark:
    """Individual attendance mark from offline sync."""

    student_id: str
    status: str
    timestamp: str


@dataclass
class SyncResult:
    """Result of offline mark sync."""

    accepted: int
    rejected: int
    session_id: str


class BoardRuntime:
    """Manages SmartBoard edge computers."""

    async def verify_board(self, board_id: str, session_id: str) -> bool:
        """Verify board is bound to the session's classroom."""
        from app.services.runtime_state_store import runtime_state_store

        bound_session = await runtime_state_store.get_board_binding(board_id)
        return bound_session == session_id

    async def get_board_session(self, board_id: str) -> str | None:
        """Get the session_id a board is currently bound to."""
        from app.services.runtime_state_store import runtime_state_store

        return await runtime_state_store.get_board_binding(board_id)

    async def update_presence(self, board_id: str, session_id: str) -> None:
        """Update board heartbeat timestamp in Redis."""
        r = redis_core.redis_client
        if not r:
            return
        try:
            await r.set(
                f"presence:board:{board_id}",
                json.dumps(
                    {
                        "board_id": board_id,
                        "session_id": session_id,
                        "timestamp": datetime.now(UTC).isoformat(),
                    }
                ),
                ex=300,
            )
        except Exception as e:
            logger.warning("BoardRuntime.update_presence failed for %s: %s", board_id, e)

    async def _board_is_alive(self, board_id: str) -> bool:
        """Return True if the board is demonstrably alive via Redis.

        The PostgreSQL `board_heartbeats` table alone is NOT a reliable
        liveness signal: WS-connected SmartBoards intentionally skip the
        HTTP heartbeat (see SmartBoard heartbeat_service §3), so a live
        board can sit in the DB table for hours. We therefore consult the
        live Redis keys:

        - `presence:board:{board_id}` — refreshed on every board WS ping
          (TTL 300s).
        - `board:heartbeat:{board_id}` — refreshed on every HTTP heartbeat
          (TTL 2700s).

        A board that has neither key is genuinely unreachable.
        """
        r = redis_core.redis_client
        if not r:
            return False
        try:
            if await r.exists(f"presence:board:{board_id}"):
                return True
            if await r.exists(f"board:heartbeat:{board_id}"):
                return True
        except Exception as e:
            logger.warning("BoardRuntime._board_is_alive failed for %s: %s", board_id, e)
            return False
        return False

    async def check_stale_boards(self) -> list[str]:
        """Return board_ids with heartbeats older than 35 minutes.

        Called by TaskSupervisor every 30 minutes.

        A board is only considered terminable if BOTH the PostgreSQL
        heartbeat is stale AND the board shows no live Redis presence /
        heartbeat key. This prevents force-terminating a live session when
        the board is healthy over WebSocket but has (by design) skipped
        HTTP heartbeats.
        """
        from sqlalchemy import func, select

        from app.core.database import get_session_factory
        from app.models.board_heartbeat import BoardHeartbeat
        from app.services.session_engine import session_engine

        stale_ids = []
        try:
            # This is a cross-tenant supervisor job with no request context.
            # scope_select() refuses an unscoped query, so run one scoped pass
            # per live campus instead. Off-service tenants are excluded by the
            # same gate used everywhere else after E4.1.
            from app.core.tenancy.context import tenant_scope
            from app.core.tenancy.lifecycle_gate import live_tenant_ids

            live_ids = await live_tenant_ids()
            factory = get_session_factory()
            rows = []
            async with factory() as session:
                for tenant_id in sorted(live_ids):
                    with tenant_scope(tenant_id):
                        latest_per_board = (
                            scope_select(select(
                                BoardHeartbeat.board_id,
                                func.max(BoardHeartbeat.last_heartbeat_at).label("last_hb"),
                            ), BoardHeartbeat)
                            .group_by(BoardHeartbeat.board_id)
                            .subquery()
                        )
                        q = scope_select(select(BoardHeartbeat), BoardHeartbeat).join(
                            latest_per_board,
                            (BoardHeartbeat.board_id == latest_per_board.c.board_id)
                            & (BoardHeartbeat.last_heartbeat_at == latest_per_board.c.last_hb),
                        )
                        rows.extend((await session.execute(q)).scalars().all())

            now = datetime.now(UTC)
            from app.core.tenancy.expiry import as_utc

            for hb in rows:
                if getattr(hb, "institution_id", None) not in live_ids:
                    continue
                # SQLite returns naive datetimes even for DateTime(timezone=True);
                # treat them as UTC rather than comparing naive with aware.
                age = (now - as_utc(hb.last_heartbeat_at)).total_seconds()
                if age > STALE_THRESHOLD_SECONDS:
                    stale_ids.append(hb.board_id)
                    # Staleness alert (silent-board detection): log every board
                    # that has gone quiet, even if it has no bound session to
                    # terminate. Surface these during school hours so a board
                    # stuck on the login screen is caught early.
                    logger.warning(
                        "BoardManager: board=%s silent for %.0fs (last heartbeat %s) — "
                        "check device power / Firebase credentials",
                        hb.board_id,
                        age,
                        hb.last_heartbeat_at.isoformat(),
                    )

            if stale_ids:
                from app.services.runtime_state_store import runtime_state_store

                for bid in stale_ids:
                    try:
                        if await self._board_is_alive(bid):
                            logger.info(
                                "BoardManager: board=%s DB heartbeat stale but Redis "
                                "presence/heartbeat fresh — skipping termination",
                                bid,
                            )
                            continue
                        sid = await runtime_state_store.get_board_binding(bid)
                        if sid:
                            await session_engine.end_session(sid, force=True)
                            logger.warning(
                                "BoardManager: stale board=%s auto-terminated session=%s (no heartbeat %ds)",
                                bid,
                                sid,
                                STALE_THRESHOLD_SECONDS,
                            )
                    except Exception as inner_e:
                        logger.error(
                            "BoardManager: failed to terminate session for stale board=%s: %s",
                            bid,
                            inner_e,
                        )
        except Exception as e:
            logger.error("BoardRuntime.check_stale_boards failed: %s", e)

        return stale_ids

    async def hydrate_board(self, board_id: str, session_id: str) -> HydrationData:
        """Fetch board's roster, timetable, geofence for local caching."""
        roster = []
        timetable = None
        geofence = None
        expected_count = 0

        try:
            from sqlalchemy import func, select

            from app.core.database import get_session_factory
            from app.models.attendance_session import AttendanceSession
            from app.models.enrollment import Enrollment

            factory = get_session_factory()
            async with factory() as db:
                # Get session
                session_result = await db.execute(
                    scope_select(select(AttendanceSession), AttendanceSession).where(AttendanceSession.id == session_id)
                )
                session = session_result.scalar_one_or_none()
                if not session:
                    return HydrationData(
                        board_id=board_id,
                        session_id=session_id,
                        roster=[],
                        timetable=None,
                        geofence=None,
                        expected_count=0,
                    )

                # Get roster
                roster_result = await db.execute(
                    scope_select(select(Enrollment.student_id), Enrollment).where(
                        Enrollment.section_id == session.section_id,
                        Enrollment.status == "active",
                    )
                )
                student_ids = [row[0] for row in roster_result.all()]
                expected_count = len(student_ids)

                # Resolve student names
                from app.repositories.user_repository import UserRepository

                user_repo = UserRepository()
                for sid in student_ids:
                    try:
                        user = await user_repo.get_by_id(sid)
                        name = user.name if hasattr(user, "name") and user.name else sid
                        roster.append({"student_id": sid, "student_name": name})
                    except Exception:
                        roster.append({"student_id": sid, "student_name": sid})

        except Exception as e:
            logger.warning("BoardRuntime.hydrate_board failed for %s: %s", board_id, e)

        return HydrationData(
            board_id=board_id,
            session_id=session_id,
            roster=roster,
            timetable=timetable,
            geofence=geofence,
            expected_count=expected_count,
        )

    async def bind_board_to_session(self, board_id: str, session_id: str) -> None:
        """Write board:session:{board_id} → {session_id} in Redis."""
        from app.services.runtime_state_store import runtime_state_store

        await runtime_state_store.set_board_binding(board_id, session_id)

    async def unbind_board(self, board_id: str) -> None:
        """Remove board:session binding from Redis."""
        from app.services.runtime_state_store import runtime_state_store

        await runtime_state_store.remove_board_binding(board_id)

    async def sync_pending_marks(self, board_id: str, marks: list[AttendanceMark]) -> SyncResult:
        """Accept offline marks from board, write to PostgreSQL."""
        from app.repositories.attendance_repository import AttendanceRepository

        session_id = await self.get_board_session(board_id)
        if not session_id:
            return SyncResult(accepted=0, rejected=len(marks), session_id="")

        repo = AttendanceRepository()
        accepted = 0
        rejected = 0

        for mark in marks:
            try:
                await repo.create_attendance_record_pg(
                    session_id=session_id,
                    student_id=mark.student_id,
                    status=mark.status,
                    confidence_score=1.0,
                    device_id=f"SMARTBOARD_{board_id}",
                )
                accepted += 1
            except Exception as e:
                logger.warning(
                    "BoardRuntime.sync_pending_marks failed for %s: %s", mark.student_id, e
                )
                rejected += 1

        return SyncResult(accepted=accepted, rejected=rejected, session_id=session_id)


# Module-level singleton
board_runtime = BoardRuntime()
