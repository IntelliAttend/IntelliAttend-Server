"""Exam Branch (institution-defined role) authorization regressions.

Option B: resolved institution-level permissions are the authoritative
source. A tenant-defined ``exam_cell`` role must grant exactly its five
examination permissions, and the legacy ``users.role`` value (here ``admin``,
forced by the ``users.role`` CHECK constraint) must not leak administrator
authority into navigation, route groups, resources, sessions or websockets.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.core.authorization import AuthContext, require_any_permission
from app.core.rbac.permissions import Permission
from app.core.rbac.policies import ROLE_PERMISSIONS
from app.core.tenancy.access import resolve_access
from app.core.tenancy.entitlements import Module

TENANT = "tenant_a"
OTHER_TENANT = "tenant_b"

EXAM_PERMS = {
    Permission.EXAM_TEMPLATE_MANAGE.value,
    Permission.EXAM_PAPER_MANAGE.value,
    Permission.EXAM_PAPER_ASSIGN.value,
    Permission.EXAM_PAPER_REVIEW.value,
    Permission.EXAM_PAPER_CONTRIBUTE.value,
}
ALL_MODULES = frozenset(str(m) for m in Module)
ADMIN_PERMS = {p.value for p in ROLE_PERMISSIONS["admin"]}
FACULTY_PERMS = {p.value for p in ROLE_PERMISSIONS["faculty"]}


def _ctx(
    *,
    role: str = "admin",
    permissions: list[str] | set[str] | None = None,
    persona: str | None = None,
    institution_id: str = TENANT,
) -> AuthContext:
    return AuthContext(
        uid="u-1",
        user_id="u-1",
        email="u-1@test.local",
        name="u-1",
        role=role,
        institution_id=institution_id,
        permissions=sorted(permissions or []),
        persona=persona,
    )


async def _seed_exam_cell(session, *, user_id: str = "u-examcell") -> None:
    from app.models.institution_role import (
        InstitutionRole,
        InstitutionRolePermission,
        UserRole,
    )
    from app.models.user import User

    session.add(
        User(
            id=user_id,
            institution_id=TENANT,
            email=f"{user_id}@test.local",
            role="admin",  # legacy CHECK constraint value; NOT authority
            name=user_id,
            auth_status="active",
            is_active=True,
        )
    )
    session.add(
        InstitutionRole(
            institution_id=TENANT,
            role_key="exam_cell",
            name="Examination Branch",
            scope_class="institution",
            axis="academic",
            use_static_floor=False,
            is_system=True,
            rank=60,
            is_active=True,
        )
    )
    for permission in EXAM_PERMS:
        session.add(
            InstitutionRolePermission(
                institution_id=TENANT,
                role_key="exam_cell",
                permission=permission,
                allowed=True,
            )
        )
    session.add(
        UserRole(
            id="ur_examcell_test",
            user_id=user_id,
            institution_id=TENANT,
            role_key="exam_cell",
        )
    )
    await session.flush()


async def _resolve(session, user_id: str, role: str, institution_id: str = TENANT):
    return await resolve_access(
        user_id=user_id,
        role=role,
        institution_id=institution_id,
        modules=ALL_MODULES,
        session=session,
    )


# ── 1. exam_cell resolves only its five permissions ─────────────────────


async def test_exam_cell_resolves_only_its_five_permissions(session):
    await _seed_exam_cell(session)
    access = await _resolve(session, "u-examcell", "admin")
    assert {r.role_key for r in access.roles} == {"exam_cell"}
    assert access.permissions == EXAM_PERMS
    assert access.from_static_map is False


# ── 6/7. legacy roles keep their existing static permissions ────────────


async def test_faculty_static_permissions_unchanged(session):
    access = await _resolve(session, "u-fac", "faculty")
    assert access.permissions == FACULTY_PERMS


async def test_admin_static_permissions_unchanged(session):
    access = await _resolve(session, "u-admin", "admin")
    assert access.permissions == ADMIN_PERMS
    assert EXAM_PERMS <= access.permissions


# ── 8. /auth/permissions returns the resolved set ───────────────────────


async def test_auth_permissions_endpoint_returns_resolved_permissions(session):
    from app.api.v1.permissions import get_permissions

    await _seed_exam_cell(session)
    access = await _resolve(session, "u-examcell", "admin")
    ctx = _ctx(
        role="admin",
        permissions=access.permissions,
        persona="exam_cell",
    )
    body = await get_permissions(ctx=ctx)
    assert set(body["permissions"]) == EXAM_PERMS
    assert body["role"] == "admin"
    assert body["persona"] == "exam_cell"


# ── 2/9. admin route gate denies exam_cell regardless of org-unit header ─


async def test_admin_route_gate_denies_exam_cell_and_header_cannot_bypass():
    gate = require_any_permission(Permission.REPORT_VIEW, Permission.ROOM_VIEW)

    exam_ctx = _ctx(permissions=EXAM_PERMS)
    # The dependency never reads X-Org-Unit; a missing header cannot widen it.
    with pytest.raises(HTTPException) as exc:
        await gate(ctx=exam_ctx)
    assert exc.value.status_code == 403

    admin_ctx = _ctx(permissions=ADMIN_PERMS)
    assert await gate(ctx=admin_ctx) is admin_ctx


# ── 3. admin-only resource operations ───────────────────────────────────


def test_resource_admin_operations_are_permission_based():
    from app.modules.resources.router import _can_manage_resources

    exam_ctx = _ctx(permissions=EXAM_PERMS)
    admin_ctx = _ctx(permissions=ADMIN_PERMS)
    assert _can_manage_resources(exam_ctx) is False
    assert _can_manage_resources(admin_ctx) is True


# ── 5. session ownership override ───────────────────────────────────────


def test_session_ownership_override_is_permission_based():
    from app.api.v1.session import can_override_session_ownership

    exam_ctx = _ctx(permissions=EXAM_PERMS)
    admin_ctx = _ctx(permissions=ADMIN_PERMS)
    assert can_override_session_ownership(exam_ctx) is False
    assert can_override_session_ownership(admin_ctx) is True


# ── 4. administrator WebSocket rooms ────────────────────────────────────


def test_admin_websocket_room_is_permission_based():
    from app.api.v1.unified_ws import can_join_admin_rooms

    assert can_join_admin_rooms("admin", EXAM_PERMS) is False
    assert can_join_admin_rooms("admin", ADMIN_PERMS) is True


# ── 10. the assignment is tenant-scoped ─────────────────────────────────


async def test_exam_cell_assignment_does_not_cross_institutions(session):
    await _seed_exam_cell(session)
    other = await _resolve(session, "u-examcell", "watchman", institution_id=OTHER_TENANT)
    assert not (other.permissions & EXAM_PERMS)
