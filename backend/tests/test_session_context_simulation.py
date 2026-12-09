"""
Session Context Awareness — Real-World Simulation Tests

Simulates the exact scenarios described in the bug report:
- Faculty opens app during P3 but server returns stale P1 session
- WebSocket auto-joins stale sessions
- Sessions from previous days are recovered
- Auto-expiration of stale sessions

These tests mock external dependencies (DB, Redis, Firebase) and focus
on validating the business logic of time-window validation.
"""

import asyncio
import os
import sys
from datetime import UTC, date, datetime, timedelta
from datetime import time as dt_time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# Ensure backend is importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# Set env before any app imports
os.environ.setdefault("JWT_SECRET", "test_secret")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("FIREBASE_PROJECT_ID", "test-project")


# ─── Helper: create a mock session object ──────────────────────────

def make_mock_session(
    session_id="session_p1",
    faculty_id="fac_001",
    status="ACTIVE",
    slot_id=101,
    created_at=None,
    ended_at=None,
    version=1,
):
    """Create a mock AttendanceSession ORM object."""
    session = MagicMock()
    session.id = session_id
    session.faculty_id = faculty_id
    session.status = status
    session.slot_id = slot_id
    session.version = version
    session.created_at = created_at or datetime.now(UTC)
    session.ended_at = ended_at
    return session


# ═══════════════════════════════════════════════════════════════════
# 1. TIME HELPER TESTS
# ═══════════════════════════════════════════════════════════════════

class TestTimeHelpers:
    """Validate time parsing and IST conversion logic."""

    def test_parse_time_hhmm_string(self):
        from app.api.v1.session import _parse_time_to_minutes
        assert _parse_time_to_minutes("09:30") == 9 * 60 + 30
        assert _parse_time_to_minutes("14:00") == 14 * 60
        assert _parse_time_to_minutes("00:00") == 0
        assert _parse_time_to_minutes("23:59") == 23 * 60 + 59

    def test_parse_time_with_meridian(self):
        from app.api.v1.session import _parse_time_to_minutes
        assert _parse_time_to_minutes("09:30 AM") == 9 * 60 + 30
        assert _parse_time_to_minutes("02:00 PM") == 14 * 60
        assert _parse_time_to_minutes("12:00 AM") == 0
        assert _parse_time_to_minutes("12:00 PM") == 12 * 60

    def test_parse_time_object(self):
        from app.api.v1.session import _parse_time_to_minutes
        assert _parse_time_to_minutes(dt_time(9, 30)) == 9 * 60 + 30
        assert _parse_time_to_minutes(dt_time(14, 0)) == 14 * 60

    def test_parse_time_invalid(self):
        from app.api.v1.session import _parse_time_to_minutes
        assert _parse_time_to_minutes("invalid") == 0
        assert _parse_time_to_minutes(None) == 0
        assert _parse_time_to_minutes(123) == 0


# ═══════════════════════════════════════════════════════════════════
# 2. SLOT CURRENT VALIDATION TESTS
# ═══════════════════════════════════════════════════════════════════

def _patch_slot_lookup(row):
    """Patch the canonical resolver boundary backing `_is_slot_current`.

    `_is_slot_current` no longer runs a parallel raw-SQL window check: it
    delegates to `SessionWindowResolver.resolve_slot`, which is fail-closed
    on term/calendar/timing. These legacy simulation tests patch the resolver
    at that boundary; the real resolver is exercised by the TimeKernel tests
    and by `tests/architecture/test_timekernel_invariants.py`.

    `row` is `(day_of_week:int, start_time, end_time)` or None for a missing
    slot. The patched resolve keeps the same wall-clock/weekday semantics so
    the scenario assertions stay meaningful.
    """
    from contextlib import ExitStack

    from app.api.v1.session import _now_day_of_week, _now_minutes, _parse_time_to_minutes
    from app.core.tenancy.context import TenantContext
    from app.core.timekernel.sessions import SessionWindowResolver, WindowDecision

    fake_session = MagicMock()
    fake_cm = MagicMock()
    fake_cm.__aenter__ = AsyncMock(return_value=fake_session)
    fake_cm.__aexit__ = AsyncMock(return_value=False)
    fake_factory = MagicMock(return_value=fake_cm)

    async def fake_resolve_slot(self, tenant_id, slot_id, at_utc=None, scopes=()):
        minutes = _now_minutes()
        weekday = _now_day_of_week()
        day = date(2026, 11, 25)  # a Wednesday inside the active term
        if row is None:
            return WindowDecision(False, "no_slot", day, weekday, minutes)
        slot_day, start_raw, end_raw = row
        if slot_day is not None and int(slot_day) != weekday:
            return WindowDecision(False, "wrong_day", day, weekday, minutes)
        start = _parse_time_to_minutes(start_raw)
        end = _parse_time_to_minutes(end_raw)
        window_start = start - self.policy.start_grace_minutes
        window_end = end + self.policy.end_grace_minutes
        if not (window_start <= minutes < window_end):
            return WindowDecision(False, "outside_window", day, weekday, minutes)
        return WindowDecision(True, "ok", day, weekday, minutes)

    stack = ExitStack()
    stack.enter_context(
        patch.object(SessionWindowResolver, "resolve_slot", new=fake_resolve_slot)
    )
    stack.enter_context(
        patch("app.api.v1.session.get_session_factory", return_value=fake_factory)
    )
    stack.enter_context(
        patch(
            "app.api.v1.session.get_tenant_context",
            return_value=TenantContext(tenant_id="mrcet"),
        )
    )
    return stack


class TestIsSlotCurrent:
    """Simulate real-world slot validation scenarios."""

    @pytest.mark.asyncio
    async def test_slot_matches_current_time(self):
        """P3 slot (14:00-15:00) — current time is 14:30 → valid."""
        # Row shape: (day_of_week int, start_time, end_time); 3 = Wednesday
        slot_row = (3, "14:00", "15:00")

        with patch(
            "app.api.v1.session._now_minutes",
            return_value=14 * 60 + 30,  # 14:30
        ), patch(
            "app.api.v1.session._now_day_of_week",
            return_value=3,  # Wednesday
        ), _patch_slot_lookup(slot_row):
            from app.api.v1.session import _is_slot_current
            assert await _is_slot_current(101) is True

    @pytest.mark.asyncio
    async def test_slot_expired(self):
        """P1 slot (09:00-10:00) — current time is 14:30 → stale."""
        # Row shape: (day_of_week int, start_time, end_time)
        slot_row = (3, "09:00", "10:00")

        with patch(
            "app.api.v1.session._now_minutes",
            return_value=14 * 60 + 30,  # 14:30
        ), patch(
            "app.api.v1.session._now_day_of_week",
            return_value=3,
        ), _patch_slot_lookup(slot_row):
            from app.api.v1.session import _is_slot_current
            assert await _is_slot_current(101) is False

    @pytest.mark.asyncio
    async def test_slot_within_grace_period_before_start(self):
        """Current time is 08:35, slot starts at 09:00 (within 30-min grace) → valid."""
        # Row shape: (day_of_week int, start_time, end_time)
        slot_row = (3, "09:00", "10:00")

        with patch(
            "app.api.v1.session._now_minutes",
            return_value=8 * 60 + 35,  # 08:35
        ), patch(
            "app.api.v1.session._now_day_of_week",
            return_value=3,
        ), _patch_slot_lookup(slot_row):
            from app.api.v1.session import _is_slot_current
            assert await _is_slot_current(101) is True

    @pytest.mark.asyncio
    async def test_slot_outside_grace_period_before_start(self):
        """Current time is 08:29, slot starts at 09:00 (outside 30-min grace) → stale."""
        # Row shape: (day_of_week int, start_time, end_time)
        slot_row = (3, "09:00", "10:00")

        with patch(
            "app.api.v1.session._now_minutes",
            return_value=8 * 60 + 29,  # 08:29
        ), patch(
            "app.api.v1.session._now_day_of_week",
            return_value=3,
        ), _patch_slot_lookup(slot_row):
            from app.api.v1.session import _is_slot_current
            assert await _is_slot_current(101) is False

    @pytest.mark.asyncio
    async def test_slot_within_grace_period_after_end(self):
        """Current time is 10:25, slot ended at 10:00 (within 30-min grace) → valid."""
        # Row shape: (day_of_week int, start_time, end_time)
        slot_row = (3, "09:00", "10:00")

        with patch(
            "app.api.v1.session._now_minutes",
            return_value=10 * 60 + 25,  # 10:25
        ), patch(
            "app.api.v1.session._now_day_of_week",
            return_value=3,
        ), _patch_slot_lookup(slot_row):
            from app.api.v1.session import _is_slot_current
            assert await _is_slot_current(101) is True

    @pytest.mark.asyncio
    async def test_slot_outside_grace_period_after_end(self):
        """Current time is 10:31, slot ended at 10:00 (outside 30-min grace) → stale."""
        # Row shape: (day_of_week int, start_time, end_time)
        slot_row = (3, "09:00", "10:00")

        with patch(
            "app.api.v1.session._now_minutes",
            return_value=10 * 60 + 31,  # 10:31
        ), patch(
            "app.api.v1.session._now_day_of_week",
            return_value=3,
        ), _patch_slot_lookup(slot_row):
            from app.api.v1.session import _is_slot_current
            assert await _is_slot_current(101) is False

    @pytest.mark.asyncio
    async def test_wrong_day_of_week(self):
        """Slot is for Monday, but today is Wednesday → stale."""
        # Row shape: (day_of_week int, start_time, end_time); 1 = Monday
        slot_row = (1, "14:00", "15:00")

        with patch(
            "app.api.v1.session._now_minutes",
            return_value=14 * 60 + 30,
        ), patch(
            "app.api.v1.session._now_day_of_week",
            return_value=3,  # Wednesday
        ), _patch_slot_lookup(slot_row):
            from app.api.v1.session import _is_slot_current
            assert await _is_slot_current(101) is False

    @pytest.mark.asyncio
    async def test_slot_not_found(self):
        """Slot doesn't exist in DB → treat as stale."""
        with _patch_slot_lookup(None):
            from app.api.v1.session import _is_slot_current
            assert await _is_slot_current(999) is False

    @pytest.mark.asyncio
    async def test_slot_validation_error_fails_closed(self):
        """Exception during validation → fail closed (deny session).

        The old fail-open path allowed a stale session on any DB hiccup;
        time correctness requires proof that the class is live.
        """
        with patch(
            "app.api.v1.session.get_session_factory",
            side_effect=Exception("DB connection lost"),
        ):
            from app.api.v1.session import _is_slot_current
            assert await _is_slot_current(101) is False


# ═══════════════════════════════════════════════════════════════════
# 3. SESSION FRESHNESS VALIDATION TESTS
# ═══════════════════════════════════════════════════════════════════

class TestSessionFreshness:
    """Simulate the exact bug scenario: stale session recovery."""

    @pytest.mark.asyncio
    async def test_session_from_yesterday_rejected(self):
        """Session created yesterday → should be rejected."""
        yesterday = datetime.now(UTC) - timedelta(days=1)
        session = make_mock_session(created_at=yesterday.replace(tzinfo=None))

        repo = AsyncMock()

        from app.api.v1.session import _validate_session_freshness
        result = await _validate_session_freshness(session, repo)
        assert result is None

    @pytest.mark.asyncio
    async def test_closed_session_stale_rejected(self):
        """CLOSED session ended 45 min ago → should be rejected."""
        session = make_mock_session(
            status="CLOSED",
            ended_at=(datetime.now(UTC) - timedelta(minutes=45)).replace(tzinfo=None),
        )

        repo = AsyncMock()

        from app.api.v1.session import _validate_session_freshness
        result = await _validate_session_freshness(session, repo)
        assert result is None

    @pytest.mark.asyncio
    async def test_closed_session_recent_allowed(self):
        """CLOSED session ended 10 min ago → should be allowed."""
        session = make_mock_session(
            status="CLOSED",
            ended_at=(datetime.now(UTC) - timedelta(minutes=10)).replace(tzinfo=None),
        )

        repo = AsyncMock()

        from app.api.v1.session import _validate_session_freshness
        result = await _validate_session_freshness(session, repo)
        assert result is session

    @pytest.mark.asyncio
    async def test_active_session_with_expired_slot_auto_closed(self):
        """ACTIVE session with expired slot → auto-close and return None."""
        session = make_mock_session(status="ACTIVE", slot_id=101)

        with patch(
            "app.api.v1.session._is_slot_current",
            new_callable=AsyncMock,
            return_value=False,
        ), patch(
            "app.services.session_service.SessionService.end_session",
            new_callable=AsyncMock,
        ):
            repo = AsyncMock()
            from app.api.v1.session import _validate_session_freshness
            result = await _validate_session_freshness(session, repo)
            assert result is None

    @pytest.mark.asyncio
    async def test_active_session_with_valid_slot_allowed(self):
        """ACTIVE session with valid slot → should be allowed."""
        session = make_mock_session(status="ACTIVE", slot_id=101)

        with patch(
            "app.api.v1.session._is_slot_current",
            new_callable=AsyncMock,
            return_value=True,
        ):
            repo = AsyncMock()
            from app.api.v1.session import _validate_session_freshness
            result = await _validate_session_freshness(session, repo)
            assert result is session

    @pytest.mark.asyncio
    async def test_igniting_session_with_expired_slot_auto_closed(self):
        """IGNITING session with expired slot → auto-close and return None."""
        session = make_mock_session(status="IGNITING", slot_id=101)

        with patch(
            "app.api.v1.session._is_slot_current",
            new_callable=AsyncMock,
            return_value=False,
        ), patch(
            "app.services.session_service.SessionService.end_session",
            new_callable=AsyncMock,
        ):
            repo = AsyncMock()
            from app.api.v1.session import _validate_session_freshness
            result = await _validate_session_freshness(session, repo)
            assert result is None


# ═══════════════════════════════════════════════════════════════════
# 4. AUTO-EXPIRATION TESTS
# ═══════════════════════════════════════════════════════════════════

class TestAutoExpiration:
    """Simulate the periodic session expiry sweep."""

    @pytest.mark.asyncio
    async def test_expire_stale_active_sessions(self):
        """Active sessions with expired slots should be auto-closed.

        NOTE: This test validates the logic by calling _validate_session_freshness
        directly (same code path as expire_stale_sessions). The full integration
        test requires a PostgreSQL database.
        """
        stale_session = make_mock_session(status="ACTIVE", slot_id=101)
        current_session = make_mock_session(
            session_id="session_p3", status="ACTIVE", slot_id=102
        )

        repo = AsyncMock()

        # Validate stale session is rejected
        from app.api.v1.session import _validate_session_freshness

        with patch(
            "app.api.v1.session._is_slot_current",
            new_callable=AsyncMock,
            return_value=False,
        ), patch(
            "app.services.session_service.SessionService.end_session",
            new_callable=AsyncMock,
        ):
            result_stale = await _validate_session_freshness(stale_session, repo)
            assert result_stale is None

        # Validate current session is allowed
        with patch(
            "app.api.v1.session._is_slot_current",
            new_callable=AsyncMock,
            return_value=True,
        ):
            result_current = await _validate_session_freshness(current_session, repo)
            assert result_current is current_session

    @pytest.mark.asyncio
    async def test_no_stale_sessions(self):
        """All sessions are current → nothing should be closed."""
        from app.services.session_service import SessionService

        current_session = make_mock_session(status="ACTIVE", slot_id=102)

        mock_repo = AsyncMock()
        mock_repo.find_many = AsyncMock(
            side_effect=lambda filters, **kwargs: {
                "ACTIVE": [current_session],
                "IGNITING": [],
            }.get(filters.get("status"), [])
        )

        with patch(
            "app.api.v1.session._is_slot_current",
            new_callable=AsyncMock,
            return_value=True,
        ), patch(
            "app.services.session_service.SessionRepository",
            return_value=mock_repo,
        ):
            closed = await SessionService.expire_stale_sessions()
            assert closed == 0


# ═══════════════════════════════════════════════════════════════════
# 5. REAL-WORLD SCENARIO SIMULATION
# ═══════════════════════════════════════════════════════════════════

class TestRealWorldScenarios:
    """End-to-end simulation of the exact bug scenarios."""

    @pytest.mark.asyncio
    async def test_scenario_p3_faculty_opens_app_with_stale_p1_session(self):
        """
        SCENARIO: It's P3 (14:00-15:00). Faculty started P1 at 09:00.
        P1 session is CLOSED (ended at 10:00). Faculty opens app now.

        EXPECTED: Server returns IDLE (not the stale P1 session).
        """
        p1_session = make_mock_session(
            session_id="session_p1",
            status="CLOSED",
            slot_id=101,
            ended_at=(datetime.now(UTC) - timedelta(hours=4)).replace(tzinfo=None),
        )

        with patch(
            "app.repositories.session_repository.SessionRepository.get_active_session_by_faculty",
            new_callable=AsyncMock,
            return_value=None,
        ), patch(
            "app.repositories.session_repository.SessionRepository.find_one",
            new_callable=AsyncMock,
            side_effect=[
                None,  # IGNITING lookup
                p1_session,  # CLOSED lookup returns stale P1
            ],
        ):
            from app.api.v1.session import _validate_session_freshness
            repo = AsyncMock()
            result = await _validate_session_freshness(p1_session, repo)
            # P1 session is stale (closed > 30 min ago) → should be rejected
            assert result is None

    @pytest.mark.asyncio
    async def test_scenario_back_to_back_classes(self):
        """
        SCENARIO: P2 ends at 12:20, P3 starts at 14:00. Current time 14:05.
        P2 session is CLOSED. Faculty starts P3 session.

        EXPECTED: P2 session is stale, P3 session is current.
        """
        p2_session = make_mock_session(
            session_id="session_p2",
            status="CLOSED",
            slot_id=102,
            ended_at=(datetime.now(UTC) - timedelta(hours=1, minutes=45)).replace(
                tzinfo=None
            ),
        )
        p3_session = make_mock_session(
            session_id="session_p3",
            status="ACTIVE",
            slot_id=103,
        )

        repo = AsyncMock()

        # P2 should be rejected (closed too long ago)
        from app.api.v1.session import _validate_session_freshness
        result_p2 = await _validate_session_freshness(p2_session, repo)
        assert result_p2 is None

        # P3 should be allowed (active with valid slot)
        with patch(
            "app.api.v1.session._is_slot_current",
            new_callable=AsyncMock,
            return_value=True,
        ):
            result_p3 = await _validate_session_freshness(p3_session, repo)
            assert result_p3 is p3_session

    @pytest.mark.asyncio
    async def test_scenario_faculty_never_closed_p1_session(self):
        """
        SCENARIO: Faculty started P1 at 09:00 but NEVER closed it.
        It's now 14:00 (P3). P1 session is still ACTIVE in DB.

        EXPECTED: Auto-expiration should close P1, return IDLE.
        """
        p1_session = make_mock_session(
            session_id="session_p1",
            status="ACTIVE",
            slot_id=101,  # P1 slot: 09:00-10:00
        )

        with patch(
            "app.api.v1.session._is_slot_current",
            new_callable=AsyncMock,
            return_value=False,  # P1 slot is expired
        ), patch(
            "app.services.session_service.SessionService.end_session",
            new_callable=AsyncMock,
        ):
            repo = AsyncMock()
            from app.api.v1.session import _validate_session_freshness
            result = await _validate_session_freshness(p1_session, repo)
            assert result is None

    @pytest.mark.asyncio
    async def test_scenario_student_section_based_lookup(self):
        """
        SCENARIO: Student opens app, section-based lookup returns a session.

        EXPECTED: Same time validation applies.
        """
        section_session = make_mock_session(
            session_id="session_section",
            status="ACTIVE",
            slot_id=201,
        )

        with patch(
            "app.api.v1.session._is_slot_current",
            new_callable=AsyncMock,
            return_value=True,
        ):
            repo = AsyncMock()
            from app.api.v1.session import _validate_session_freshness
            result = await _validate_session_freshness(section_session, repo)
            assert result is section_session

    @pytest.mark.asyncio
    async def test_scenario_multiple_faculty_same_room(self):
        """
        SCENARIO: Two faculty members share a room. Each has independent sessions.

        EXPECTED: Each faculty's session is validated independently.
        """
        fac1_session = make_mock_session(
            session_id="session_fac1",
            faculty_id="fac_001",
            status="ACTIVE",
            slot_id=301,
        )
        fac2_session = make_mock_session(
            session_id="session_fac2",
            faculty_id="fac_002",
            status="ACTIVE",
            slot_id=302,
        )

        # Fac1's slot is current, Fac2's slot is expired
        with patch(
            "app.api.v1.session._is_slot_current",
            new_callable=AsyncMock,
            side_effect=lambda slot_id: slot_id == 301,
        ), patch(
            "app.services.session_service.SessionService.end_session",
            new_callable=AsyncMock,
        ):
            repo = AsyncMock()
            from app.api.v1.session import _validate_session_freshness

            result_fac1 = await _validate_session_freshness(fac1_session, repo)
            assert result_fac1 is fac1_session

            result_fac2 = await _validate_session_freshness(fac2_session, repo)
            assert result_fac2 is None


# ═══════════════════════════════════════════════════════════════════
# 6. EDGE CASE TESTS
# ═══════════════════════════════════════════════════════════════════

class TestEdgeCases:
    """Boundary conditions and error handling."""

    @pytest.mark.asyncio
    async def test_session_with_no_slot_id(self):
        """Session without slot_id → should be allowed (can't validate)."""
        session = make_mock_session(status="ACTIVE", slot_id=None)

        repo = AsyncMock()
        from app.api.v1.session import _validate_session_freshness
        result = await _validate_session_freshness(session, repo)
        assert result is session

    @pytest.mark.asyncio
    async def test_session_with_zero_version(self):
        """Session with version=0 → should be allowed if fresh."""
        session = make_mock_session(status="ACTIVE", slot_id=101, version=0)

        with patch(
            "app.api.v1.session._is_slot_current",
            new_callable=AsyncMock,
            return_value=True,
        ):
            repo = AsyncMock()
            from app.api.v1.session import _validate_session_freshness
            result = await _validate_session_freshness(session, repo)
            assert result is session

    @pytest.mark.asyncio
    async def test_created_at_is_naive(self):
        """Session with naive created_at (no timezone) → should handle gracefully."""
        session = make_mock_session(
            status="ACTIVE",
            slot_id=101,
            created_at=datetime.now(UTC),  # Naive datetime based on today
        )

        with patch(
            "app.api.v1.session._is_slot_current",
            new_callable=AsyncMock,
            return_value=True,
        ):
            repo = AsyncMock()
            from app.api.v1.session import _validate_session_freshness
            result = await _validate_session_freshness(session, repo)
            assert result is session

    @pytest.mark.asyncio
    async def test_end_session_failure_during_expiry(self):
        """If end_session fails during auto-close, don't crash."""
        session = make_mock_session(status="ACTIVE", slot_id=101)

        with patch(
            "app.api.v1.session._is_slot_current",
            new_callable=AsyncMock,
            return_value=False,
        ), patch(
            "app.services.session_service.SessionService.end_session",
            new_callable=AsyncMock,
            side_effect=Exception("DB locked"),
        ):
            repo = AsyncMock()
            from app.api.v1.session import _validate_session_freshness
            # Should not raise — error is caught internally
            result = await _validate_session_freshness(session, repo)
            assert result is None

    @pytest.mark.asyncio
    async def test_boundary_time_exactly_at_slot_end(self):
        """Current time is exactly at slot end → should be within grace period."""
        # Row shape: (day_of_week int, start_time, end_time)
        slot_row = (3, "09:00", "10:00")

        with patch(
            "app.api.v1.session._now_minutes",
            return_value=10 * 60,  # Exactly 10:00
        ), patch(
            "app.api.v1.session._now_day_of_week",
            return_value=3,
        ), _patch_slot_lookup(slot_row):
            from app.api.v1.session import _is_slot_current
            # At exactly end time, within grace (end + 30 = 10:30)
            assert await _is_slot_current(101) is True

    @pytest.mark.asyncio
    async def test_boundary_time_exactly_at_grace_limit(self):
        """The submission window is half-open: end + grace is excluded."""
        # Row shape: (day_of_week int, start_time, end_time)
        slot_row = (3, "09:00", "10:00")

        with patch(
            "app.api.v1.session._now_minutes",
            return_value=10 * 60 + 30,  # 10:30 = end + 30min grace
        ), patch(
            "app.api.v1.session._now_day_of_week",
            return_value=3,
        ), _patch_slot_lookup(slot_row):
            from app.api.v1.session import _is_slot_current
            assert await _is_slot_current(101) is False

    @pytest.mark.asyncio
    async def test_boundary_time_one_minute_past_grace(self):
        """Current time is 1 min past grace limit → should be stale."""
        # Row shape: (day_of_week int, start_time, end_time)
        slot_row = (3, "09:00", "10:00")

        with patch(
            "app.api.v1.session._now_minutes",
            return_value=10 * 60 + 31,  # 10:31 = 1 min past grace
        ), patch(
            "app.api.v1.session._now_day_of_week",
            return_value=3,
        ), _patch_slot_lookup(slot_row):
            from app.api.v1.session import _is_slot_current
            assert await _is_slot_current(101) is False
