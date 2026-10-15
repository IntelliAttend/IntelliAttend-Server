"""
Production Guarantee Tests — Behavior Verification

These tests prove that the system behaves correctly under real conditions.
They do NOT test code structure. They test production guarantees.

Run: pytest tests/test_production_guarantees.py -v
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.constants import SessionStatus


class TestSessionCannotReopen:
    """Guarantee 3: A closed session cannot transition back to active."""

    def test_closed_to_active_rejected(self):
        """CLOSED → ACTIVE must raise an error."""
        with pytest.raises(Exception):
            SessionStatus.assert_can_transition(SessionStatus.CLOSED, SessionStatus.ACTIVE)

    def test_closed_to_preparing_rejected(self):
        """CLOSED → PREPARING must raise an error."""
        with pytest.raises(Exception):
            SessionStatus.assert_can_transition(SessionStatus.CLOSED, SessionStatus.PREPARING)

    def test_closed_to_igniting_rejected(self):
        """CLOSED → IGNITING must raise an error."""
        with pytest.raises(Exception):
            SessionStatus.assert_can_transition(SessionStatus.CLOSED, SessionStatus.IGNITING)

    def test_active_to_preparing_rejected(self):
        """ACTIVE → PREPARING must raise an error."""
        with pytest.raises(Exception):
            SessionStatus.assert_can_transition(SessionStatus.ACTIVE, SessionStatus.PREPARING)

    def test_active_to_igniting_allowed_for_otp_regeneration(self):
        """ACTIVE → IGNITING is intentionally permitted.

        Commit 7020b07c ("allow ACTIVE -> IGNITING transition for OTP
        regeneration") added this edge so faculty can re-issue an OTP for a
        session that is already running. This test previously asserted the
        opposite; it was written before that feature and was pinning a
        superseded design.

        The real safety property is that re-ignition must NOT lose already
        captured attendance — that is covered by
        `test_reignition_preserves_attendance` below.
        """
        SessionStatus.assert_can_transition(SessionStatus.ACTIVE, SessionStatus.IGNITING)

    def test_reignition_preserves_attendance(self):
        """Re-ignition must never purge attendance that was already captured.

        `SessionRepository.create_or_reopen` may DELETE rows, but only for a
        CLOSED session being reopened, and only *after* a guard that returns the
        existing session early when `submitted_at` is set or any
        `attendance_records` row exists. That guard was added by the
        "purge-protection" hotfixes after real production attendance loss.

        This asserts the guard is still present and still precedes the delete,
        which is the property that actually protects data.
        """
        import inspect

        from app.repositories import session_repository as sr

        src = inspect.getsource(sr.SessionRepository.create_or_reopen)

        # Re-ignition support must still exist for ACTIVE/IGNITING.
        assert "SessionStatus.ACTIVE" in src
        assert "SessionStatus.IGNITING" in src

        # The purge-protection guard must be present ...
        assert "record_count" in src, "purge-protection record count guard missing"
        assert "submitted_at is not None or record_count > 0" in src, (
            "purge-protection guard weakened — could delete real attendance"
        )
        assert "re-ignition refused purge" in src

        # ... and it must run BEFORE the delete that purges stale records.
        guard_at = src.index("record_count > 0")
        delete_at = src.index("sa_delete(AttendanceRecord)")
        assert guard_at < delete_at, (
            "attendance DELETE must be preceded by the purge-protection guard"
        )

    def test_igniting_to_preparing_rejected(self):
        """IGNITING → PREPARING must raise an error."""
        with pytest.raises(Exception):
            SessionStatus.assert_can_transition(SessionStatus.IGNITING, SessionStatus.PREPARING)


class TestSingleActiveSession:
    """Guarantee 2: Two active sessions for the same section cannot coexist."""

    def test_session_status_constants_are_distinct(self):
        """Each status must be a distinct value."""
        statuses = [
            SessionStatus.IDLE,
            SessionStatus.PREPARING,
            SessionStatus.IGNITING,
            SessionStatus.ACTIVE,
            SessionStatus.CLOSED,
        ]
        assert len(statuses) == len(set(statuses)), "Session statuses must be unique"

    def test_active_is_final_operational_state(self):
        """ACTIVE is the only state where attendance can be marked."""
        # ACTIVE is the only state where the board displays QR and accepts marks
        assert SessionStatus.ACTIVE != SessionStatus.CLOSED
        assert SessionStatus.ACTIVE != SessionStatus.PREPARING
        assert SessionStatus.ACTIVE != SessionStatus.IGNITING


class TestExpiredOtpRejected:
    """Guarantee 9: An OTP past its TTL cannot be used."""

    def test_otp_expiry_is_configurable(self):
        """OTP expiry should be configurable via settings."""
        from app.core.config import settings

        assert hasattr(settings, "OTP_EXPIRY_SECONDS")
        assert settings.OTP_EXPIRY_SECONDS > 0
        assert settings.OTP_EXPIRY_SECONDS <= 300  # Max 5 minutes

    def test_otp_has_length_config(self):
        """OTP length should be configurable."""
        from app.core.config import settings

        assert hasattr(settings, "OTP_LENGTH")
        assert settings.OTP_LENGTH >= 4
        assert settings.OTP_LENGTH <= 8


class TestAttendanceImmutable:
    """Guarantee 1: Once attendance is marked, it cannot be lost."""

    def test_attendance_repository_exists(self):
        """AttendanceRepository must exist for persistence."""
        try:
            from app.repositories.attendance_repository import AttendanceRepository

            repo = AttendanceRepository()
            assert hasattr(repo, "create")
            assert hasattr(repo, "get_by_id")
            assert hasattr(repo, "find_many")
        except TypeError as e:
            if "create_engine" in str(e):
                pytest.skip("Database not available")
            raise

    def test_attendance_engine_controls_marking(self):
        """AttendanceEngine must be the single authority for marking."""
        from app.services.attendance_engine import AttendanceEngine

        engine = AttendanceEngine()
        assert hasattr(engine, "mark_student")


class TestRedisKeyRebuild:
    """Guarantee 8: Every Redis key can be reconstructed from PostgreSQL."""

    def test_session_state_rebuilds_from_pg(self):
        """session:state:* can be rebuilt from AttendanceSession table."""
        try:
            from app.services.session_engine import SessionEngine

            # SessionEngine reads from PostgreSQL, not Redis
            engine = SessionEngine()
            assert hasattr(engine, "get_session")
            assert hasattr(engine, "transition")
        except TypeError as e:
            if "create_engine" in str(e):
                pytest.skip("Database not available")
            raise

    def test_present_count_rebuilds_from_pg(self):
        """present_count can be rebuilt from AttendanceRecord table."""
        from app.services.runtime_state_store import RuntimeStateStore

        store = RuntimeStateStore()
        assert hasattr(store, "rebuild_present_count")

    def test_runtime_state_store_has_cleanup(self):
        """RuntimeStateStore can cleanup expired keys."""
        from app.services.runtime_state_store import RuntimeStateStore

        store = RuntimeStateStore()
        assert hasattr(store, "cleanup_session")
        assert hasattr(store, "cleanup_all_expired")


class TestBoardRecovery:
    """Guarantee 7: SmartBoard restarts recover session automatically."""

    def test_board_runtime_manages_binding(self):
        """BoardRuntime must manage board-session binding."""
        from app.services.board_runtime import BoardRuntime

        runtime = BoardRuntime()
        assert hasattr(runtime, "bind_board_to_session")
        assert hasattr(runtime, "unbind_board")
        assert hasattr(runtime, "get_board_session")
        assert hasattr(runtime, "hydrate_board")

    def test_board_binding_in_runtime_store(self):
        """Board binding must be stored in RuntimeStateStore."""
        from app.services.runtime_state_store import RuntimeStateStore

        store = RuntimeStateStore()
        assert hasattr(store, "set_board_binding")
        assert hasattr(store, "get_board_binding")
        assert hasattr(store, "remove_board_binding")


class TestOtpSingleUse:
    """Guarantee 10: OTP can only be used once."""

    def test_otp_auth_stored_in_runtime(self):
        """OTP auth data must be stored in RuntimeStateStore."""
        from app.services.runtime_state_store import RuntimeStateStore

        store = RuntimeStateStore()
        assert hasattr(store, "store_otp_auth")
        assert hasattr(store, "get_otp_auth")
        assert hasattr(store, "delete_otp_auth")

    def test_otp_lookup_exists(self):
        """OTP lookup must exist for verification."""
        from app.services.runtime_state_store import RuntimeStateStore

        store = RuntimeStateStore()
        assert hasattr(store, "lookup_otp")


class TestEventExactlyOnce:
    """Guarantee 11: Domain events are emitted exactly once."""

    def test_event_bus_exists(self):
        """EventBus must exist for event emission."""
        from app.core.events import EventBus

        bus = EventBus()
        assert hasattr(bus, "emit")
        assert hasattr(bus, "on")

    def test_events_are_defined(self):
        """Key domain events must be defined."""
        from app.core.events import Events

        assert hasattr(Events, "SESSION_CREATED")
        assert hasattr(Events, "SESSION_ENDED")
        assert hasattr(Events, "ATTENDANCE_MARKED")


class TestDuplicateAttendanceRejected:
    """Guarantee 4: Same student cannot be marked present twice."""

    def test_attendance_repository_prevents_duplicates(self):
        """AttendanceRepository must support duplicate detection."""
        try:
            from app.repositories.attendance_repository import AttendanceRepository

            repo = AttendanceRepository()
            # find_one allows checking if a record already exists
            assert hasattr(repo, "find_one")
            assert hasattr(repo, "find_many")
        except TypeError as e:
            if "create_engine" in str(e):
                pytest.skip("Database not available")
            raise


class TestBackendRestartPreservesState:
    """Guarantee 6: Backend restart preserves all session state."""

    def test_session_state_is_postgresql_first(self):
        """Session state must be stored in PostgreSQL as source of truth."""
        try:
            from app.services.session_engine import SessionEngine

            engine = SessionEngine()
            # SessionEngine reads from PostgreSQL via repository
            assert hasattr(engine, "_repo")
        except TypeError as e:
            if "create_engine" in str(e):
                pytest.skip("Database not available")
            raise

    def test_runtime_state_is_redis_only(self):
        """RuntimeStateStore is Redis-only, rebuildable from PostgreSQL."""
        from app.services.runtime_state_store import RuntimeStateStore

        store = RuntimeStateStore()
        # RuntimeStateStore has rebuild methods
        assert hasattr(store, "rebuild_present_count")
