"""
Regression test — session close timezone bug (production incident 2026-09-17).

Root cause: `transition()` wrote tz-aware `datetime.now(UTC)` into ORM columns
typed `TIMESTAMP WITHOUT TIME ZONE`. asyncpg rejects tz-aware values bound to
naive-typed columns:

    asyncpg.exceptions.DataError: invalid input for query argument $2: ...
    (can't subtract offset-naive and offset-aware datetimes)

Every session close (sweeper, board terminate, faculty end) failed with a 500,
leaving sessions ACTIVE in PostgreSQL for days. This test locks the fix: all
timestamps written to `AttendanceSession` must be tz-naive UTC.

See also: `session_repository.end_session`, `api/v1/faculty.py` batch marking.
"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest

import app.repositories.base_repository as _base_repo
from app.core.constants import SessionStatus
from app.models.attendance_session import AttendanceSession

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
        created_at=datetime.now(UTC).replace(tzinfo=None),
        started_at=datetime.now(UTC).replace(tzinfo=None),
    )
    session.ended_at = None
    session.submitted_at = datetime.now(UTC).replace(tzinfo=None)
    return session


def _make_engine(repo: AsyncMock) -> SessionEngine:
    # __new__ bypasses __init__ (which creates a real SessionRepository → DB engine)
    engine = SessionEngine.__new__(SessionEngine)
    engine._repo = repo  # noqa: SLF001 — test seam
    return engine


class TestTransitionWritesNaiveTimestamps:
    @pytest.mark.asyncio
    async def test_transition_to_closed_writes_naive_ended_at(self):
        """end_session must persist a tz-NAIVE ended_at (asyncpg requirement)."""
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
        assert model.ended_at.tzinfo is None, (
            "ended_at must be tz-naive — tz-aware values raise asyncpg DataError "
            "when bound to a TIMESTAMP WITHOUT TIME ZONE column"
        )

        # The repo.update must have received the ORM object with the naive value
        repo.update.assert_awaited_once()
        persisted = repo.update.await_args.args[0]
        assert persisted.ended_at.tzinfo is None

    @pytest.mark.asyncio
    async def test_transition_to_active_writes_naive_started_at_when_unset(self):
        """Activating a session without started_at must write a tz-NAIVE value."""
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
        assert model.started_at.tzinfo is None, "started_at must be tz-naive"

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
        assert model.started_at.tzinfo is None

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
