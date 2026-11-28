"""
Regression test — session timestamp timezone handling.

History (this file has been rewritten twice; read before changing):

1. 2026-09-17 (c192c236): `transition()` wrote tz-aware values into columns the
   author believed were `TIMESTAMP WITHOUT TIME ZONE`, so every session close
   failed with `asyncpg.DataError: can't subtract offset-naive and
   offset-aware datetimes`. The fix at the time was to strip tzinfo.

2. 2026-09-18 (b98af0a3, newer and deployed): stripping tzinfo caused the
   *opposite* bug — naive UTC values were interpreted as IST by a
   `Asia/Kolkata` session, shifting every timestamp by +5:30. The engine was
   changed back to tz-aware `datetime.now(UTC)`.

3. Migrations 0040/0041 confirm the columns are genuinely `timestamptz`:
   they use `EXTRACT(timezone FROM started_at)`, which is only valid on
   `timestamptz`.

Current contract: `AttendanceSession.started_at` / `ended_at` are
`DateTime(timezone=True)` and MUST be written as tz-aware UTC. This test locks
that in so the 2026-09-17 regression cannot silently return.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import app.repositories.base_repository as _base_repo
from app.core.constants import SessionStatus
from app.core.timekernel import Clock
from app.models.attendance_session import AttendanceSession

# The sweeper used a fixed +05:30 offset, which made "is this session from
# today?" depend on the wall-clock hour at which the test ran. Freeze the
# tenant clock for this class and derive fixture timestamps from it.
FROZEN_NOW = "2026-11-25T06:00:00+00:00"  # 11:30 IST — comfortably mid-day

# session_engine.py instantiates a module-level singleton (SessionEngine())
# whose constructor builds a SessionRepository → creates an async DB engine.
# In the test environment DATABASE_URL is "sqlite://" (sync dialect), which
# create_async_engine rejects. Patch the factory so no engine is created.
with patch.object(_base_repo, "get_session_factory", return_value=AsyncMock()):
    from app.services.session_engine import SessionEngine  # noqa: E402


def _make_session(status: str = SessionStatus.ACTIVE) -> AttendanceSession:
    """Build a minimal AttendanceSession ORM instance."""
    session = AttendanceSession(
        id="test-session-123",
        course_code="CS101",
        section_id="SEC-A",
        faculty_id="faculty@example.com",
        status=status,
        version=3,
        created_at=datetime.now(UTC),
        started_at=datetime.now(UTC),
    )
    session.ended_at = None
    session.submitted_at = datetime.now(UTC)
    return session


def _make_engine(repo: AsyncMock) -> SessionEngine:
    # __new__ bypasses __init__ (which creates a real SessionRepository → DB engine)
    engine = SessionEngine.__new__(SessionEngine)
    engine._repo = repo  # noqa: SLF001 — test seam
    return engine


class TestTransitionWritesTimezoneAwareTimestamps:
    @pytest.mark.asyncio
    async def test_transition_to_closed_writes_naive_ended_at(self):
        """Closing a session must persist a tz-AWARE UTC ended_at."""
        model = _make_session(SessionStatus.ACTIVE)
        repo = AsyncMock()
        repo.get_by_id.return_value = model
        repo.update.side_effect = lambda s: s

        # runtime_state_store is a module-level singleton we don't want to touch
        with patch(
            "app.services.runtime_state_store.runtime_state_store",
            AsyncMock(),
        ):
            engine = _make_engine(repo)
            handle = await engine.transition("test-session-123", SessionStatus.CLOSED)

        assert handle.status == SessionStatus.CLOSED
        assert model.status == SessionStatus.CLOSED
        assert model.ended_at is not None
        assert model.ended_at.tzinfo is not None, (
            "ended_at must be tz-aware UTC — the column is timestamptz and "
            "naive values get misread as IST, shifting them by +5:30"
        )
        assert model.ended_at.utcoffset() == timedelta(0), (
            "ended_at must be stored as UTC"
        )

        # The repo.update must have received the ORM object with the aware value
        repo.update.assert_awaited_once()
        persisted = repo.update.await_args.args[0]
        assert persisted.ended_at.tzinfo is not None

    @pytest.mark.asyncio
    async def test_transition_to_active_writes_naive_started_at_when_unset(self):
        """Activating a session without started_at must write a tz-AWARE UTC value."""
        model = _make_session(SessionStatus.IGNITING)
        model.started_at = None
        repo = AsyncMock()
        repo.get_by_id.return_value = model
        repo.update.side_effect = lambda s: s

        with patch(
            "app.services.runtime_state_store.runtime_state_store",
            AsyncMock(),
        ):
            engine = _make_engine(repo)
            handle = await engine.transition("test-session-123", SessionStatus.ACTIVE)

        assert handle.status == SessionStatus.ACTIVE
        assert model.started_at is not None
        assert model.started_at.tzinfo is not None, (
            "started_at must be tz-aware UTC (column is timestamptz)"
        )
        assert model.started_at.utcoffset() == timedelta(0)

    @pytest.mark.asyncio
    async def test_transition_to_active_keeps_existing_started_at(self):
        """Re-activating a session must not overwrite an existing started_at."""
        model = _make_session(SessionStatus.PAUSED)
        repo = AsyncMock()
        repo.get_by_id.return_value = model
        repo.update.side_effect = lambda s: s

        with patch(
            "app.services.runtime_state_store.runtime_state_store",
            AsyncMock(),
        ):
            engine = _make_engine(repo)
            await engine.transition("test-session-123", SessionStatus.ACTIVE)

        assert model.started_at is not None
        assert model.started_at.tzinfo is not None, (
            "existing started_at must remain tz-aware UTC"
        )

    @pytest.mark.asyncio
    async def test_transition_rejects_illegal_transition(self):
        """IDLE → CLOSED is illegal; must raise, not corrupt state."""
        model = _make_session(SessionStatus.IDLE)
        repo = AsyncMock()
        repo.get_by_id.return_value = model
        repo.update.side_effect = lambda s: s

        engine = _make_engine(repo)
        with pytest.raises(ValueError):
            await engine.transition("test-session-123", SessionStatus.CLOSED)

        repo.update.assert_not_awaited()


class TestExpireStaleSessions:
    """Sweeper hardening: no limit truncation + absolute max-age fallback."""

    @pytest.fixture(autouse=True)
    def frozen_clock(self):
        clock = Clock(
            "Asia/Kolkata",
            _utc_now=lambda: datetime.fromisoformat(FROZEN_NOW),
        )
        with patch("app.core.timekernel.context_clock", return_value=clock):
            yield

    def _session_with(
        self,
        sid: str,
        status: str,
        slot_id: int | None,
        age_hours: float,
    ) -> AttendanceSession:
        started = datetime.fromisoformat(FROZEN_NOW) - timedelta(hours=age_hours)
        session = AttendanceSession(
            id=sid,
            course_code="CS101",
            section_id="SEC-A",
            faculty_id="faculty@example.com",
            status=status,
            version=1,
            slot_id=slot_id,
            created_at=started,
            started_at=started,
        )
        return session

    @pytest.mark.asyncio
    async def test_closes_old_null_slot_session_via_max_age(self):
        """Same-day ACTIVE session with slot_id=NULL and >max-age must close."""
        old = self._session_with("adhoc-old", SessionStatus.ACTIVE, None, age_hours=4)
        repo = AsyncMock()
        repo.find_many.side_effect = lambda filters=None, **kw: (
            [old] if filters.get("status") == SessionStatus.ACTIVE else []
        )

        engine = _make_engine(repo)
        with (
            patch(
                "app.services.runtime_state_store.runtime_state_store",
                AsyncMock(),
            ),
            patch.object(
                engine, "end_session", new=AsyncMock(return_value=MagicMock())
            ) as mock_end,
        ):
            closed = await engine.expire_stale_sessions()

        assert closed == 1
        mock_end.assert_awaited_once_with("adhoc-old", force=True)

    @pytest.mark.asyncio
    async def test_does_not_close_fresh_null_slot_session(self):
        """A recent same-day NULL-slot session must survive the sweep."""
        fresh = self._session_with("adhoc-new", SessionStatus.ACTIVE, None, age_hours=1)
        repo = AsyncMock()
        repo.find_many.side_effect = lambda filters=None, **kw: (
            [fresh] if filters.get("status") == SessionStatus.ACTIVE else []
        )

        engine = _make_engine(repo)
        with (
            patch(
                "app.services.runtime_state_store.runtime_state_store",
                AsyncMock(),
            ),
            patch.object(engine, "end_session", new=AsyncMock()) as mock_end,
        ):
            closed = await engine.expire_stale_sessions()

        assert closed == 0
        mock_end.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_scans_more_than_50_sessions(self):
        """Removed limit=50 must not truncate the ACTIVE sweep list."""
        sessions = [
            self._session_with(f"sess-{i}", SessionStatus.ACTIVE, None, age_hours=10)
            for i in range(60)
        ]
        repo = AsyncMock()
        repo.find_many.side_effect = lambda filters=None, **kw: (
            sessions if filters.get("status") == SessionStatus.ACTIVE else []
        )

        engine = _make_engine(repo)
        with (
            patch(
                "app.services.runtime_state_store.runtime_state_store",
                AsyncMock(),
            ),
            patch.object(
                engine, "end_session", new=AsyncMock(return_value=MagicMock())
            ) as mock_end,
        ):
            closed = await engine.expire_stale_sessions()

        assert closed == 60
        assert mock_end.await_count == 60
