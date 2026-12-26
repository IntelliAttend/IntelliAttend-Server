"""STUDENT-004/005/006 and FACULTY-001 regression guards."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.core.tenancy.context import TenantContext, set_tenant_context


def test_score_ranges_are_enforced():
    from app.modules.students.schemas import CreateStudentRequest, UpdateStudentRequest

    with pytest.raises(ValidationError):
        CreateStudentRequest(
            roll_number="R1", name="Test User", email="t@example.com", ssc_score=120
        )
    with pytest.raises(ValidationError):
        UpdateStudentRequest(btech_cgpa=11)
    with pytest.raises(ValidationError):
        UpdateStudentRequest(backlogs_count=-1)


class _Result:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value

    def first(self):
        return (self.value,) if self.value else None


class _Session:
    def __init__(self, user, profile=None):
        self.user = user
        self.profile = profile

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def get(self, model, ident):
        return self.user

    async def execute(self, stmt):
        return _Result(self.profile)

    async def commit(self):
        return None


@pytest.mark.asyncio
async def test_toggle_refuses_non_student(monkeypatch):
    from app.modules.students import service as mod

    set_tenant_context(TenantContext(tenant_id="t1", user_id="u1", role="admin"))
    fake = _Session(SimpleNamespace(role="faculty", is_active=True))
    monkeypatch.setattr(mod, "get_session_factory", lambda: (lambda: fake))
    with pytest.raises(ValueError, match="NOT_A_STUDENT"):
        await mod.StudentService.toggle_status("u2", "active", "admin1")


@pytest.mark.asyncio
async def test_reactivation_clears_archive_stamp(monkeypatch):
    from app.modules.students import service as mod

    set_tenant_context(TenantContext(tenant_id="t1", user_id="u1", role="admin"))
    profile = SimpleNamespace(deleted_at=datetime.now(UTC), updated_at=None)
    fake = _Session(SimpleNamespace(role="student", is_active=False), profile)
    monkeypatch.setattr(mod, "get_session_factory", lambda: (lambda: fake))
    label = await mod.StudentService.toggle_status("u2", "blocked", "admin1")
    assert label == "unblocked"
    assert profile.deleted_at is None


@pytest.mark.asyncio
async def test_missing_profile_is_not_silent(monkeypatch):
    from app.modules.students import service as mod

    set_tenant_context(TenantContext(tenant_id="t1", user_id="u1", role="admin"))
    fake = _Session(SimpleNamespace(role="student", is_active=True, name="A", phone=""))
    monkeypatch.setattr(mod, "get_session_factory", lambda: (lambda: fake))
    with pytest.raises(ValueError, match="STUDENT_PROFILE_NOT_FOUND"):
        await mod.StudentService.update_student("u2", {"name": "New"})


@pytest.mark.asyncio
async def test_faculty_email_immutable_on_update(monkeypatch):
    from app.modules.faculties import service as mod

    set_tenant_context(TenantContext(tenant_id="t1", user_id="u1", role="admin"))
    user = SimpleNamespace(role="faculty", name="A", email="old@faculty.edu", phone="")
    fake = _Session(user, SimpleNamespace(updated_at=None))
    monkeypatch.setattr(mod, "get_session_factory", lambda: (lambda: fake))
    with pytest.raises(ValueError, match="EMAIL_CHANGE_NOT_SUPPORTED"):
        await mod.FacultyService.update_faculty("u2", {"email": "new@faculty.edu"})
