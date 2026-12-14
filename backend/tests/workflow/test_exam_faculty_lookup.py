"""Exam Branch faculty lookup for the assignment picker.

The shared ``/api/v2/admin/faculties`` route is gated by
``report:view``/``room:view``, which the tenant-defined ``exam_cell`` role does
not hold (and must not be granted). The examination module exposes its own
tenant-scoped lookup behind a branch permission instead. These tests pin:

  * the lookup is institution-scoped and returns only active faculty;
  * search / department filters work;
  * the endpoint is reachable with a branch permission and denied without one.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

import pytest
from fastapi import HTTPException

from app.core.authorization import AuthContext
from app.core.rbac.permissions import Permission
from app.models.department import Department
from app.models.faculty_profile import FacultyProfile
from app.models.institution import Institution
from app.models.user import User
from app.modules.exam_management.permissions import BRANCH_PERMISSIONS
from app.modules.exam_management.router import list_assignable_faculty
from app.modules.faculties import service as faculty_service

TENANT = "tenant_a"
OTHER = "tenant_b"

ALL_BRANCH = [
    Permission.EXAM_TEMPLATE_MANAGE,
    Permission.EXAM_PAPER_MANAGE,
    Permission.EXAM_PAPER_ASSIGN,
    Permission.EXAM_PAPER_REVIEW,
]


def branch_ctx(permissions: list[Permission] | None = None) -> AuthContext:
    return AuthContext(
        uid="u-branch",
        user_id="u-branch",
        email="branch@example.com",
        name="branch",
        role="admin",
        institution_id=TENANT,
        permissions=[p.value for p in (permissions if permissions is not None else ALL_BRANCH)],
    )


def faculty_ctx() -> AuthContext:
    return AuthContext(
        uid="u-fac",
        user_id="u-fac",
        email="fac@example.com",
        name="fac",
        role="faculty",
        institution_id=TENANT,
        permissions=[Permission.EXAM_PAPER_CONTRIBUTE.value],
    )


def _same_session_factory(session):
    @asynccontextmanager
    async def _ctx():
        yield session

    def _factory():
        return _ctx

    return _factory


async def _seed(session) -> None:
    session.add(
        Institution(id=OTHER, name="Other", slug="other", domain="other.edu", status="active")
    )
    session.add(Department(id="dept_cse", institution_id=TENANT, name="CSE", code="CSE"))
    session.add(Department(id="dept_ece", institution_id=TENANT, name="ECE", code="ECE"))

    def _faculty(uid: str, name: str, *, dept: str, emp: str, institution: str = TENANT, active: bool = True):
        return (
            User(
                id=uid,
                institution_id=institution,
                email=f"{uid}@{institution}.edu",
                name=name,
                role="faculty",
                auth_status="active" if active else "disabled",
                is_active=active,
            ),
            FacultyProfile(
                institution_id=institution,
                user_id=uid,
                employee_id=emp,
                department_id=dept,
                designation="Assistant Professor",
            ),
        )

    for user, profile in (
        _faculty("fac-alice", "Alice CSE", dept="dept_cse", emp="EMP-ALICE"),
        _faculty("fac-bob", "Bob ECE", dept="dept_ece", emp="EMP-BOB"),
        _faculty("fac-carol", "Carol Gone", dept="dept_cse", emp="EMP-CAROL", active=False),
        _faculty("fac-other", "Other Tenant", dept="dept_cse", emp="EMP-OTHER", institution=OTHER),
    ):
        session.add(user)
        session.add(profile)
    await session.flush()


async def test_lookup_is_institution_scoped_and_active_only(session, monkeypatch):
    await _seed(session)
    monkeypatch.setattr(
        faculty_service, "get_session_factory", _same_session_factory(session)
    )

    rows = await faculty_service.FacultyService.list_faculties()
    ids = {row["id"] for row in rows}

    assert ids == {"fac-alice", "fac-bob"}
    assert "fac-carol" not in ids, "an inactive faculty member must not be selectable"
    assert "fac-other" not in ids, "another institution's faculty must never appear"


async def test_lookup_search_and_department_filters(session, monkeypatch):
    await _seed(session)
    monkeypatch.setattr(
        faculty_service, "get_session_factory", _same_session_factory(session)
    )

    by_name = await faculty_service.FacultyService.list_faculties(search="alice")
    assert [row["id"] for row in by_name] == ["fac-alice"]

    by_employee = await faculty_service.FacultyService.list_faculties(search="EMP-BOB")
    assert [row["id"] for row in by_employee] == ["fac-bob"]

    by_dept = await faculty_service.FacultyService.list_faculties(department_id="dept_ece")
    assert [row["id"] for row in by_dept] == ["fac-bob"]


async def test_endpoint_delegates_filters_and_returns_rows(monkeypatch):
    captured: dict = {}
    canned = [{"id": "fac-alice", "name": "Alice", "email": "a@x.com"}]

    async def _fake(*, limit, search, department_id):
        captured.update(limit=limit, search=search, department_id=department_id)
        return canned

    monkeypatch.setattr(
        "app.modules.exam_management.router.FacultyService.list_faculties", _fake
    )

    result = await list_assignable_faculty(
        search="ali", department_id="dept_cse", limit=25, ctx=branch_ctx()
    )
    assert result == canned
    assert captured == {"limit": 25, "search": "ali", "department_id": "dept_cse"}


async def test_endpoint_branch_permission_is_required():
    from app.modules.exam_management.permissions import require_any

    dependency = require_any(*BRANCH_PERMISSIONS)

    assert await dependency(ctx=branch_ctx()) is not None

    with pytest.raises(HTTPException) as exc:
        await dependency(ctx=faculty_ctx())
    assert exc.value.status_code == 403
