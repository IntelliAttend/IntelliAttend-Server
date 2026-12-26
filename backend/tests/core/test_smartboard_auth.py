"""SMARTBOARD-001/002/003: admin and board endpoints must be gated by identity."""

import pytest
from fastapi import HTTPException

from app.api.v1.board import _require_board
from app.core.authorization import AuthContext
from app.core.constants import UserRole
from app.core.rbac.policies import has_permission
from app.core.rbac.permissions import Permission


def _ctx(role: str) -> AuthContext:
    return AuthContext(
        uid="uid-1", user_id="board-1", email="b@example.com",
        name="Board", role=role, institution_id="tenant-1",
    )


# ── SMARTBOARD-001 ────────────────────────────────────────────────────────
def test_admin_router_requires_manage_permission():
    from app.modules.smartboards.router import router

    assert router.dependencies, "SmartBoard admin router has no permission gate"


@pytest.mark.parametrize("role", [UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.INSTITUTION_ADMIN])
def test_admin_roles_have_manage_permission(role):
    assert has_permission(role, Permission.SMARTBOARD_MANAGE)


@pytest.mark.parametrize("role", [UserRole.BOARD, UserRole.STUDENT, UserRole.FACULTY, UserRole.PRINCIPAL])
def test_non_admin_roles_lack_manage_permission(role):
    assert not has_permission(role, Permission.SMARTBOARD_MANAGE)


# ── SMARTBOARD-002 ────────────────────────────────────────────────────────
def test_require_board_rejects_faculty():
    with pytest.raises(HTTPException) as exc:
        _require_board(_ctx(UserRole.FACULTY))
    assert exc.value.status_code == 403
    assert exc.value.detail["error_code"] == "BOARD_ONLY"


def test_require_board_accepts_board():
    assert _require_board(_ctx(UserRole.BOARD)) is None


@pytest.mark.asyncio
async def test_binding_rejects_foreign_session():
    from types import SimpleNamespace

    from app.services.board.board_mark_service import BoardMarkService

    session = SimpleNamespace(board_id="other-board", room_id=None)
    with pytest.raises(ValueError, match="BOARD_SESSION_MISMATCH"):
        await BoardMarkService.assert_board_session_binding(session, "board-1")


@pytest.mark.asyncio
async def test_binding_accepts_own_session():
    from types import SimpleNamespace

    from app.services.board.board_mark_service import BoardMarkService

    session = SimpleNamespace(board_id="board-1", room_id=None)
    await BoardMarkService.assert_board_session_binding(session, "board-1")


# ── SMARTBOARD-003 ────────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_ws_submit_ignores_client_board_id(monkeypatch):
    from unittest.mock import AsyncMock

    from app.api.v1 import unified_ws
    from app.services.board import board_mark_service

    sent = []

    class FakeWS:
        async def send_json(self, payload):
            sent.append(payload)

    captured = {}

    async def fake_mark_students(**kwargs):
        captured.update(kwargs)
        return {"success": True, "present": 0, "absent": 0}

    monkeypatch.setattr(
        board_mark_service.BoardMarkService, "mark_students", fake_mark_students
    )

    await unified_ws._handle_attendance_submit(
        FakeWS(),
        {
            "session_id": "s1",
            "board_id": "attacker-board",
            "present_emails": [],
            "absent_emails": [],
        },
        authenticated_board_id="real-board",
    )

    assert captured["board_id"] == "real-board"
    assert captured["enforce_binding"] is True
