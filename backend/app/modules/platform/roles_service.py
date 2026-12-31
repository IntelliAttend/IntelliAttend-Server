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

# Anti-lockout floor: these permissions can never be removed from the
# top tenant admin role, regardless of use_static_floor.
ADMIN_ANTI_LOCKOUT_PERMISSIONS = frozenset({
    "role:manage", "access:assign", "user:manage",
})

# Tenant-visible audit event allowlist.
TENANT_AUDIT_ALLOWLIST = frozenset({
    "ROLE_DEFINITION_SAVED", "ROLE_DEFINITION_DELETED",
    "ROLE_CAPABILITIES_SAVED", "ROLE_ASSIGNED", "ROLE_UNASSIGNED",
    "ROLE_CLONED", "ROLE_RESET_TO_DEFAULT",
    "STAFF_PROVISIONED", "STAFF_REVOKED", "STAFF_PASSWORD_RESET",
    "STAFF_INVITED", "STAFF_INVITATION_REVOKED", "STAFF_INVITATION_ACCEPTED",
    "USER_CAMPUS_UPDATED",
    # Legacy aliases for backward compat
    "ROLE_CREATED", "ROLE_UPDATED", "ROLE_DELETED",
    "ROLE_PERMISSIONS_CHANGED", "ROLE_CAPABILITIES_CHANGED",
    "USER_ROLE_ASSIGNED", "USER_ROLE_REVOKED",
})


def _validate_key(key: str) -> str:
    if not KEY_PATTERN.match(key or ""):
        raise HTTPException(status_code=400, detail={"error_code": "INVALID_ROLE_KEY"})
    return key


async def _resolve_actor_context(
    session: AsyncSession, institution_id: str, actor_id: str
) -> tuple[frozenset[str], int, str | None]:
    """Resolve the actor's effective permissions, max rank, and scope.

    Returns (permissions, max_rank, scope_type). For super_admin (platform),
    returns all permissions and rank 100.
    """
    from app.core.tenancy.access import _resolve_access_core
    from app.core.tenancy.context import get_tenant_context

    # Platform super_admin bypass
    ctx = get_tenant_context()
    if ctx is None or (getattr(ctx, "role", None) == "super_admin" and not getattr(ctx, "institution_id", None)):
        return frozenset(p.value for p in Permission if p.value != "platform"), 100, None

    # Resolve from institution roles
    from app.core.tenancy.access import _load_assignments, _load_role_definitions

    assignments = await _load_assignments(session, actor_id, institution_id)
    if not assignments:
        # No custom roles — fall back to static map
        from app.core.rbac.policies import get_role_permissions
        from app.models.user import User
        user = await session.get(User, actor_id)
        if user is None:
            from app.core.tenancy.context import get_tenant_context as _get_tc
            _tc = _get_tc()
            if _tc is None or getattr(_tc, "role", None) == "super_admin":
                from app.core.rbac.permissions import Permission as _Permission
                return frozenset(p.value for p in _Permission if p.value != "platform"), 100, None
            raise HTTPException(status_code=403, detail={"error_code": "ACTOR_NOT_FOUND"})
        perms = {p.value for p in get_role_permissions(user.role)}
        return frozenset(perms), 50, None

    definitions = await _load_role_definitions(session, institution_id, {a.role_key for a in assignments})
    if not definitions:
        from app.core.rbac.policies import get_role_permissions
        from app.models.user import User
        user = await session.get(User, actor_id)
        if user is None:
            from app.core.tenancy.context import get_tenant_context as _get_tc
            _tc = _get_tc()
            if _tc is None or getattr(_tc, "role", None) == "super_admin":
                from app.core.rbac.permissions import Permission as _Permission
                return frozenset(p.value for p in _Permission if p.value != "platform"), 100, None
            raise HTTPException(status_code=403, detail={"error_code": "ACTOR_NOT_FOUND"})
        perms = {p.value for p in get_role_permissions(user.role)}
        return frozenset(perms), 50, None

    granted: set[str] = set()
    max_rank = 0
    scope_type = None
    for assignment in assignments:
        definition = definitions.get(assignment.role_key)
        if definition is None:
            continue
        if definition.get("rank", 0) > max_rank:
            max_rank = definition.get("rank", 0)
        if scope_type is None or definition["scope_class"] == "institution":
            scope_type = definition["scope_class"]
        for permission, allowed in definition["permissions"].items():
            if allowed:
                granted.add(permission)

    # Apply user overrides
    from app.models.institution_role import UserCapabilityOverride
    overrides = (
        await session.execute(
            select(UserCapabilityOverride).where(
                UserCapabilityOverride.institution_id == institution_id,
                UserCapabilityOverride.user_id == actor_id,
            )
        )
    ).scalars().all()
    for o in overrides:
        if o.allowed:
            granted.add(o.permission)
        else:
            granted.discard(o.permission)

    if max_rank == 0:
        max_rank = 50  # default for non-system roles
    return frozenset(granted), max_rank, scope_type


def _check_anti_escalation(
    actor_perms: frozenset[str],
    actor_max_rank: int,
    actor_scope: str | None,
    granted_permissions: dict[str, bool],
    target_rank: int,
    target_scope_class: str,
) -> None:
    """Two-Door Anti-Escalation: permission subset + scope subset + rank ceiling."""
    granted_set = {code for code, allowed in granted_permissions.items() if allowed}
    if not granted_set.issubset(actor_perms):
        raise HTTPException(
            status_code=403,
            detail={"error_code": "INSUFFICIENT_PRIVILEGES", "message": "Cannot grant permissions you do not hold"},
        )
    # Scope subset: target scope must be within actor's scope
    SCOPE_HIERARCHY = {"self": 0, "class": 1, "department": 2, "program": 2, "campus": 3, "institution": 4, "platform": 5}
    actor_scope_level = SCOPE_HIERARCHY.get(actor_scope or "institution", 4)
    target_scope_level = SCOPE_HIERARCHY.get(target_scope_class, 4)
    if target_scope_level > actor_scope_level:
        raise HTTPException(
            status_code=403,
            detail={"error_code": "SCOPE_ESCALATION", "message": "Cannot grant a wider scope than your own"},
        )
    if target_rank > actor_max_rank:
        raise HTTPException(
            status_code=400,
            detail={"error_code": "INVALID_RANK", "message": "Cannot create a role above your own rank"},
        )


async def _check_last_admin_lockout(
    session: AsyncSession, institution_id: str, role_key: str | None = None
) -> None:
    """Block any action that would leave < 1 active admin (role:manage + access:assign + user:manage)."""
    from app.models.institution_role import InstitutionRole, InstitutionRolePermission, UserRole

    # Lock relevant rows
    admin_roles = (
        await session.execute(
            select(InstitutionRole.role_key).where(
                InstitutionRole.institution_id == institution_id,
                InstitutionRole.is_active.is_(True),
            ).order_by(InstitutionRole.role_key).with_for_update()
        )
    ).scalars().all()

    # Find roles that grant all three anti-lockout permissions
    qualifying_roles = set()
    for rk in admin_roles:
        grants = (
            await session.execute(
                select(InstitutionRolePermission.permission).where(
                    InstitutionRolePermission.institution_id == institution_id,
                    InstitutionRolePermission.role_key == rk,
                    InstitutionRolePermission.allowed.is_(True),
                )
            )
        ).scalars().all()
        grant_set = set(grants)
        if ADMIN_ANTI_LOCKOUT_PERMISSIONS.issubset(grant_set):
            qualifying_roles.add(rk)

    if not qualifying_roles:
        # No qualifying roles exist — shouldn't happen, but don't block
        return

    # Count active, non-expired users holding at least one qualifying role
    from datetime import UTC, datetime
    holders = (
        await session.execute(
            select(UserRole.user_id).where(
                UserRole.institution_id == institution_id,
                UserRole.role_key.in_(qualifying_roles),
                UserRole.expires_at.is_(None),
            ).order_by(UserRole.id).with_for_update()
        )
    ).scalars().all()

    # Filter to active users
    from app.models.user import User
    active_holders = 0
    for uid in holders:
        user = await session.get(User, uid)
        if user is not None and user.is_active:
            active_holders += 1

    if active_holders <= 1 and role_key is not None and role_key in qualifying_roles:
        raise HTTPException(
            status_code=409,
            detail={"error_code": "LAST_ADMIN_LOCKOUT", "message": "Cannot remove the last admin"},
        )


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

    # Anti-escalation for capability overrides
    actor_perms, actor_max_rank, actor_scope = await _resolve_actor_context(
        session, institution_id, actor_id
    )
    # Capability overrides only narrow (OFF) or widen (ON) within actor's capabilities
    for code, allowed in capabilities.items():
        if allowed is True and code not in actor_perms:
            raise HTTPException(
                status_code=403,
                detail={"error_code": "INSUFFICIENT_PRIVILEGES", "message": f"Cannot grant capability you don't hold: {code}"},
            )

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
    from datetime import UTC, datetime

    from app.core.tenancy.access import module_ceiling
    from app.core.tenancy.entitlements import effective_modules
    from app.models.institution_module import InstitutionModule

    module_rows = (
        await session.execute(
            select(
                InstitutionModule.module_code,
                InstitutionModule.enabled,
                InstitutionModule.expires_at,
            ).where(InstitutionModule.institution_id == institution_id)
        )
    ).all()
    modules = effective_modules(module_rows, now=datetime.now(UTC))
    ceiling = module_ceiling(frozenset(str(m) for m in modules))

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
            "permissions": {k: v for k, v in by_role.get(r.role_key, {}).items() if k in ceiling},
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

    # Module ceiling: cannot grant permissions from disabled modules.
    from datetime import UTC, datetime

    from app.core.tenancy.access import module_ceiling
    from app.core.tenancy.entitlements import effective_modules
    from app.models.institution_module import InstitutionModule

    module_rows = (
        await session.execute(
            select(
                InstitutionModule.module_code,
                InstitutionModule.enabled,
                InstitutionModule.expires_at,
            ).where(InstitutionModule.institution_id == institution_id)
        )
    ).all()
    modules = effective_modules(module_rows, now=datetime.now(UTC))
    ceiling = module_ceiling(frozenset(str(m) for m in modules))
    for code, allowed in permissions.items():
        if allowed and code not in ceiling:
            raise HTTPException(status_code=403, detail={"error_code": "MODULE_NOT_ENABLED"})

    # Resolve actor context for anti-escalation (platform super_admin bypasses)
    actor_perms, actor_max_rank, actor_scope = await _resolve_actor_context(
        session, institution_id, actor_id
    )

    # Anti-Escalation: check granted permissions are subset of actor's
    _check_anti_escalation(
        actor_perms=actor_perms,
        actor_max_rank=actor_max_rank,
        actor_scope=actor_scope,
        granted_permissions=permissions,
        target_rank=rank,
        target_scope_class=scope_class,
    )

    # Last-admin lockout: if removing role:manage/access:assign/user:manage, check
    # Last-admin lockout: if this role currently grants anti-lockout perms
    # and the new permission set removes them, check before proceeding.
    existing_role = await session.get(InstitutionRole, (institution_id, role_key))
    if existing_role is not None:
        existing_grants = {
            r.permission: r.allowed
            for r in (await session.execute(
                select(InstitutionRolePermission).where(
                    InstitutionRolePermission.institution_id == institution_id,
                    InstitutionRolePermission.role_key == role_key,
                )
            )).scalars().all()
        }
        currently_has_lockout = ADMIN_ANTI_LOCKOUT_PERMISSIONS & {p for p, a in existing_grants.items() if a}
        new_has_lockout = ADMIN_ANTI_LOCKOUT_PERMISSIONS & {p for p, a in permissions.items() if a}
        if currently_has_lockout and not new_has_lockout:
            await _check_last_admin_lockout(session, institution_id, role_key)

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

        # Anti-escalation: actor must hold all permissions of the role
        actor_perms, actor_max_rank, actor_scope = await _resolve_actor_context(
            session, institution_id, actor_id
        )
        role_perms = {
            r.permission: r.allowed
            for r in (await session.execute(
                select(InstitutionRolePermission).where(
                    InstitutionRolePermission.institution_id == institution_id,
                    InstitutionRolePermission.role_key == role_key,
                )
            )).scalars().all()
        }
        _check_anti_escalation(
            actor_perms=actor_perms,
            actor_max_rank=actor_max_rank,
            actor_scope=actor_scope,
            granted_permissions=role_perms,
            target_rank=row.rank,
            target_scope_class=row.scope_class,
        )

        # Last-admin lockout
        await _check_last_admin_lockout(session, institution_id, role_key)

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
        "department", "section", "program", "campus", "hostel", "stock_location"
    }:
        raise HTTPException(status_code=400, detail={"error_code": "INVALID_SCOPE_TYPE"})
    with tenant_scope(institution_id, role="super_admin", status="platform"):
        role = await session.get(InstitutionRole, (institution_id, role_key))
        if role is None or not role.is_active:
            raise HTTPException(status_code=404, detail={"error_code": "ROLE_NOT_FOUND"})
        user = await session.get(User, user_id)
        if user is None or user.institution_id != institution_id:
            raise HTTPException(status_code=404, detail={"error_code": "USER_NOT_FOUND"})

        # Anti-escalation
        actor_perms, actor_max_rank, actor_scope = await _resolve_actor_context(
            session, institution_id, actor_id
        )
        role_perms = {
            r.permission: r.allowed
            for r in (await session.execute(
                select(InstitutionRolePermission).where(
                    InstitutionRolePermission.institution_id == institution_id,
                    InstitutionRolePermission.role_key == role_key,
                )
            )).scalars().all()
        }
        _check_anti_escalation(
            actor_perms=actor_perms,
            actor_max_rank=actor_max_rank,
            actor_scope=actor_scope,
            granted_permissions=role_perms,
            target_rank=role.rank,
            target_scope_class=role.scope_class,
        )

        # Scope-bleed guardrail: single-scope homogeneity
        existing_roles = (
            await session.execute(
                select(UserRole.role_key).where(
                    UserRole.institution_id == institution_id,
                    UserRole.user_id == user_id,
                )
            )
        ).scalars().all()
        if existing_roles:
            from app.core.tenancy.access import _load_role_definitions
            existing_defs = await _load_role_definitions(
                session, institution_id, set(existing_roles)
            )
            for rk in existing_roles:
                ed = existing_defs.get(rk)
                if ed is None:
                    continue
                existing_scope_level = {"self": 0, "class": 1, "department": 2, "program": 2, "campus": 3, "institution": 4, "platform": 5}.get(ed["scope_class"], 4)
                new_scope_level = {"self": 0, "class": 1, "department": 2, "program": 2, "campus": 3, "institution": 4, "platform": 5}.get(role.scope_class, 4)
                if (existing_scope_level == 4 and new_scope_level < 4) or (new_scope_level == 4 and existing_scope_level < 4):
                    raise HTTPException(
                        status_code=403,
                        detail={"error_code": "SCOPE_VIOLATION", "message": "Cannot mix institution-scoped and narrower-scoped roles on the same user"},
                    )

        # Last-admin lockout (if deactivating an existing assignment)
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
    return {"id": row.id, "user_id": user_id, "role_key": role_key, "assigned": True}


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
