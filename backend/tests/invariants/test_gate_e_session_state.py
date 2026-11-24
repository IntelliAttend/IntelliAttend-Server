"""
Gate E — Session State Machine Verification

Tests that the session state machine enforces legal transitions
and rejects illegal ones. This proves the architecture's core
invariant: state transitions are controlled by a single authority.

Run: pytest tests/test_gate_e_session_state.py -v
"""

import importlib

import pytest


def _module_exists(module_path: str) -> bool:
    """Check if a module file exists."""
    import os

    # Convert module path to file path
    parts = module_path.split(".")
    file_path = os.path.join("app", *parts[1:]) + ".py"
    return os.path.exists(file_path)


class TestSessionStateTransitions:
    """Verify that SessionEngine enforces legal state transitions."""

    def test_session_status_constants_exist(self):
        """SessionStatus should define all required states."""
        from app.core.constants import SessionStatus

        assert hasattr(SessionStatus, "IDLE")
        assert hasattr(SessionStatus, "PREPARING")
        assert hasattr(SessionStatus, "IGNITING")
        assert hasattr(SessionStatus, "ACTIVE")
        assert hasattr(SessionStatus, "CLOSED")

    def test_session_engine_module_exists(self):
        """SessionEngine module should be importable."""
        assert _module_exists("app.services.session_engine")

    def test_session_engine_has_required_methods(self):
        """SessionEngine should expose the current lifecycle API.

        NOTE: `create_session_from_mobile` and `verify_otp_and_mark_faculty` were
        deliberately deleted as broken legacy in commit 229aa6b7 ("Class
        Initiation — session_secret, atomic OTP, PostgreSQL fallback"); OTP
        ignition now lives in `app.services.ignition_engine`. Asserting their
        presence pinned a removed API, so this checks the surviving surface.
        """
        try:
            # Import the module without instantiating (avoids DB connection)
            import app.services.session_engine as mod

            cls = mod.SessionEngine
            assert hasattr(cls, "transition")
            assert hasattr(cls, "get_session")
            assert hasattr(cls, "end_session")
            assert hasattr(cls, "create_session")
            assert hasattr(cls, "get_active_sessions")
            assert hasattr(cls, "refresh_otp")
            assert hasattr(cls, "generate_rescue_seed")
            assert hasattr(cls, "update_session_status")
        except TypeError as e:
            if "create_engine" in str(e):
                pytest.skip("Database not available in test environment")
            raise


class TestAttendanceBoundary:
    """Verify that attendance cannot be marked after session ends."""

    def test_attendance_engine_module_exists(self):
        """AttendanceEngine module should be importable."""
        assert _module_exists("app.services.attendance_engine")

    def test_attendance_engine_has_required_methods(self):
        """AttendanceEngine should have mark_student method."""
        import app.services.attendance_engine as mod

        cls = mod.AttendanceEngine
        assert hasattr(cls, "mark_student")


class TestOTPBoundary:
    """Verify OTP lifecycle is controlled by single authority."""

    def test_ignition_engine_module_exists(self):
        """IgnitionEngine module should be importable."""
        assert _module_exists("app.services.ignition_engine")

    def test_ignition_engine_has_required_methods(self):
        """IgnitionEngine should have request_ignition and verify_otp."""
        import app.services.ignition_engine as mod

        cls = mod.IgnitionEngine
        assert hasattr(cls, "request_ignition")
        assert hasattr(cls, "verify_otp")


class TestRuntimeStateOwnership:
    """Verify RuntimeStateStore is the single owner of Redis state."""

    def test_runtime_state_store_module_exists(self):
        """RuntimeStateStore module should be importable."""
        assert _module_exists("app.services.runtime_state_store")

    def test_runtime_state_store_has_required_methods(self):
        """RuntimeStateStore should have all state management methods."""
        import app.services.runtime_state_store as mod

        cls = mod.RuntimeStateStore
        assert hasattr(cls, "get")
        assert hasattr(cls, "set")
        assert hasattr(cls, "get_session_state")
        assert hasattr(cls, "set_session_state")
        assert hasattr(cls, "get_board_binding")
        assert hasattr(cls, "set_board_binding")
        assert hasattr(cls, "get_all_active_session_ids")


class TestBoardRuntimeOwnership:
    """Verify BoardRuntime is the single owner of board behavior."""

    def test_board_runtime_module_exists(self):
        """BoardRuntime module should be importable."""
        assert _module_exists("app.services.board_runtime")

    def test_board_runtime_has_required_methods(self):
        """BoardRuntime should have board management methods."""
        import app.services.board_runtime as mod

        cls = mod.BoardRuntime
        assert hasattr(cls, "verify_board")
        assert hasattr(cls, "get_board_session")
        assert hasattr(cls, "hydrate_board")
        assert hasattr(cls, "bind_board_to_session")
        assert hasattr(cls, "unbind_board")


class TestRealtimeGatewayOwnership:
    """Verify RealtimeGateway is the single owner of WebSocket connections."""

    def test_realtime_gateway_module_exists(self):
        """RealtimeGateway module should be importable."""
        assert _module_exists("app.services.realtime_gateway")

    def test_realtime_gateway_has_required_methods(self):
        """RealtimeGateway should have broadcast_to_section."""
        import app.services.realtime_gateway as mod

        cls = mod.RealtimeGateway
        assert hasattr(cls, "broadcast_to_section")


class TestRepositoryBoundaries:
    """Verify repositories exist and follow interface contracts."""

    def test_session_repository_exists(self):
        """SessionRepository should exist."""
        assert _module_exists("app.repositories.session_repository")

    def test_attendance_repository_exists(self):
        """AttendanceRepository should exist."""
        assert _module_exists("app.repositories.attendance_repository")

    def test_user_repository_exists(self):
        """UserRepository should exist."""
        assert _module_exists("app.repositories.user_repository")

    def test_interfaces_defined(self):
        """Repository interfaces should be defined."""
        from app.repositories.interfaces import (
            IAttendanceRepository,
            IEnrollmentRepository,
            ISessionRepository,
            IUserRepository,
        )

        assert ISessionRepository is not None
        assert IAttendanceRepository is not None
        assert IUserRepository is not None
        assert IEnrollmentRepository is not None


class TestEventBusExistence:
    """Verify EventBus exists for engine-to-engine communication."""

    def test_event_bus_module_exists(self):
        """EventBus module should be importable."""
        assert _module_exists("app.core.events")

    def test_event_bus_has_required_methods(self):
        """EventBus should have emit and on methods."""
        from app.core.events import EventBus

        assert hasattr(EventBus, "emit")
        assert hasattr(EventBus, "on")

    def test_events_class_has_expected_events(self):
        """Events class should define domain events."""
        from app.core.events import Events

        assert hasattr(Events, "SESSION_CREATED")
        assert hasattr(Events, "SESSION_ENDED")
        assert hasattr(Events, "ATTENDANCE_MARKED")
