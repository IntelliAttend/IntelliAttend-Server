"""ATTENDANCE-001/002/003/004: canonical attendance write integrity."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.core.authorization import AuthContext
from app.core.constants import UserRole


def _ctx(role: str) -> AuthContext:
    return AuthContext(
        uid="uid-1", user_id="board-1", email="b@example.com",
        name="Board", role=role, institution_id="tenant-1",
        permissions=["session:view"] if role in (UserRole.BOARD, UserRole.FACULTY, "admin") else [],
    )


class _FakeResult:
    def __init__(self, scalar=None, first=None):
        self._scalar = scalar
        self._first = first

    def scalar_one_or_none(self):
        return self._scalar

    def first(self):
        return self._first


class _FakeSession:
    def __init__(self, results):
        self.results = list(results)
        self.executed = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def execute(self, stmt):
        self.executed.append(stmt)
        return self.results.pop(0)

    async def commit(self):
        return None


@pytest.mark.asyncio
async def test_vault_sync_passes_board_id_and_reports_counts(monkeypatch):
    from app.api.v1 import session as session_api
    from app.services.board import board_mark_service

    captured = []

    async def fake_mark(**kwargs):
        captured.append(kwargs)

    monkeypatch.setattr(
        board_mark_service.BoardMarkService, "mark_students", fake_mark
    )

    body = SimpleNamespace(records=[
        SimpleNamespace(session_id="s1", student_id="stu1", qr_token="", timestamp=""),
        SimpleNamespace(session_id="s1", student_id="stu2", qr_token="", timestamp=""),
    ])

    result = await session_api.sync_offline_vault(body, _ctx(UserRole.BOARD))

    assert captured[0]["board_id"] == "board-1"
    assert captured[0]["enforce_binding"] is True
    assert result["processed_count"] == 2
    assert result["synced_count"] == 2
    assert result["failed_count"] == 0


@pytest.mark.asyncio
async def test_vault_sync_fails_loudly_on_programming_error(monkeypatch):
    from app.api.v1 import session as session_api
    from app.services.board import board_mark_service

    async def broken_mark(**kwargs):
        raise TypeError("missing required argument")

    monkeypatch.setattr(
        board_mark_service.BoardMarkService, "mark_students", broken_mark
    )

    body = SimpleNamespace(records=[
        SimpleNamespace(session_id="s1", student_id="stu1", qr_token="", timestamp=""),
    ])

    with pytest.raises(TypeError):
        await session_api.sync_offline_vault(body, _ctx(UserRole.BOARD))


@pytest.mark.asyncio
async def test_vault_sync_rejects_non_staff(monkeypatch):
    from app.api.v1 import session as session_api

    body = SimpleNamespace(records=[])
    with pytest.raises(HTTPException) as exc:
        await session_api.sync_offline_vault(body, _ctx(UserRole.STUDENT))
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_canical_writer_rejects_student_outside_roster(monkeypatch):
    from app.core.tenancy.context import TenantContext, set_tenant_context
    from app.repositories import attendance_repository as repo_module

    set_tenant_context(TenantContext(tenant_id="tenant-1", user_id="u1", role="board"))
    fake = _FakeSession([
        _FakeResult(scalar="sec-1"),  # session section
        _FakeResult(first=None),       # no active enrollment
    ])
    repo = repo_module.AttendanceRepository()
    repo.session_factory = lambda: fake

    with pytest.raises(ValueError, match="STUDENT_NOT_IN_ROSTER"):
        await repo.create_attendance_record_pg(
            session_id="s1", student_id="intruder", status="present"
        )


@pytest.mark.asyncio
async def test_canonical_writer_allows_enrolled_student(monkeypatch):
    from app.core.tenancy.context import TenantContext, set_tenant_context
    from app.repositories import attendance_repository as repo_module

    set_tenant_context(TenantContext(tenant_id="tenant-1", user_id="u1", role="board"))
    fake = _FakeSession([
        _FakeResult(scalar="sec-1"),
        _FakeResult(first=("enr-1",)),
        _FakeResult(scalar=42),
    ])
    repo = repo_module.AttendanceRepository()
    repo.session_factory = lambda: fake

    record_id = await repo.create_attendance_record_pg(
        session_id="s1", student_id="stu1", status="present"
    )
    assert record_id == 42
