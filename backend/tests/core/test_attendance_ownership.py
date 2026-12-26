"""ATTENDANCE-005/011 and SECURITY-006 regression guards."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException


@pytest.mark.asyncio
async def test_manual_mark_refuses_another_facultys_session(monkeypatch):
    from app.services.attendance import faculty_manual_service as mod

    service = mod.FacultyManualAttendanceService()
    fake_session_service = SimpleNamespace(
        get_session_details=AsyncMock(
            return_value={"faculty_id": "other@faculty.edu"}
        )
    )
    monkeypatch.setattr(
        "app.services.auth.session_service.SessionService", lambda: fake_session_service
    )

    with pytest.raises(HTTPException) as exc:
        await service.mark_manual(
            session_id="s1", student_id="stu1",
            faculty_id="mine", faculty_email="mine@faculty.edu",
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_batch_mark_refuses_unknown_session(monkeypatch):
    from fastapi import HTTPException

    from app.api.v1 import faculty

    class _FakeCtx:
        user_id = "u1"
        email = "me@faculty.edu"

    class _FakeDb:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, model, ident):
            return None

    monkeypatch.setattr(
        "app.core.database.get_session_factory", lambda: (lambda: _FakeDb())
    )
    req = SimpleNamespace(
        session_id="unknown", section_id="s1", course_code="C1", records=[]
    )
    with pytest.raises(HTTPException) as exc:
        await faculty.mark_batch_attendance(req, _FakeCtx())
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_fake_enrollment_proof_endpoints_removed():
    from app.api.v1.student import enrollment_contract, get_enrollment_challenge, get_nonce

    for coro in (enrollment_contract(SimpleNamespace(user_id="u1")), get_enrollment_challenge(), get_nonce(SimpleNamespace(user_id="u1"))):
        with pytest.raises(HTTPException) as exc:
            await coro
        assert exc.value.status_code == 501


@pytest.mark.asyncio
async def test_update_file_rejects_traversal(tmp_path, monkeypatch):
    from app.services.board import board_update_service as mod

    monkeypatch.setattr(mod, "UPDATE_DIR", tmp_path)
    assert await mod.BoardUpdateService.get_update_file("../outside.exe") is None
