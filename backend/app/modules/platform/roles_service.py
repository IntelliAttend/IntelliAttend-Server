"""Super-admin-defined roles and scoped assignments.

Cloudflare's model is: policy = actor + resource scope + permission group; a
member's effective access is the union of their policies. We map that onto:

    institution_roles + institution_role_permissions  → permission group
    user_roles(scope_type, scope_id)                  → scoped policy
    scope_nodes / role_bundles                          → resource scope

Only the platform operator can define or assign these. Every change is audited
in platform_audit_events. Custom roles can opt out of the static permission
floor, so a role grants exactly what the operator defined — no hidden grants.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rbac.permissions import Permission
from app.core.rbac.scope_class import ScopeClass
from app.core.tenancy.context import tenant_scope
from app.core.tenancy.versioning import bump_entitlement_version
from app.models.institution_role import (
    InstitutionRole,
    InstitutionRolePermission,
    UserRole,
)
from app.models.user import User
from app.modules.platform.service import record_audit

KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_]{2,39}$")


def _validate_key(key: str) -> str:
    if not KEY_PATTERN.match(key or ""):
        raise HTTPException(status_code=400, detail={"error_code": "INVALID_ROLE_KEY"})
    return key


async def save_role_capabilities(
    session: AsyncSession, *, institution_id: str, role_key: str,
    capabilities: dict[str, bool], actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Set capability switches for one custom role. Only OFF narrows access."""
    from app.core.tenancy.capabilities import Capability
    from app.models.role_capability_override import RoleCapabilityOverride

    for code, allowed in capabilities.items():
        try:
            Capability(code)
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail={"error_code": "UNKNOWN_CAPABILITY", "capability": code}
            ) from exc
        if not isinstance(allowed, bool):
            raise HTTPException(status_code=400, detail={"error_code": "INVALID_SWITCH"})

    with tenant_scope(institution_id, role="super_admin", status="platform"):
        existing = (
            await session.execute(
                select(RoleCapabilityOverride).where(
                    RoleCapabilityOverride.institution_id == institution_id,
                    RoleCapabilityOverride.role_key == role_key,
                )
            )
        ).scalars().all()
        for row in existing:
            await session.delete(row)
        for code, allowed in capabilities.items():
            session.add(RoleCapabilityOverride(
                institution_id=institution_id, role_key=role_key,
                capability=code, allowed=allowed, updated_by=actor_id,
            ))
        await record_audit(
            session, actor_id=actor_id, actor_email=actor_email,
            institution_id=institution_id, action="ROLE_CAPABILITIES_SAVED",
            detail={"role_key": role_key, "switches": capabilities},
        )
        await bump_entitlement_version(session, institution_id)
        await session.commit()
    return {"role_key": role_key, "saved": True}


async def list_roles(session: AsyncSession, institution_id: str) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(InstitutionRole)
            .where(InstitutionRole.institution_id == institution_id)
            .order_by(InstitutionRole.rank.desc(), InstitutionRole.role_key)
        )
    ).scalars().all()
    grants = (
        await session.execute(
            select(InstitutionRolePermission).where(
                InstitutionRolePermission.institution_id == institution_id
            )
        )
    ).scalars().all()
    by_role: dict[str, dict[str, bool]] = {}
    for grant in grants:
        by_role.setdefault(grant.role_key, {})[grant.permission] = bool(grant.allowed)

    from app.models.role_capability_override import RoleCapabilityOverride

    cap_rows = (
        await session.execute(
            select(RoleCapabilityOverride).where(
                RoleCapabilityOverride.institution_id == institution_id
            )
        )
    ).scalars().all()
    caps_by_role: dict[str, dict[str, bool]] = {}
    for row in cap_rows:
        caps_by_role.setdefault(row.role_key, {})[row.capability] = bool(row.allowed)

    assignments = (
        await session.execute(
            select(UserRole).where(UserRole.institution_id == institution_id)
        )
    ).scalars().all()
    holders: dict[str, int] = {}
    for assignment in assignments:
        holders[assignment.role_key] = holders.get(assignment.role_key, 0) + 1

    return [
        {
            "role_key": r.role_key,
            "name": r.name,
            "description": r.description,
            "axis": r.axis,
            "scope_class": r.scope_class,
            "rank": r.rank,
            "is_system": bool(r.is_system),
            "is_active": bool(r.is_active),
            "use_static_floor": bool(r.use_static_floor),
            "permissions": by_role.get(r.role_key, {}),
            "capabilities": caps_by_role.get(r.role_key, {}),
            "holders": holders.get(r.role_key, 0),
        }
        for r in rows
    ]


async def save_role(
    session: AsyncSession, *, institution_id: str, role_key: str,
    name: str, description: str | None, axis: str | None,
    scope_class: str, rank: int, use_static_floor: bool,
    permissions: dict[str, bool], actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Create or update one role definition and replace its permission set."""
    _validate_key(role_key)
    if not name or not name.strip():
        raise HTTPException(status_code=400, detail={"error_code": "NAME_REQUIRED"})
    try:
        ScopeClass(scope_class)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error_code": "INVALID_SCOPE_CLASS"}) from exc
    if axis is not None and not re.match(r"^[a-z_]{2,40}$", str(axis)):
        raise HTTPException(status_code=400, detail={"error_code": "INVALID_AXIS"})
    for code, allowed in permissions.items():
        try:
            Permission(code)
        except ValueError as exc:
            raise HTTPException(
                status_code=400, detail={"error_code": "UNKNOWN_PERMISSION", "permission": code}
            ) from exc
        if not isinstance(allowed, bool):
            raise HTTPException(status_code=400, detail={"error_code": "INVALID_GRANT"})

    with tenant_scope(institution_id, role="super_admin", status="platform"):
        row = await session.get(InstitutionRole, (institution_id, role_key))
        if row is None:
            row = InstitutionRole(
                institution_id=institution_id, role_key=role_key,
                created_by=actor_id,
            )
            session.add(row)
        row.name = name.strip()
        row.description = description
        row.axis = axis
        row.scope_class = scope_class
        row.rank = int(rank)
        row.use_static_floor = bool(use_static_floor)
        row.updated_by = actor_id
        row.updated_at = datetime.now(UTC)

        existing = (
            await session.execute(
                select(InstitutionRolePermission).where(
                    InstitutionRolePermission.institution_id == institution_id,
                    InstitutionRolePermission.role_key == role_key,
                )
            )
        ).scalars().all()
        for grant in existing:
            await session.delete(grant)
        for code, allowed in permissions.items():
            session.add(InstitutionRolePermission(
                institution_id=institution_id, role_key=role_key,
                permission=code, allowed=bool(allowed), updated_by=actor_id,
            ))

        await record_audit(
            session, actor_id=actor_id, actor_email=actor_email,
            institution_id=institution_id, action="ROLE_DEFINITION_SAVED",
            detail={
                "role_key": role_key, "axis": axis, "scope_class": scope_class,
                "use_static_floor": bool(use_static_floor),
                "grants": len(permissions),
            },
        )
        await bump_entitlement_version(session, institution_id)
        await session.commit()
    return {"role_key": role_key, "saved": True}


async def delete_role(
    session: AsyncSession, *, institution_id: str, role_key: str,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    with tenant_scope(institution_id, role="super_admin", status="platform"):
        row = await session.get(InstitutionRole, (institution_id, role_key))
        if row is None:
            raise HTTPException(status_code=404, detail={"error_code": "ROLE_NOT_FOUND"})
        if row.is_system:
            raise HTTPException(status_code=409, detail={"error_code": "SYSTEM_ROLE_LOCKED"})
        holders = (
            await session.execute(
                select(UserRole.id).where(
                    UserRole.institution_id == institution_id,
                    UserRole.role_key == role_key,
                )
            )
        ).scalars().first()
        if holders:
            raise HTTPException(status_code=409, detail={"error_code": "ROLE_HAS_HOLDERS"})
        await session.delete(row)
        await record_audit(
            session, actor_id=actor_id, actor_email=actor_email,
            institution_id=institution_id, action="ROLE_DEFINITION_DELETED",
            detail={"role_key": role_key},
        )
        await bump_entitlement_version(session, institution_id)
        await session.commit()
    return {"role_key": role_key, "deleted": True}


async def assign_role(
    session: AsyncSession, *, institution_id: str, user_id: str, role_key: str,
    scope_type: str | None, scope_id: str | None,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    if scope_type is not None and scope_type not in {
        "department", "section", "program", "campus"
    }:
        raise HTTPException(status_code=400, detail={"error_code": "INVALID_SCOPE_TYPE"})
    with tenant_scope(institution_id, role="super_admin", status="platform"):
        role = await session.get(InstitutionRole, (institution_id, role_key))
        if role is None or not role.is_active:
            raise HTTPException(status_code=404, detail={"error_code": "ROLE_NOT_FOUND"})
        user = await session.get(User, user_id)
        if user is None or user.institution_id != institution_id:
            raise HTTPException(status_code=404, detail={"error_code": "USER_NOT_FOUND"})
        row = (
            await session.execute(
                select(UserRole).where(
                    UserRole.institution_id == institution_id,
                    UserRole.user_id == user_id,
                    UserRole.role_key == role_key,
                    UserRole.scope_type.is_(scope_type) if scope_type is None else UserRole.scope_type == scope_type,
                    UserRole.scope_id.is_(scope_id) if scope_id is None else UserRole.scope_id == scope_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            row = UserRole(
                id=f"ur_{__import__('uuid').uuid4().hex[:20]}",
                institution_id=institution_id, user_id=user_id, role_key=role_key,
                scope_type=scope_type, scope_id=scope_id, granted_by=actor_id,
            )
            session.add(row)
        await record_audit(
            session, actor_id=actor_id, actor_email=actor_email,
            institution_id=institution_id, action="ROLE_ASSIGNED",
            detail={"user_id": user_id, "role_key": role_key,
                    "scope_type": scope_type, "scope_id": scope_id},
        )
        await bump_entitlement_version(session, institution_id)
        await session.commit()
    return {"user_id": user_id, "role_key": role_key, "assigned": True}


async def unassign_role(
    session: AsyncSession, *, institution_id: str, user_id: str, role_key: str,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    with tenant_scope(institution_id, role="super_admin", status="platform"):
        rows = (
            await session.execute(
                select(UserRole).where(
                    UserRole.institution_id == institution_id,
                    UserRole.user_id == user_id,
                    UserRole.role_key == role_key,
                )
            )
        ).scalars().all()
        if not rows:
            raise HTTPException(status_code=404, detail={"error_code": "ASSIGNMENT_NOT_FOUND"})
        for row in rows:
            await session.delete(row)
        user = await session.get(User, user_id)
        if user is not None:
            user.permission_revoked_at = datetime.now(UTC)
        await record_audit(
            session, actor_id=actor_id, actor_email=actor_email,
            institution_id=institution_id, action="ROLE_UNASSIGNED",
            detail={"user_id": user_id, "role_key": role_key},
        )
        await bump_entitlement_version(session, institution_id)
        await session.commit()
    return {"user_id": user_id, "role_key": role_key, "revoked": True}


async def effective_access(
    session: AsyncSession, *, institution_id: str, user_id: str
) -> dict[str, Any]:
    """Show exactly what one person may do — the operator's verification view."""
    from app.core.tenancy.access import resolve_access

    user = await session.get(User, user_id)
    if user is None or user.institution_id != institution_id:
        raise HTTPException(status_code=404, detail={"error_code": "USER_NOT_FOUND"})
    with tenant_scope(institution_id, role="super_admin", status="platform"):
        from app.core.tenancy.context import get_tenant_context, set_tenant_context

        previous = get_tenant_context()
        modules = frozenset()
        from app.models.institution_module import InstitutionModule

        rows = (
            await session.execute(
                select(
                    InstitutionModule.module_code,
                    InstitutionModule.enabled,
                    InstitutionModule.expires_at,
                ).where(InstitutionModule.institution_id == institution_id)
            )
        ).all()
        from app.core.tenancy.entitlements import effective_modules

        modules = effective_modules([(c, bool(e), x) for c, e, x in rows], now=datetime.now(UTC))
        access = await resolve_access(
            user_id=user_id, role=user.role, institution_id=institution_id,
            modules=frozenset(str(m) for m in modules), session=session,
        )
        if previous is not None:
            set_tenant_context(previous)

    return {
        "user_id": user_id,
        "email": user.email,
        "roles": [
            {
                "role_key": r.role_key, "scope_class": r.scope_class,
                "scope_type": r.scope_type, "scope_id": r.scope_id,
            }
            for r in access.roles
        ],
        "axis": (access.evidence.get("axes") or [None])[0],
        "scope_class": access.roles[0].scope_class if access.roles else None,
        "permissions": sorted(access.permissions),
        "evidence": access.evidence,
    }
