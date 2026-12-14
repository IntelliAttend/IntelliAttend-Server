"""
Regression test — session attendance edit endpoint (admin any / faculty own).

The admin panel's SessionDetail "Edit attendance" button calls
PUT /api/v2/admin/sessions/{id}/attendance. This locks:
  - Admin/principal/HOD/super_admin may edit any session
  - Faculty may only edit sessions they own (403 otherwise)
  - Invalid status values are rejected (400)
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.constants import UserRole
from app.core.tenancy.context import (
    TenantContext,
    clear_tenant_context,
    set_tenant_context,
)
from app.modules.sessions.service import SessionService


@pytest.fixture(autouse=True)
def _campus_on_the_stack():
    """These are request-path services, so a campus is on the stack.

    The endpoint this file covers sits behind ``authorize()``, which
    establishes the campus before the service runs. The service now
    refuses to query a tenant table without one - fail closed - so the
    test has to reproduce the request it is simulating.
    """
    set_tenant_context(TenantContext(tenant_id="campus_a", role="faculty"))
    yield
    clear_tenant_context()


class FakeDB:
    """Minimal fake async DB session implementing the bits the service uses."""

    def __init__(self, session_obj=None):
        self.session_obj = session_obj
        self.executed = []
        self.committed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, model, session_id):
        return self.session_obj

    async def execute(self, stmt):
        self.executed.append(stmt)
        # counts query: return (status, count) rows
        return SimpleNamespace(all=lambda: [("present", 3), ("absent", 2)])

    async def commit(self):
        self.committed = True


def _ctx(role: str, user_id: str = "faculty-x@mrcet.intelliattend.com"):
    # Capability-based auth: broad edit rights come from attendance:override,
    # not from a hardcoded role label.
    permissions = (
        ["attendance:override"]
        if role in (UserRole.ADMIN, UserRole.SUPER_ADMIN, UserRole.PRINCIPAL, UserRole.HOD)
        else []
    )
    return SimpleNamespace(
        role=role,
        user_id=user_id,
        uid="uid123",
        email="e@x.com",
        name="n",
        institution_id=None,
        department_id=None,
        section_id=None,
        room_id=None,
        assigned_class_ids=[],
        permissions=permissions,
        auth_status="active",
    )


def _session(faculty_id: str, course: str = "CS101", section: str = "SEC-A"):
    return SimpleNamespace(
        id="sess-1",
        faculty_id=faculty_id,
        course_code=course,
        section_id=section,
        submitted_at=None,
        status="ACTIVE",
    )


class TestUpdateSessionAttendance:
    @pytest.mark.asyncio
    async def test_faculty_can_edit_own_session(self):
        db = FakeDB(_session("faculty-x@mrcet.intelliattend.com"))
        factory = MagicMock()
        factory.return_value = db

        with (
            patch("app.modules.sessions.service.get_session_factory", return_value=factory),
            patch(
                "app.services.common.cache_invalidator.invalidate_attendance_students",
                new=AsyncMock(),
            ),
            patch(
                "app.services.system.websocket_manager.manager",
                MagicMock(),
            ),
        ):
            result = await SessionService.update_session_attendance(
                "sess-1",
                [{"student_id": "stu1", "status": "absent"}],
                _ctx(UserRole.FACULTY, "faculty-x@mrcet.intelliattend.com"),
            )

        assert result["updated"] == 1
        assert db.committed is True
        assert db.session_obj.submitted_at is not None  # edit implies submitted

    @pytest.mark.asyncio
    async def test_faculty_cannot_edit_others_session(self):
        db = FakeDB(_session("faculty-y@mrcet.intelliattend.com"))
        factory = MagicMock()
        factory.return_value = db

        with patch("app.modules.sessions.service.get_session_factory", return_value=factory):
            with pytest.raises(Exception) as exc_info:
                await SessionService.update_session_attendance(
                    "sess-1",
                    [{"student_id": "stu1", "status": "present"}],
                    _ctx(UserRole.FACULTY, "faculty-x@mrcet.intelliattend.com"),
                )

        assert exc_info.value.status_code == 403

    @pytest.mark.asyncio
    async def test_admin_can_edit_any_session(self):
        db = FakeDB(_session("faculty-y@mrcet.intelliattend.com"))
        factory = MagicMock()
        factory.return_value = db

        with (
            patch("app.modules.sessions.service.get_session_factory", return_value=factory),
            patch(
                "app.services.common.cache_invalidator.invalidate_attendance_students",
                new=AsyncMock(),
            ),
            patch(
                "app.services.system.websocket_manager.manager",
                MagicMock(),
            ),
        ):
            result = await SessionService.update_session_attendance(
                "sess-1",
                [{"student_id": "stu1", "status": "present"}],
                _ctx(UserRole.ADMIN, "admin@mrcet.intelliattend.com"),
            )

        assert result["updated"] == 1

    @pytest.mark.asyncio
    async def test_invalid_status_rejected(self):
        db = FakeDB(_session("faculty-x@mrcet.intelliattend.com"))
        factory = MagicMock()
        factory.return_value = db

        with patch("app.modules.sessions.service.get_session_factory", return_value=factory):
            with pytest.raises(Exception) as exc_info:
                await SessionService.update_session_attendance(
                    "sess-1",
                    [{"student_id": "stu1", "status": "late"}],
                    _ctx(UserRole.ADMIN, "admin@mrcet.intelliattend.com"),
                )

        assert exc_info.value.status_code == 400

    @pytest.mark.asyncio
    async def test_student_role_denied(self):
        db = FakeDB(_session("faculty-x@mrcet.intelliattend.com"))
        factory = MagicMock()
        factory.return_value = db

        with patch("app.modules.sessions.service.get_session_factory", return_value=factory):
            with pytest.raises(Exception) as exc_info:
                await SessionService.update_session_attendance(
                    "sess-1",
                    [{"student_id": "stu1", "status": "present"}],
                    _ctx(UserRole.STUDENT, "stu-1"),
                )

        assert exc_info.value.status_code == 403
