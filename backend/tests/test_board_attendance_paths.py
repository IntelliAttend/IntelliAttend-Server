import os
"""
Comprehensive tests for SmartBoard attendance paths.

Covers all changes made in Phases 1-3:
  Phase 1 (P0) — BoardMarkService writes to AttendanceRecord, broadcasts events
  Phase 2 (P1) — Session initiation returns roster, lifecycle broadcasts
  Phase 3 (P1) — BoardBulkWorker retry/enqueue, reconciliation endpoint

Each test is isolated — no real DB, no real Redis, no real Firebase.
"""

import json
import time
from datetime import UTC, datetime, timedelta
from unittest.mock import ANY, AsyncMock, MagicMock, PropertyMock, patch

import pytest

pytestmark = pytest.mark.skipif(os.getenv("INTELLIATTEND_TEST_POSTGRES") == "1", reason="SQLite-only fixture harness; covered by CI Test job")
from fastapi import WebSocket

from app.schemas.auth_schema import UserProfile

# ── Fixtures ────────────────────────────────────────────────────────────


@pytest.fixture
def mock_session():
    """Return a mock AttendanceSession in ACTIVE state."""
    session = MagicMock()
    session.id = "session_test_123"
    session.status = "ACTIVE"
    session.faculty_id = "fac_001"
    session.section_id = "CSE-A"
    session.course_code = "CS301"
    session.version = 1
    return session


@pytest.fixture
def mock_board_user():
    """Return a UserProfile with board role for endpoint auth override."""
    return UserProfile(
        id="board_iasb_4208",
        user_id="board_iasb_4208",
        name="Test Board",
        email="iasb-4208@smartboard.intelliattend.com",
        role="board",
        auth_status="active",
        board_id="board_iasb_4208",
        room_id="room_lh_03",
        classroom_id="room_lh_03",
        institution_id="inst_001",
    )


@pytest.fixture
def mock_board_orm_user():
    """ORM-shaped stand-in for the `users` row behind an authenticated board.

    `authorize()` (app/core/authorization.py) is written against the SQLAlchemy
    `User` model and reads `firebase_uid`, `auth_status`, `deleted_at` and
    `is_active` — attributes `UserProfile` (a Pydantic schema) does not carry.
    Tests that drive real HTTP routes through `authorize()` therefore need an
    ORM-like object, not a UserProfile.
    """
    from app.models.user import User

    return User(
        id="board_iasb_4208",
        institution_id="inst_001",
        department_id=None,
        email="iasb-4208@smartboard.intelliattend.com",
        role="board",
        name="Test Board",
        phone=None,
        firebase_uid="uid_board_4208",
        auth_status="active",
        first_login_completed=True,
        is_test_account=False,
        is_active=True,
        deleted_at=None,
    )


# ═══════════════════════════════════════════════════════════════════════════
# PHASE 1: BoardMarkService — core attendance marking service
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_mark_students_success(mock_session):
    """Present and absent students both get written to AttendanceRecord."""
    mock_session_repo = AsyncMock()
    mock_session_repo.find_one = AsyncMock(return_value=mock_session)

    mock_att_repo = AsyncMock()
    mock_att_repo.create_attendance_record_pg = AsyncMock(return_value=1)

    mock_user_repo = AsyncMock()
    mock_user_repo.get_by_id = AsyncMock(return_value=MagicMock(name="Alice"))

    mock_manager = AsyncMock()

    with (
        patch("app.repositories.session_repository.SessionRepository", return_value=mock_session_repo),
        patch("app.repositories.attendance_repository.AttendanceRepository", return_value=mock_att_repo),
        patch("app.repositories.user_repository.UserRepository", return_value=mock_user_repo),
        patch("app.services.system.websocket_manager.manager", mock_manager),
    ):
        from app.services.board.board_mark_service import BoardMarkService

        result = await BoardMarkService.mark_students(
            session_id="session_test_123",
            present_student_ids=["stu_001", "stu_002"],
            absent_student_ids=["stu_003"],
            board_id="board_iasb_4208",
        )

    assert result["success"] is True
    assert result["present"] == 2
    assert result["absent"] == 1
    assert result["total"] == 3

    assert mock_att_repo.create_attendance_record_pg.call_count == 3
    present_calls = [c for c in mock_att_repo.create_attendance_record_pg.call_args_list if c.kwargs["status"] == "present"]
    absent_calls = [c for c in mock_att_repo.create_attendance_record_pg.call_args_list if c.kwargs["status"] == "absent"]
    assert len(present_calls) == 2
    assert len(absent_calls) == 1
    assert present_calls[0].kwargs["student_id"] == "stu_001"
    assert present_calls[1].kwargs["student_id"] == "stu_002"
    assert absent_calls[0].kwargs["student_id"] == "stu_003"
    for call in mock_att_repo.create_attendance_record_pg.call_args_list:
        assert call.kwargs["device_id"] == "SMARTBOARD_board_iasb_4208"

    assert mock_manager.broadcast_to_attendance.call_count == 5


@pytest.mark.asyncio
async def test_mark_students_present_only(mock_session):
    """Only present students — no absent list."""
    mock_session_repo = AsyncMock()
    mock_session_repo.find_one = AsyncMock(return_value=mock_session)

    mock_att_repo = AsyncMock()
    mock_att_repo.create_attendance_record_pg = AsyncMock(return_value=1)

    mock_user_repo = AsyncMock()
    mock_user_repo.get_by_id = AsyncMock(return_value=MagicMock(name="Alice"))

    mock_manager = AsyncMock()

    with (
        patch("app.repositories.session_repository.SessionRepository", return_value=mock_session_repo),
        patch("app.repositories.attendance_repository.AttendanceRepository", return_value=mock_att_repo),
        patch("app.repositories.user_repository.UserRepository", return_value=mock_user_repo),
        patch("app.services.system.websocket_manager.manager", mock_manager),
    ):
        from app.services.board.board_mark_service import BoardMarkService

        result = await BoardMarkService.mark_students(
            session_id="session_test_123",
            present_student_ids=["stu_001"],
            absent_student_ids=[],
            board_id="board_iasb_4208",
        )

    assert result["present"] == 1
    assert result["absent"] == 0
    assert result["total"] == 1


@pytest.mark.asyncio
async def test_mark_students_absent_only(mock_session):
    """Only absent students — no present list."""
    mock_session_repo = AsyncMock()
    mock_session_repo.find_one = AsyncMock(return_value=mock_session)

    mock_att_repo = AsyncMock()
    mock_att_repo.create_attendance_record_pg = AsyncMock(return_value=1)

    mock_user_repo = AsyncMock()
    mock_user_repo.get_by_id = AsyncMock(return_value=MagicMock(name="Bob"))

    mock_manager = AsyncMock()

    with (
        patch("app.repositories.session_repository.SessionRepository", return_value=mock_session_repo),
        patch("app.repositories.attendance_repository.AttendanceRepository", return_value=mock_att_repo),
        patch("app.repositories.user_repository.UserRepository", return_value=mock_user_repo),
        patch("app.services.system.websocket_manager.manager", mock_manager),
    ):
        from app.services.board.board_mark_service import BoardMarkService

        result = await BoardMarkService.mark_students(
            session_id="session_test_123",
            present_student_ids=[],
            absent_student_ids=["stu_003"],
            board_id="board_iasb_4208",
        )

    assert result["present"] == 0
    assert result["absent"] == 1
    assert result["total"] == 1


@pytest.mark.asyncio
async def test_mark_students_empty_lists(mock_session):
    """Both lists empty — zero writes, still broadcasts counts."""
    mock_session_repo = AsyncMock()
    mock_session_repo.find_one = AsyncMock(return_value=mock_session)

    mock_att_repo = AsyncMock()
    mock_user_repo = AsyncMock()
    mock_manager = AsyncMock()

    with (
        patch("app.repositories.session_repository.SessionRepository", return_value=mock_session_repo),
        patch("app.repositories.attendance_repository.AttendanceRepository", return_value=mock_att_repo),
        patch("app.repositories.user_repository.UserRepository", return_value=mock_user_repo),
        patch("app.services.system.websocket_manager.manager", mock_manager),
    ):
        from app.services.board.board_mark_service import BoardMarkService

        result = await BoardMarkService.mark_students(
            session_id="session_test_123",
            present_student_ids=[],
            absent_student_ids=[],
            board_id="board_iasb_4208",
        )

    assert result["present"] == 0
    assert result["absent"] == 0
    assert result["total"] == 0
    assert mock_att_repo.create_attendance_record_pg.call_count == 0


@pytest.mark.asyncio
async def test_mark_students_session_not_found():
    """SessionRepository.find_one returns None → ValueError."""
    mock_session_repo = AsyncMock()
    mock_session_repo.find_one = AsyncMock(return_value=None)

    with patch("app.repositories.session_repository.SessionRepository", return_value=mock_session_repo):
        from app.services.board.board_mark_service import BoardMarkService

        with pytest.raises(ValueError, match="SESSION_NOT_FOUND"):
            await BoardMarkService.mark_students(
                session_id="nonexistent",
                present_student_ids=["stu_001"],
                absent_student_ids=[],
                board_id="board_test",
            )


@pytest.mark.asyncio
async def test_mark_students_session_inactive(mock_session):
    """Session CLOSED beyond the grace window → ValueError.

    A CLOSED session is still accepted while it is inside the 6-hour grace
    window (boards legitimately submit after the period ends), so this test must
    place `ended_at` clearly outside that window. It also must be a real
    datetime: `mark_students` compares it against `now`, and a bare MagicMock
    attribute raises TypeError.
    """
    mock_session.status = "CLOSED"
    mock_session.ended_at = datetime.now(UTC) - timedelta(hours=7)
    mock_session_repo = AsyncMock()
    mock_session_repo.find_one = AsyncMock(return_value=mock_session)

    with patch("app.repositories.session_repository.SessionRepository", return_value=mock_session_repo):
        from app.services.board.board_mark_service import BoardMarkService

        with pytest.raises(ValueError, match="SESSION_INACTIVE"):
            await BoardMarkService.mark_students(
                session_id="session_test_123",
                present_student_ids=["stu_001"],
                absent_student_ids=[],
                board_id="board_test",
            )


@pytest.mark.asyncio
async def test_mark_students_session_inactive_lowercase(mock_session):
    """Session status is 'active' (lowercase) — should still pass."""
    mock_session.status = "active"
    mock_session_repo = AsyncMock()
    mock_session_repo.find_one = AsyncMock(return_value=mock_session)

    mock_att_repo = AsyncMock()
    mock_att_repo.create_attendance_record_pg = AsyncMock(return_value=1)

    mock_user_repo = AsyncMock()
    mock_user_repo.get_by_id = AsyncMock(return_value=MagicMock(name="Alice"))

    mock_manager = AsyncMock()

    with (
        patch("app.repositories.session_repository.SessionRepository", return_value=mock_session_repo),
        patch("app.repositories.attendance_repository.AttendanceRepository", return_value=mock_att_repo),
        patch("app.repositories.user_repository.UserRepository", return_value=mock_user_repo),
        patch("app.services.system.websocket_manager.manager", mock_manager),
    ):
        from app.services.board.board_mark_service import BoardMarkService

        result = await BoardMarkService.mark_students(
            session_id="session_test_123",
            present_student_ids=["stu_001"],
            absent_student_ids=[],
            board_id="board_test",
        )
        assert result["present"] == 1


@pytest.mark.asyncio
async def test_mark_students_repo_error_is_swallowed(mock_session):
    """If create_attendance_record_pg raises, the error is logged but mark continues for other students."""
    mock_session_repo = AsyncMock()
    mock_session_repo.find_one = AsyncMock(return_value=mock_session)

    mock_att_repo = AsyncMock()
    mock_att_repo.create_attendance_record_pg = AsyncMock(side_effect=[1, Exception("DB error")])

    mock_user_repo = AsyncMock()
    mock_user_repo.get_by_id = AsyncMock(return_value=MagicMock(name="Alice"))

    mock_manager = AsyncMock()

    with (
        patch("app.repositories.session_repository.SessionRepository", return_value=mock_session_repo),
        patch("app.repositories.attendance_repository.AttendanceRepository", return_value=mock_att_repo),
        patch("app.repositories.user_repository.UserRepository", return_value=mock_user_repo),
        patch("app.services.system.websocket_manager.manager", mock_manager),
    ):
        from app.services.board.board_mark_service import BoardMarkService

        result = await BoardMarkService.mark_students(
            session_id="session_test_123",
            present_student_ids=["stu_001", "stu_002"],
            absent_student_ids=[],
            board_id="board_test",
        )
        assert result["present"] == 1


@pytest.mark.asyncio
async def test_mark_students_broadcast_events(mock_session):
    """Verify the exact broadcast payloads for present students."""
    mock_session_repo = AsyncMock()
    mock_session_repo.find_one = AsyncMock(return_value=mock_session)

    mock_att_repo = AsyncMock()
    mock_att_repo.create_attendance_record_pg = AsyncMock(return_value=1)

    mock_user_repo = AsyncMock()
    mock_user_repo.get_by_id = AsyncMock(return_value=MagicMock(name="Alice Wonderland"))

    mock_manager = AsyncMock()

    with (
        patch("app.repositories.session_repository.SessionRepository", return_value=mock_session_repo),
        patch("app.repositories.attendance_repository.AttendanceRepository", return_value=mock_att_repo),
        patch("app.repositories.user_repository.UserRepository", return_value=mock_user_repo),
        patch("app.services.system.websocket_manager.manager", mock_manager),
    ):
        from app.services.board.board_mark_service import BoardMarkService

        await BoardMarkService.mark_students(
            session_id="session_test_123",
            present_student_ids=["stu_001"],
            absent_student_ids=["stu_002"],
            board_id="board_test",
        )

    assert mock_manager.broadcast_to_attendance.call_count == 4

    calls = mock_manager.broadcast_to_attendance.call_args_list

    # Call 1: student_verified
    args_1, _ = calls[0]
    assert args_1[0] == "session_test_123"
    assert args_1[1]["type"] == "student_verified"
    assert args_1[1]["student_id"] == "stu_001"
    assert args_1[1]["status"] == "PRESENT"
    assert args_1[1]["source"] == "smartboard_tap"

    # Call 2: attendance_updated
    args_2, _ = calls[1]
    assert args_2[1]["type"] == "attendance_updated"
    assert args_2[1]["present"] == 1
    assert args_2[1]["absent"] == 1

    # Call 3: ATTENDANCE_MARKED (backward compat)
    args_3, _ = calls[2]
    assert args_3[1]["type"] == "ATTENDANCE_MARKED"
    assert args_3[1]["present_count"] == 1
    assert args_3[1]["absent_count"] == 1

    # Call 4: attendance_submitted
    args_4, _ = calls[3]
    assert args_4[1]["type"] == "attendance_submitted"
    assert args_4[1]["session_id"] == "session_test_123"
    assert args_4[1]["present"] == 1


# ═══════════════════════════════════════════════════════════════════════════
# PHASE 1: _handle_attendance_submit — WebSocket handler
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_ws_handle_attendance_submit_success():
    """_handle_attendance_submit with present_emails list → success ack."""
    websocket = AsyncMock(spec=WebSocket)
    websocket.send_json = AsyncMock()

    mock_service = AsyncMock()
    mock_service.mark_students = AsyncMock(return_value={
        "success": True, "session_id": "session_test_123",
        "present": 1, "absent": 0, "total": 1,
    })

    message = {
        "session_id": "session_test_123",
        "present_emails": ["stu_001"],
        "absent_emails": [],
        "board_id": "board_test",
    }

    with patch("app.services.board.board_mark_service.BoardMarkService.mark_students", mock_service.mark_students):
        from app.api.v1.unified_ws import _handle_attendance_submit
        await _handle_attendance_submit(websocket, message, session_id="session_test_123")

    websocket.send_json.assert_called_once()
    _ack = websocket.send_json.call_args.args[0]
    assert _ack["type"] == "attendance_submit_ack"
    assert _ack["success"] is True
    assert _ack["session_id"] == "session_test_123"
    assert _ack["present"] == 1
    assert _ack["absent"] == 0


@pytest.mark.asyncio
async def test_ws_handle_attendance_submit_alternate_keys():
    """_handle_attendance_submit with present_students/absent_students keys (legacy)."""
    websocket = AsyncMock(spec=WebSocket)
    websocket.send_json = AsyncMock()

    mock_service = AsyncMock()
    mock_service.mark_students = AsyncMock(return_value={
        "success": True, "session_id": "session_test_123",
        "present": 2, "absent": 1, "total": 3,
    })

    message = {
        "session_id": "session_test_123",
        "present_students": ["stu_001", "stu_002"],
        "absent_students": ["stu_003"],
        "board_id": "board_test",
    }

    with patch("app.services.board.board_mark_service.BoardMarkService.mark_students", mock_service.mark_students):
        from app.api.v1.unified_ws import _handle_attendance_submit
        await _handle_attendance_submit(websocket, message)

    # Assert on the fields this test is about. The ACK also carries
    # requested_total/failed_count (added when partial-failure reporting was
    # introduced); requiring exact dict equality makes the test brittle.
    websocket.send_json.assert_called_once()
    _ack = websocket.send_json.call_args.args[0]
    assert _ack["type"] == "attendance_submit_ack"
    assert _ack["success"] is True
    assert _ack["session_id"] == "session_test_123"
    assert _ack["present"] == 2
    assert _ack["absent"] == 1


@pytest.mark.asyncio
async def test_ws_handle_attendance_submit_missing_session_id():
    """No session_id in message or arg → MISSING_SESSION_ID error."""
    websocket = AsyncMock(spec=WebSocket)
    websocket.send_json = AsyncMock()

    message = {"present_emails": ["stu_001"], "absent_emails": []}

    from app.api.v1.unified_ws import _handle_attendance_submit
    await _handle_attendance_submit(websocket, message, session_id=None)

    websocket.send_json.assert_called_once_with({
        "type": "attendance_submit_ack",
        "success": False,
        "error": "MISSING_SESSION_ID",
    })


@pytest.mark.asyncio
async def test_ws_handle_attendance_submit_invalid_payload():
    """Non-list present/absent values → INVALID_PAYLOAD error."""
    websocket = AsyncMock(spec=WebSocket)
    websocket.send_json = AsyncMock()

    message = {
        "session_id": "session_test_123",
        "present_emails": "not_a_list",
        "absent_emails": [],
    }

    from app.api.v1.unified_ws import _handle_attendance_submit
    await _handle_attendance_submit(websocket, message, session_id="session_test_123")

    websocket.send_json.assert_called_once_with({
        "type": "attendance_submit_ack",
        "success": False,
        "error": "INVALID_PAYLOAD",
        "message": "present and absent lists must be arrays",
    })


@pytest.mark.asyncio
async def test_ws_handle_attendance_submit_value_error():
    """BoardMarkService raises ValueError → error code sent back."""
    websocket = AsyncMock(spec=WebSocket)
    websocket.send_json = AsyncMock()

    message = {
        "session_id": "nonexistent",
        "present_emails": ["stu_001"],
        "absent_emails": [],
    }

    with patch("app.services.board.board_mark_service.BoardMarkService.mark_students",
               AsyncMock(side_effect=ValueError("SESSION_NOT_FOUND"))):
        from app.api.v1.unified_ws import _handle_attendance_submit
        await _handle_attendance_submit(websocket, message)

    websocket.send_json.assert_called_once_with({
        "type": "attendance_submit_ack",
        "success": False,
        "error": "SESSION_NOT_FOUND",
    })


@pytest.mark.asyncio
async def test_ws_handle_attendance_submit_internal_error():
    """Unexpected exception → INTERNAL_ERROR."""
    websocket = AsyncMock(spec=WebSocket)
    websocket.send_json = AsyncMock()

    message = {
        "session_id": "session_test_123",
        "present_emails": ["stu_001"],
        "absent_emails": [],
    }

    with patch("app.services.board.board_mark_service.BoardMarkService.mark_students",
               AsyncMock(side_effect=RuntimeError("Something broke"))):
        from app.api.v1.unified_ws import _handle_attendance_submit
        await _handle_attendance_submit(websocket, message)

    websocket.send_json.assert_called_once_with({
        "type": "attendance_submit_ack",
        "success": False,
        "error": "INTERNAL_ERROR",
    })


# ═══════════════════════════════════════════════════════════════════════════
# PHASE 2: REST submit_attendance — board.py endpoint
# ═══════════════════════════════════════════════════════════════════════════

class TestSubmitAttendanceREST:

    @pytest.fixture(autouse=True)
    def override_auth_and_routes(self, mock_board_orm_user):
        """Make `authorize()` resolve to a mocked board user.

        These endpoints moved from `deps.get_authenticated_user` to the unified
        `authorize()` dependency (app/core/authorization.py). `authorize()` is a
        plain factory, so overriding the old dependency has no effect and every
        request 401s. We stub the three things it actually does: verify the
        Firebase token, load the ORM user from PostgreSQL, and build the
        AuthContext. The user object must be ORM-shaped (`deleted_at`,
        `is_active`), not a `UserProfile`.
        """
        from app.core import authorization as authz
        from app.repositories.user_repository import UserRepository

        user = mock_board_orm_user
        ctx = authz.AuthContext(
            uid=user.firebase_uid,
            user_id=user.id,
            email=user.email,
            name=user.name,
            role=user.role,
            institution_id=user.institution_id,
            room_id="room_lh_03",
            auth_status="active",
        )

        async def fake_verify(token):
            return {"uid": user.firebase_uid, "email": user.email}

        async def fake_build_ctx(_user, decoded):
            return ctx

        import main as app_module

        # Mirror production module gating: the tenant owns every shipping
        # module, so authorize()'s resolve step returns a full tenant.
        from app.core.tenancy import context as tenancy_ctx
        from app.core.tenancy.entitlements import Module

        async def _full_tenant_resolve(_user, _decoded, **_kw):
            ctx_inst = _user.institution_id if hasattr(_user, 'institution_id') else user.institution_id
            return tenancy_ctx.TenantContext(
                tenant_id=ctx_inst, user_id=_user.id, role=_user.role,
                modules=frozenset(
                    {
                        Module.ATTENDANCE_CORE, Module.ADMIN_CONSOLE, Module.SMARTBOARD,
                        Module.MEDIA_PUSH, Module.NOTIFICATIONS, Module.STUDENT_APP,
                        Module.SYLLABUS, Module.LEAVES, Module.RESOURCES, Module.TRANSPORT,
                    }
                ),
            )

        patches = [
            patch.object(authz, "_verify_firebase_token", fake_verify),
            patch.object(authz, "_build_auth_context", fake_build_ctx),
            patch.object(tenancy_ctx, "resolve_tenant_context", _full_tenant_resolve),
            patch.object(
                UserRepository, "get_user_by_firebase_uid",
                AsyncMock(return_value=user),
            ),
            # `authorize()` backfills firebase_uid on first sight of a user; the
            # test DB has no `users` table, so stub it out too.
            patch.object(
                UserRepository, "backfill_firebase_uid",
                AsyncMock(return_value=None),
            ),
            # RBAC resolver hits the DB; this test has no schema, so stub it.
            patch("app.core.authorization._resolve_permissions", AsyncMock(return_value=[])),
            patch("app.core.tenancy.access.resolve_access", AsyncMock(return_value=type("A", (), {"permissions": frozenset(), "roles": (), "permission_scopes": {}})())),
            patch("app.core.tenancy.campus_scope.resolve_accessible_campuses", AsyncMock(return_value=frozenset())),
        ]
        for p in patches:
            p.start()
        try:
            yield app_module.app
        finally:
            for p in reversed(patches):
                p.stop()
            app_module.app.dependency_overrides.clear()

    def _get_client(self):
        """TestClient carrying a bearer token.

        `authorize()` guards routes with `Security(HTTPBearer())`, so a request
        without an Authorization header is rejected with 401 before the auth
        patches above ever run. Real boards always send the header, so the test
        client does too; the token value is irrelevant because
        `_verify_firebase_token` is patched.
        """
        from fastapi.testclient import TestClient

        import main as app_module
        client = TestClient(app_module.app)
        client.headers.update({"Authorization": "Bearer test-board-token"})
        return client

    def test_submit_attendance_success(self, mock_board_user):
        """POST /api/v1/board/session/attendance/submit → 200 with counts."""
        mock_service = AsyncMock()
        mock_service.mark_students = AsyncMock(return_value={
            "success": True, "session_id": "session_test_123",
            "present": 2, "absent": 1, "total": 3,
        })

        with patch("app.services.board.board_mark_service.BoardMarkService.mark_students", mock_service.mark_students):
            client = self._get_client()
            response = client.post(
                "/api/v1/board/session/attendance/submit",
                json={
                    "session_id": "session_test_123",
                    "present_emails": ["stu_001", "stu_002"],
                    "absent_emails": ["stu_003"],
                },
            )

        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "success"
        assert data["present"] == 2
        assert data["absent"] == 1

    def test_submit_attendance_session_not_found(self, mock_board_user):
        """BoardMarkService raises SESSION_NOT_FOUND → 404."""
        with patch("app.services.board.board_mark_service.BoardMarkService.mark_students",
                   AsyncMock(side_effect=ValueError("SESSION_NOT_FOUND"))):
            client = self._get_client()
            response = client.post(
                "/api/v1/board/session/attendance/submit",
                json={
                    "session_id": "nonexistent",
                    "present_emails": ["stu_001"],
                    "absent_emails": [],
                },
            )

        assert response.status_code == 404
        body = response.json()
        assert "Session not found" in body.get("message", "") or "Session not found" in body.get("detail", "")

    def test_submit_attendance_session_inactive(self, mock_board_user):
        """BoardMarkService raises SESSION_INACTIVE → 400."""
        with patch("app.services.board.board_mark_service.BoardMarkService.mark_students",
                   AsyncMock(side_effect=ValueError("SESSION_INACTIVE"))):
            client = self._get_client()
            response = client.post(
                "/api/v1/board/session/attendance/submit",
                json={
                    "session_id": "session_test_123",
                    "present_emails": ["stu_001"],
                    "absent_emails": [],
                },
            )

        assert response.status_code == 400
        body = response.json()
        assert "Session is not active" in body.get("message", "") or "Session is not active" in body.get("detail", "")

    def test_submit_attendance_invalid_body(self, mock_board_user):
        """Missing required fields → 422."""
        client = self._get_client()
        response = client.post(
            "/api/v1/board/session/attendance/submit",
            json={},
        )

        assert response.status_code == 422


# ═══════════════════════════════════════════════════════════════════════════
# PHASE 3: Reconciliation endpoint
# ═══════════════════════════════════════════════════════════════════════════

class TestReconciliationEndpoint:

    @pytest.fixture(autouse=True)
    def override_auth_and_routes(self, mock_board_orm_user):
        """See TestSubmitAttendanceREST.override_auth_and_routes for rationale."""
        from app.core import authorization as authz
        from app.repositories.user_repository import UserRepository

        user = mock_board_orm_user
        ctx = authz.AuthContext(
            uid=user.firebase_uid,
            user_id=user.id,
            email=user.email,
            name=user.name,
            role=user.role,
            institution_id=user.institution_id,
            room_id="room_lh_03",
            auth_status="active",
        )

        async def fake_verify(token):
            return {"uid": user.firebase_uid, "email": user.email}

        async def fake_build_ctx(_user, decoded):
            return ctx

        import main as app_module

        # Mirror production module gating: the tenant owns every shipping
        # module, so authorize()'s resolve step returns a full tenant.
        from app.core.tenancy import context as tenancy_ctx
        from app.core.tenancy.entitlements import Module

        async def _full_tenant_resolve(_user, _decoded, **_kw):
            ctx_inst = _user.institution_id if hasattr(_user, 'institution_id') else user.institution_id
            return tenancy_ctx.TenantContext(
                tenant_id=ctx_inst, user_id=_user.id, role=_user.role,
                modules=frozenset(
                    {
                        Module.ATTENDANCE_CORE, Module.ADMIN_CONSOLE, Module.SMARTBOARD,
                        Module.MEDIA_PUSH, Module.NOTIFICATIONS, Module.STUDENT_APP,
                        Module.SYLLABUS, Module.LEAVES, Module.RESOURCES, Module.TRANSPORT,
                    }
                ),
            )

        patches = [
            patch.object(authz, "_verify_firebase_token", fake_verify),
            patch.object(authz, "_build_auth_context", fake_build_ctx),
            patch.object(tenancy_ctx, "resolve_tenant_context", _full_tenant_resolve),
            patch.object(
                UserRepository, "get_user_by_firebase_uid",
                AsyncMock(return_value=user),
            ),
            patch.object(
                UserRepository, "backfill_firebase_uid",
                AsyncMock(return_value=None),
            ),
            # RBAC resolver hits the DB; this test has no schema, so stub it.
            patch("app.core.authorization._resolve_permissions", AsyncMock(return_value=[])),
            patch("app.core.tenancy.access.resolve_access", AsyncMock(return_value=type("A", (), {"permissions": frozenset(), "roles": (), "permission_scopes": {}})())),
            patch("app.core.tenancy.campus_scope.resolve_accessible_campuses", AsyncMock(return_value=frozenset())),
        ]
        for p in patches:
            p.start()
        try:
            yield app_module.app
        finally:
            for p in reversed(patches):
                p.stop()
            app_module.app.dependency_overrides.clear()

    def _get_client(self):
        """TestClient carrying a bearer token.

        `authorize()` guards routes with `Security(HTTPBearer())`, so a request
        without an Authorization header is rejected with 401 before the auth
        patches above ever run. Real boards always send the header, so the test
        client does too; the token value is irrelevant because
        `_verify_firebase_token` is patched.
        """
        from fastapi.testclient import TestClient

        import main as app_module
        client = TestClient(app_module.app)
        client.headers.update({"Authorization": "Bearer test-board-token"})
        return client

    def _make_record(self, student_id: str, status: str, confidence: float = 1.0):
        record = MagicMock()
        record.student_id = student_id
        record.status = status
        record.confidence_score = confidence
        record.scanned_at = datetime.now(UTC)
        return record

    def test_reconciliation_returns_present_and_absent(self, mock_board_user):
        """GET /api/v1/board/session/{id}/present-students → present/absent lists."""
        mock_records = [
            self._make_record("stu_001", "present"),
            self._make_record("stu_002", "present"),
            self._make_record("stu_003", "absent"),
        ]

        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = mock_records

        mock_factory = MagicMock()
        mock_session = AsyncMock()
        mock_factory.return_value = mock_session
        mock_session.__aenter__.return_value.execute.return_value = mock_result

        with patch("app.core.database.get_session_factory", return_value=mock_factory):
            client = self._get_client()
            response = client.get("/api/v1/board/session/session_test_123/present-students")

        assert response.status_code == 200
        data = response.json()
        assert data["session_id"] == "session_test_123"
        assert data["present_count"] == 2
        assert data["absent_count"] == 1
        assert data["total_count"] == 3
        assert data["present"] == ["stu_001", "stu_002"]
        assert data["absent"] == ["stu_003"]

    def test_reconciliation_empty_session(self, mock_board_user):
        """No records → present_count=0, absent_count=0."""
        mock_result = MagicMock()
        mock_result.scalars.return_value.all.return_value = []

        mock_factory = MagicMock()
        mock_session = AsyncMock()
        mock_factory.return_value = mock_session
        mock_session.__aenter__.return_value.execute.return_value = mock_result

        with patch("app.core.database.get_session_factory", return_value=mock_factory):
            client = self._get_client()
            response = client.get("/api/v1/board/session/empty_session/present-students")

        assert response.status_code == 200
        data = response.json()
        assert data["present_count"] == 0
        assert data["absent_count"] == 0
        assert data["total_count"] == 0
        assert data["present"] == []
        assert data["absent"] == []


# ═══════════════════════════════════════════════════════════════════════════
# PHASE 3: BoardBulkWorker — Redis queue consumer
# ═══════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_bulk_worker_enqueue():
    """enqueue_bulk pushes JSON payload to Redis list."""
    mock_redis = AsyncMock()

    with patch("app.core.redis.redis_client", mock_redis):
        from app.services.board.board_bulk_worker import BoardBulkWorker
        await BoardBulkWorker.enqueue_bulk(
            session_id="session_test_123",
            present_student_ids=["stu_001"],
            absent_student_ids=["stu_002"],
            board_id="board_test",
        )

    mock_redis.rpush.assert_called_once()
    call_args = mock_redis.rpush.call_args[0]
    assert call_args[0] == "board_bulk_queue"
    payload = json.loads(call_args[1])
    assert payload["session_id"] == "session_test_123"
    assert payload["present_student_ids"] == ["stu_001"]
    assert payload["absent_student_ids"] == ["stu_002"]
    assert payload["board_id"] == "board_test"
    assert payload["retry_count"] == 0
    assert "enqueued_at" in payload


@pytest.mark.asyncio
async def test_bulk_worker_enqueue_no_redis():
    """enqueue_bulk with redis_client=None → logs warning, no crash."""
    with patch("app.core.redis.redis_client", None):
        from app.services.board.board_bulk_worker import BoardBulkWorker
        await BoardBulkWorker.enqueue_bulk(
            session_id="session_test_123",
            present_student_ids=[],
            absent_student_ids=[],
            board_id="board_test",
        )
        # No exception is success


@pytest.mark.asyncio
async def test_bulk_worker_process_success(mock_session):
    """_process calls BoardMarkService.mark_students with correct args."""
    mock_mark = AsyncMock(return_value={
        "success": True, "session_id": "session_test_123",
        "present": 2, "absent": 1, "total": 3,
    })

    payload = {
        "session_id": "session_test_123",
        "present_student_ids": ["stu_001", "stu_002"],
        "absent_student_ids": ["stu_003"],
        "board_id": "board_test",
    }

    with patch("app.services.board.board_mark_service.BoardMarkService.mark_students", mock_mark):
        from app.services.board.board_bulk_worker import BoardBulkWorker
        await BoardBulkWorker._process(payload)

    mock_mark.assert_called_once_with(
        session_id="session_test_123",
        present_student_ids=["stu_001", "stu_002"],
        absent_student_ids=["stu_003"],
        board_id="board_test",
    )


@pytest.mark.asyncio
async def test_bulk_worker_process_permanent_failure():
    """SESSION_NOT_FOUND / SESSION_INACTIVE → payload dropped (not re-queued)."""
    payload = {
        "session_id": "nonexistent",
        "present_student_ids": [],
        "absent_student_ids": [],
        "board_id": "board_test",
    }

    with patch("app.services.board.board_mark_service.BoardMarkService.mark_students",
               AsyncMock(side_effect=ValueError("SESSION_NOT_FOUND"))):
        from app.services.board.board_bulk_worker import BoardBulkWorker
        # Should not raise — permanent errors are handled gracefully
        await BoardBulkWorker._process(payload)

    # SESSION_INACTIVE
    payload["session_id"] = "inactive_session"
    with patch("app.services.board.board_mark_service.BoardMarkService.mark_students",
               AsyncMock(side_effect=ValueError("SESSION_INACTIVE"))):
        await BoardBulkWorker._process(payload)


@pytest.mark.asyncio
async def test_bulk_worker_requeue_not_exhausted():
    """_requeue with retry_count < MAX → re-pushes to Redis list after backoff."""
    mock_redis = AsyncMock()

    payload = {
        "session_id": "session_test_123",
        "present_student_ids": ["stu_001"],
        "absent_student_ids": [],
        "board_id": "board_test",
        "retry_count": 0,
    }

    with (
        patch("app.core.redis.redis_client", mock_redis),
        patch("app.services.board.board_bulk_worker.asyncio.sleep", AsyncMock()),
    ):
        from app.services.board.board_bulk_worker import BoardBulkWorker
        await BoardBulkWorker._requeue(payload)

    mock_redis.rpush.assert_called_once()
    re_payload = json.loads(mock_redis.rpush.call_args[0][1])
    assert re_payload["retry_count"] == 1


@pytest.mark.asyncio
async def test_bulk_worker_requeue_exhausted():
    """_requeue with retry_count > MAX → payload dropped."""
    mock_redis = AsyncMock()

    payload = {
        "session_id": "session_test_123",
        "present_student_ids": ["stu_001"],
        "absent_student_ids": [],
        "board_id": "board_test",
        "retry_count": 4,
    }

    with (
        patch("app.core.redis.redis_client", mock_redis),
        patch("app.services.board.board_bulk_worker.asyncio.sleep", AsyncMock()),
    ):
        from app.services.board.board_bulk_worker import BoardBulkWorker
        await BoardBulkWorker._requeue(payload)

    mock_redis.rpush.assert_not_called()


# ═══════════════════════════════════════════════════════════════════════════
# Integration: Verify the server can import all modules cleanly
# ═══════════════════════════════════════════════════════════════════════════

def test_module_imports():
    """All modified modules import without errors when firebase_admin is mocked."""
    from app.services.board.board_bulk_worker import BoardBulkWorker
    from app.services.board.board_mark_service import BoardMarkService
    assert BoardMarkService is not None
    assert BoardBulkWorker is not None


# ═══════════════════════════════════════════════════════════════════════════
# PHASE 4: submitted_at — finalize vs save-draft distinction
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_mark_students_finalize_sets_submitted_at():
    """finalize=True sets submitted_at on the session."""
    mock_session = MagicMock()
    mock_session.id = "session_test_123"
    mock_session.status = "ACTIVE"
    mock_session.submitted_at = None

    mock_session_repo = AsyncMock()
    mock_session_repo.find_one = AsyncMock(return_value=mock_session)
    mock_session_repo.update = AsyncMock()

    mock_att_repo = AsyncMock()
    mock_att_repo.create_attendance_record_pg = AsyncMock(return_value=1)

    mock_user_repo = AsyncMock()
    mock_user_repo.get_by_id = AsyncMock(return_value=MagicMock(name="Alice"))

    mock_manager = AsyncMock()

    with (
        patch("app.repositories.session_repository.SessionRepository", return_value=mock_session_repo),
        patch("app.repositories.attendance_repository.AttendanceRepository", return_value=mock_att_repo),
        patch("app.repositories.user_repository.UserRepository", return_value=mock_user_repo),
        patch("app.services.system.websocket_manager.manager", mock_manager),
    ):
        from app.services.board.board_mark_service import BoardMarkService

        result = await BoardMarkService.mark_students(
            session_id="session_test_123",
            present_student_ids=["stu_001"],
            absent_student_ids=[],
            board_id="board_iasb_4208",
            finalize=True,
        )

    assert result["finalized"] is True
    assert mock_session.submitted_at is not None
    mock_session_repo.update.assert_called_once_with(mock_session)


@pytest.mark.asyncio
async def test_mark_students_save_draft_does_not_set_submitted_at():
    """finalize=False does NOT set submitted_at on the session."""
    mock_session = MagicMock()
    mock_session.id = "session_test_123"
    mock_session.status = "ACTIVE"
    mock_session.submitted_at = None

    mock_session_repo = AsyncMock()
    mock_session_repo.find_one = AsyncMock(return_value=mock_session)
    mock_session_repo.update = AsyncMock()

    mock_att_repo = AsyncMock()
    mock_att_repo.create_attendance_record_pg = AsyncMock(return_value=1)

    mock_user_repo = AsyncMock()
    mock_user_repo.get_by_id = AsyncMock(return_value=MagicMock(name="Alice"))

    mock_manager = AsyncMock()

    with (
        patch("app.repositories.session_repository.SessionRepository", return_value=mock_session_repo),
        patch("app.repositories.attendance_repository.AttendanceRepository", return_value=mock_att_repo),
        patch("app.repositories.user_repository.UserRepository", return_value=mock_user_repo),
        patch("app.services.system.websocket_manager.manager", mock_manager),
    ):
        from app.services.board.board_mark_service import BoardMarkService

        result = await BoardMarkService.mark_students(
            session_id="session_test_123",
            present_student_ids=["stu_001"],
            absent_student_ids=[],
            board_id="board_iasb_4208",
            finalize=False,
        )

    assert result["finalized"] is False
    assert mock_session.submitted_at is None
    mock_session_repo.update.assert_not_called()


@pytest.mark.asyncio
async def test_mark_students_finalize_broadcasts_attendance_submitted():
    """finalize=True broadcasts attendance_submitted event."""
    mock_session = MagicMock()
    mock_session.id = "session_test_123"
    mock_session.status = "ACTIVE"
    mock_session.submitted_at = None

    mock_session_repo = AsyncMock()
    mock_session_repo.find_one = AsyncMock(return_value=mock_session)
    mock_session_repo.update = AsyncMock()

    mock_att_repo = AsyncMock()
    mock_att_repo.create_attendance_record_pg = AsyncMock(return_value=1)

    mock_user_repo = AsyncMock()
    mock_user_repo.get_by_id = AsyncMock(return_value=MagicMock(name="Alice"))

    mock_manager = AsyncMock()

    with (
        patch("app.repositories.session_repository.SessionRepository", return_value=mock_session_repo),
        patch("app.repositories.attendance_repository.AttendanceRepository", return_value=mock_att_repo),
        patch("app.repositories.user_repository.UserRepository", return_value=mock_user_repo),
        patch("app.services.system.websocket_manager.manager", mock_manager),
    ):
        from app.services.board.board_mark_service import BoardMarkService
        await BoardMarkService.mark_students(
            session_id="session_test_123",
            present_student_ids=["stu_001"],
            absent_student_ids=[],
            board_id="board_test",
            finalize=True,
        )

    calls = mock_manager.broadcast_to_attendance.call_args_list
    # 3 standard broadcasts + 1 attendance_submitted = 4 total
    assert len(calls) == 4
    # Last call is attendance_submitted
    args_4, _ = calls[3]
    assert args_4[1]["type"] == "attendance_submitted"
    assert args_4[1]["session_id"] == "session_test_123"
    assert args_4[1]["present"] == 1


@pytest.mark.asyncio
async def test_mark_students_save_draft_does_not_broadcast_submitted():
    """finalize=False does NOT broadcast attendance_submitted."""
    mock_session = MagicMock()
    mock_session.id = "session_test_123"
    mock_session.status = "ACTIVE"
    mock_session.submitted_at = None

    mock_session_repo = AsyncMock()
    mock_session_repo.find_one = AsyncMock(return_value=mock_session)
    mock_session_repo.update = AsyncMock()

    mock_att_repo = AsyncMock()
    mock_att_repo.create_attendance_record_pg = AsyncMock(return_value=1)

    mock_user_repo = AsyncMock()
    mock_user_repo.get_by_id = AsyncMock(return_value=MagicMock(name="Alice"))

    mock_manager = AsyncMock()

    with (
        patch("app.repositories.session_repository.SessionRepository", return_value=mock_session_repo),
        patch("app.repositories.attendance_repository.AttendanceRepository", return_value=mock_att_repo),
        patch("app.repositories.user_repository.UserRepository", return_value=mock_user_repo),
        patch("app.services.system.websocket_manager.manager", mock_manager),
    ):
        from app.services.board.board_mark_service import BoardMarkService
        await BoardMarkService.mark_students(
            session_id="session_test_123",
            present_student_ids=["stu_001"],
            absent_student_ids=[],
            board_id="board_test",
            finalize=False,
        )

    calls = mock_manager.broadcast_to_attendance.call_args_list
    # 3 standard broadcasts (no attendance_submitted)
    assert len(calls) == 3
    for c in calls:
        pos_args, _ = c
        assert pos_args[1]["type"] != "attendance_submitted"


@pytest.mark.asyncio
async def test_mark_students_finalize_already_submitted_skips_update():
    """If submitted_at is already set, skip duplicate update."""
    mock_session = MagicMock()
    mock_session.id = "session_test_123"
    mock_session.status = "ACTIVE"
    mock_session.submitted_at = datetime(2026, 7, 2, 10, 0, 0, tzinfo=UTC)

    mock_session_repo = AsyncMock()
    mock_session_repo.find_one = AsyncMock(return_value=mock_session)
    mock_session_repo.update = AsyncMock()

    mock_att_repo = AsyncMock()
    mock_att_repo.create_attendance_record_pg = AsyncMock(return_value=1)

    mock_user_repo = AsyncMock()
    mock_user_repo.get_by_id = AsyncMock(return_value=MagicMock(name="Alice"))

    mock_manager = AsyncMock()

    with (
        patch("app.repositories.session_repository.SessionRepository", return_value=mock_session_repo),
        patch("app.repositories.attendance_repository.AttendanceRepository", return_value=mock_att_repo),
        patch("app.repositories.user_repository.UserRepository", return_value=mock_user_repo),
        patch("app.services.system.websocket_manager.manager", mock_manager),
    ):
        from app.services.board.board_mark_service import BoardMarkService
        await BoardMarkService.mark_students(
            session_id="session_test_123",
            present_student_ids=["stu_001"],
            absent_student_ids=[],
            board_id="board_test",
            finalize=True,
        )

    mock_session_repo.update.assert_not_called()


# ═══════════════════════════════════════════════════════════════════════════
# PHASE 4: attendance_save_draft — WebSocket handler
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_ws_handle_attendance_save_draft_success():
    """attendance_save_draft → success ack with finalize=False."""
    websocket = AsyncMock(spec=WebSocket)
    websocket.send_json = AsyncMock()

    mock_service = AsyncMock()
    mock_service.mark_students = AsyncMock(return_value={
        "success": True, "session_id": "session_test_123",
        "present": 1, "absent": 0, "total": 1, "finalized": False,
    })

    message = {
        "session_id": "session_test_123",
        "present_emails": ["stu_001"],
        "absent_emails": [],
        "board_id": "board_test",
    }

    with patch("app.services.board.board_mark_service.BoardMarkService.mark_students", mock_service.mark_students):
        from app.api.v1.unified_ws import _handle_attendance_save_draft
        await _handle_attendance_save_draft(websocket, message, session_id="session_test_123")

    mock_service.mark_students.assert_called_once_with(
        session_id="session_test_123",
        present_student_ids=["stu_001"],
        absent_student_ids=[],
        board_id="board_test",
        finalize=False,
    )
    websocket.send_json.assert_called_once()
    _ack = websocket.send_json.call_args.args[0]
    assert _ack["type"] == "attendance_save_draft_ack"
    assert _ack["success"] is True
    assert _ack["session_id"] == "session_test_123"
    assert _ack["present"] == 1
    assert _ack["absent"] == 0


@pytest.mark.asyncio
async def test_ws_handle_attendance_save_draft_missing_session_id():
    """No session_id → MISSING_SESSION_ID error."""
    websocket = AsyncMock(spec=WebSocket)
    websocket.send_json = AsyncMock()

    message = {"present_emails": ["stu_001"], "absent_emails": []}

    from app.api.v1.unified_ws import _handle_attendance_save_draft
    await _handle_attendance_save_draft(websocket, message, session_id=None)

    websocket.send_json.assert_called_once_with({
        "type": "attendance_save_draft_ack",
        "success": False,
        "error": "MISSING_SESSION_ID",
    })


@pytest.mark.asyncio
async def test_ws_handle_attendance_save_draft_value_error():
    """BoardMarkService raises ValueError → error code sent back."""
    websocket = AsyncMock(spec=WebSocket)
    websocket.send_json = AsyncMock()

    message = {
        "session_id": "nonexistent",
        "present_emails": ["stu_001"],
        "absent_emails": [],
    }

    with patch("app.services.board.board_mark_service.BoardMarkService.mark_students",
               AsyncMock(side_effect=ValueError("SESSION_NOT_FOUND"))):
        from app.api.v1.unified_ws import _handle_attendance_save_draft
        await _handle_attendance_save_draft(websocket, message)

    websocket.send_json.assert_called_once_with({
        "type": "attendance_save_draft_ack",
        "success": False,
        "error": "SESSION_NOT_FOUND",
    })


@pytest.mark.asyncio
async def test_ws_handle_attendance_save_draft_invalid_payload():
    """Non-list present values → INVALID_PAYLOAD error."""
    websocket = AsyncMock(spec=WebSocket)
    websocket.send_json = AsyncMock()

    message = {
        "session_id": "session_test_123",
        "present_emails": "not_a_list",
        "absent_emails": [],
    }

    from app.api.v1.unified_ws import _handle_attendance_save_draft
    await _handle_attendance_save_draft(websocket, message, session_id="session_test_123")

    websocket.send_json.assert_called_once_with({
        "type": "attendance_save_draft_ack",
        "success": False,
        "error": "INVALID_PAYLOAD",
        "message": "present and absent lists must be arrays",
    })


# ═══════════════════════════════════════════════════════════════════════════
# PHASE 4: attendance_tap — individual SmartBoard tap handler
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_ws_handle_attendance_tap_success():
    """attendance_tap → writes record + broadcasts + ack."""
    websocket = AsyncMock(spec=WebSocket)
    websocket.send_json = AsyncMock()

    mock_att_repo = AsyncMock()
    mock_att_repo.create_attendance_record_pg = AsyncMock(return_value=1)

    mock_user_repo = AsyncMock()
    mock_user_repo.get_by_id = AsyncMock(return_value=MagicMock(name="Bob Student"))

    mock_manager = AsyncMock()

    message = {
        "session_id": "session_test_123",
        "student_id": "stu_001",
        "status": "present",
        "board_id": "board_test",
    }

    with (
        patch("app.repositories.attendance_repository.AttendanceRepository", return_value=mock_att_repo),
        patch("app.repositories.user_repository.UserRepository", return_value=mock_user_repo),
        patch("app.services.system.websocket_manager.manager", mock_manager),
    ):
        from app.api.v1.unified_ws import _handle_attendance_tap
        await _handle_attendance_tap(websocket, message, session_id="session_test_123")

    mock_att_repo.create_attendance_record_pg.assert_called_once_with(
        session_id="session_test_123",
        student_id="stu_001",
        status="present",
        confidence_score=1.0,
        device_id="SMARTBOARD_board_test",
    )

    mock_manager.broadcast_to_attendance.assert_called_once()
    call_args = mock_manager.broadcast_to_attendance.call_args
    assert call_args[0][0] == "session_test_123"
    assert call_args[0][1]["type"] == "student_verified"

    websocket.send_json.assert_called_once_with({
        "type": "attendance_tap_ack",
        "success": True,
        "student_id": "stu_001",
        "status": "present",
    })


@pytest.mark.asyncio
async def test_ws_handle_attendance_tap_absent_status():
    """attendance_tap with status absent → correct broadcast + record."""
    websocket = AsyncMock(spec=WebSocket)
    websocket.send_json = AsyncMock()

    mock_att_repo = AsyncMock()
    mock_att_repo.create_attendance_record_pg = AsyncMock(return_value=1)

    mock_user_repo = AsyncMock()
    mock_user_repo.get_by_id = AsyncMock(return_value=MagicMock(name="Bob Student"))

    mock_manager = AsyncMock()

    message = {
        "session_id": "session_test_123",
        "student_id": "stu_001",
        "status": "absent",
        "board_id": "board_test",
    }

    with (
        patch("app.repositories.attendance_repository.AttendanceRepository", return_value=mock_att_repo),
        patch("app.repositories.user_repository.UserRepository", return_value=mock_user_repo),
        patch("app.services.system.websocket_manager.manager", mock_manager),
    ):
        from app.api.v1.unified_ws import _handle_attendance_tap
        await _handle_attendance_tap(websocket, message, session_id="session_test_123")

    mock_att_repo.create_attendance_record_pg.assert_called_once_with(
        session_id="session_test_123",
        student_id="stu_001",
        status="absent",
        confidence_score=1.0,
        device_id="SMARTBOARD_board_test",
    )

    mock_manager.broadcast_to_attendance.assert_called_once()
    call_args = mock_manager.broadcast_to_attendance.call_args
    assert call_args[0][0] == "session_test_123"
    assert call_args[0][1]["type"] == "student_verified"
    assert call_args[0][1]["status"] == "ABSENT"

    websocket.send_json.assert_called_once_with({
        "type": "attendance_tap_ack",
        "success": True,
        "student_id": "stu_001",
        "status": "absent",
    })


@pytest.mark.asyncio
async def test_ws_handle_attendance_tap_missing_fields():
    """Missing session_id or student_id → MISSING_FIELDS error."""
    websocket = AsyncMock(spec=WebSocket)
    websocket.send_json = AsyncMock()

    message = {"status": "present"}

    from app.api.v1.unified_ws import _handle_attendance_tap
    await _handle_attendance_tap(websocket, message, session_id=None)

    websocket.send_json.assert_called_once_with({
        "type": "attendance_tap_ack",
        "success": False,
        "error": "MISSING_FIELDS",
        "message": "session_id and student_id are required",
    })


@pytest.mark.asyncio
async def test_ws_handle_attendance_tap_db_error():
    """DB write fails → error ack, graceful handling."""
    websocket = AsyncMock(spec=WebSocket)
    websocket.send_json = AsyncMock()

    mock_att_repo = AsyncMock()
    mock_att_repo.create_attendance_record_pg = AsyncMock(side_effect=Exception("DB error"))

    message = {
        "session_id": "session_test_123",
        "student_id": "stu_001",
        "status": "present",
    }

    with patch("app.repositories.attendance_repository.AttendanceRepository", return_value=mock_att_repo):
        from app.api.v1.unified_ws import _handle_attendance_tap
        await _handle_attendance_tap(websocket, message, session_id="session_test_123")

    websocket.send_json.assert_called_once()
    call_args = websocket.send_json.call_args[0][0]
    assert call_args["type"] == "attendance_tap_ack"
    assert call_args["success"] is False
    assert call_args["student_id"] == "stu_001"


# ═══════════════════════════════════════════════════════════════════════════
# PHASE 4: Submit-before-End gate in SessionService.end_session()
# ═══════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_end_session_blocked_when_not_submitted():
    """end_session raises HTTPException 400 if submitted_at is None."""
    mock_session = MagicMock()
    mock_session.id = "session_test_123"
    mock_session.submitted_at = None

    mock_repo = AsyncMock()
    mock_repo.get_by_id = AsyncMock(return_value=mock_session)

    from app.services.session_service import SessionService
    svc = SessionService(session_repo=mock_repo)

    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc_info:
        await svc.end_session("session_test_123")

    assert exc_info.value.status_code == 400
    detail = exc_info.value.detail
    assert detail["error_code"] == "ATTENDANCE_NOT_SUBMITTED"


@pytest.mark.asyncio
async def test_end_session_allowed_when_submitted():
    """end_session proceeds if submitted_at is set."""
    mock_session = MagicMock()
    mock_session.id = "session_test_123"
    mock_session.submitted_at = datetime(2026, 7, 2, 10, 0, 0, tzinfo=UTC)
    mock_session.status = "ACTIVE"
    mock_session.version = 1

    mock_repo = AsyncMock()
    mock_repo.get_by_id = AsyncMock(return_value=mock_session)
    mock_repo.update = AsyncMock()

    from app.services.session_service import SessionService
    svc = SessionService(session_repo=mock_repo)

    import app.services.active_sessions_service as ass
    with patch.object(ass.ActiveSessionsService, "end_active_session", AsyncMock()):
        result = await svc.end_session("session_test_123")

    assert result["state"] == "CLOSED"


@pytest.mark.asyncio
async def test_end_session_force_bypasses_submit_check():
    """force=True bypasses the submitted_at check (for background tasks)."""
    mock_session = MagicMock()
    mock_session.id = "session_test_123"
    mock_session.submitted_at = None
    mock_session.status = "ACTIVE"
    mock_session.version = 1

    mock_repo = AsyncMock()
    mock_repo.get_by_id = AsyncMock(return_value=mock_session)
    mock_repo.update = AsyncMock()

    from app.services.session_service import SessionService
    svc = SessionService(session_repo=mock_repo)

    import app.services.active_sessions_service as ass
    with patch.object(ass.ActiveSessionsService, "end_active_session", AsyncMock()):
        result = await svc.end_session("session_test_123", force=True)

    assert result["state"] == "CLOSED"


# ═══════════════════════════════════════════════════════════════════════════
# PHASE 4: Broadcast helpers — board_status payload builder
# ═══════════════════════════════════════════════════════════════════════════


def test_build_board_status_payload_online():
    """build_board_status_payload produces correct online event."""
    from app.services.system.broadcast_helper import build_board_status_payload

    payload = build_board_status_payload(
        board_id="board_iasb_4208",
        status="online",
        session_id="session_test_123",
    )

    assert payload["type"] == "board_status"
    assert payload["event"] == "board_status"
    assert payload["board_id"] == "board_iasb_4208"
    assert payload["status"] == "online"
    assert payload["session_id"] == "session_test_123"
    assert "timestamp" in payload


def test_build_board_status_payload_offline():
    """build_board_status_payload produces correct offline event."""
    from app.services.system.broadcast_helper import build_board_status_payload

    payload = build_board_status_payload(
        board_id="board_iasb_4208",
        status="offline",
    )

    assert payload["status"] == "offline"
    assert payload["board_id"] == "board_iasb_4208"
