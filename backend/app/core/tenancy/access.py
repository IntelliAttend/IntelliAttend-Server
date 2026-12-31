"""Resolve what a person may actually do, in this campus, right now.

One place answers it. Everything else asks this module.

The answer is a function of four things:

  1. **the roles the person holds here** — from ``user_roles``, each with
     its own scope, so a dean of computer science and a lecturer in
     electronics are two assignments, not two roles;
  2. **what each role grants** — from ``institution_role_permissions``,
     which the institution owns;
  3. **the campus's module ceiling** — a permission whose module the
     institution did not buy cannot be granted, whoever holds the role;
  4. **the person's own exceptions** — from
     ``user_capability_overrides``, which can withhold always and grant
     only within the ceiling.

Order matters, and it is the order the platform has always used:

    role grants  ∩  module ceiling  ∪  per-person grants
    −  per-person withholds  −  role withholds

A withhold always applies. A grant never exceeds the ceiling. That is the
whole rule, and it is the same rule the capability templates used — with
the "office" module bug fixed and the persona list widened from a fixed
nine to whatever the institution defines.

The migration path
------------------
An institution that has never defined a role keeps today's behaviour: the
resolver falls back to the platform's static role map, and the role
configuration screen offers to adopt the new model. Adoption is per
institution and reversible.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rbac.permissions import PERMISSION_MODULE, Permission
from app.core.rbac.scope_class import ScopeClass
from app.core.tenancy.capabilities import CAPABILITY_PERMISSION, Capability, persona_for_role
from app.core.tenancy.expiry import is_expired

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PermissionScope:
    """A permission's reach: (scope_type, scope_id). institution/None = all."""

    scope_type: str
    scope_id: str | None = None


@dataclass(frozen=True)
class RoleAssignment:
    """A person holds a role, over a scope."""

    role_key: str
    scope_class: str
    scope_type: str | None = None
    scope_id: str | None = None
    expires_at: datetime | None = None

    @property
    def is_expired(self) -> bool:
        return is_expired(self.expires_at)


@dataclass(frozen=True)
class EffectiveAccess:
    """What one person may do, and how far it reaches."""

    roles: tuple[RoleAssignment, ...] = ()
    permissions: frozenset[str] = frozenset()
    permission_scopes: dict[str, frozenset[PermissionScope]] = field(default_factory=dict)
    #: True when the access came from the platform's static map rather than
    #: the institution's own role configuration.
    from_static_map: bool = False
    evidence: dict[str, Any] = field(default_factory=dict)

    def has(self, permission: Permission | str) -> bool:
        value = permission.value if isinstance(permission, Permission) else permission
        return value in self.permissions

    def has_permission_for_scope(self, permission: Permission | str, target_scope: PermissionScope | None = None) -> bool:
        value = permission.value if isinstance(permission, Permission) else permission
        scopes = self.permission_scopes.get(value, frozenset())
        if PermissionScope("institution", None) in scopes:
            return True
        if target_scope is None:
            return bool(scopes)
        return target_scope in scopes

    def allowed_campus_ids_for(self, permission: Permission | str) -> set[str] | None:
        value = permission.value if isinstance(permission, Permission) else permission
        scopes = self.permission_scopes.get(value, frozenset())
        if PermissionScope("institution", None) in scopes:
            return None
        ids: set[str] = set()
        for scope in scopes:
            if scope.scope_type == "campus" and scope.scope_id:
                ids.add(scope.scope_id)
        return ids

    @property
    def role_keys(self) -> tuple[str, ...]:
        return tuple(a.role_key for a in self.roles)


def module_ceiling(modules: frozenset[str]) -> frozenset[str]:
    """The permissions a campus may grant at all.

    A permission whose module the institution did not buy is outside the
    ceiling, so no role and no person can hold it. Buying the module is
    what makes the permission reachable.
    """
    bought = {str(m) for m in modules}
    return frozenset(
        permission.value
        for permission, module in PERMISSION_MODULE.items()
        if module in bought
    )


def scope_class_for_role(role: str) -> str:
    """The platform's default reach for a role, from the system catalogue."""
    from app.core.rbac.system_roles import SYSTEM_ROLES

    if role == "super_admin":
        return "platform"
    for definition in SYSTEM_ROLES:
        if definition.key == role:
            return definition.scope_class.value
    return "institution"


async def _load_assignments(
    session: AsyncSession, user_id: str, institution_id: str
) -> list[RoleAssignment]:
    """The person's live role assignments in this campus."""
    from app.models.institution_role import UserRole
    from app.models.institution_user_group import (
        InstitutionUserGroupMember,
        InstitutionUserGroupRole,
    )

    rows = (
        await session.execute(
            select(UserRole).where(
                UserRole.user_id == user_id,
                UserRole.institution_id == institution_id,
            )
        )
    ).scalars().all()
    # Group membership is another policy: the effective access is the union of
    # direct assignments and assignments inherited from active groups.
    group_ids = (
        await session.execute(
            select(InstitutionUserGroupMember.group_id).where(
                InstitutionUserGroupMember.institution_id == institution_id,
                InstitutionUserGroupMember.user_id == user_id,
            )
        )
    ).scalars().all()
    group_roles: list[Any] = []
    if group_ids:
        group_roles = (
            await session.execute(
                select(InstitutionUserGroupRole).where(
                    InstitutionUserGroupRole.institution_id == institution_id,
                    InstitutionUserGroupRole.group_id.in_(set(group_ids)),
                )
            )
        ).scalars().all()
    now = datetime.now(UTC)
    out: list[RoleAssignment] = []
    for row in list(rows) + list(group_roles):
        expires_at = getattr(row, "expires_at", None)
        if is_expired(expires_at, now=now):
            continue
        out.append(
            RoleAssignment(
                role_key=row.role_key,
                scope_class=scope_class_for_role(row.role_key),
                scope_type=row.scope_type,
                scope_id=row.scope_id,
                expires_at=expires_at,
            )
        )
    return out


async def _load_role_definitions(
    session: AsyncSession, institution_id: str, role_keys: set[str]
) -> dict[str, dict[str, Any]]:
    """{role_key: definition} — scope, axis, static-floor flag and grants."""
    from app.models.institution_role import InstitutionRole, InstitutionRolePermission

    if not role_keys:
        return {}

    definitions = (
        await session.execute(
            select(InstitutionRole).where(
                InstitutionRole.institution_id == institution_id,
                InstitutionRole.role_key.in_(role_keys),
                InstitutionRole.is_active.is_(True),
            )
        )
    ).scalars().all()
    if not definitions:
        return {}

    grants = (
        await session.execute(
            select(InstitutionRolePermission).where(
                InstitutionRolePermission.institution_id == institution_id,
                InstitutionRolePermission.role_key.in_(role_keys),
            )
        )
    ).scalars().all()

    per_role: dict[str, dict[str, bool]] = {}
    for grant in grants:
        per_role.setdefault(grant.role_key, {})[grant.permission] = grant.allowed

    return {
        definition.role_key: {
            "scope_class": definition.scope_class,
            "axis": definition.axis,
            "rank": int(definition.rank),
            "use_static_floor": bool(definition.use_static_floor),
            "permissions": per_role.get(definition.role_key, {}),
        }
        for definition in definitions
    }


async def _load_user_overrides(
    session: AsyncSession, user_id: str, institution_id: str
) -> dict[str, bool]:
    from app.models.institution_role import UserCapabilityOverride

    rows = (
        await session.execute(
            select(UserCapabilityOverride).where(
                UserCapabilityOverride.user_id == user_id,
                UserCapabilityOverride.institution_id == institution_id,
            )
        )
    ).scalars().all()
    return {row.permission: row.allowed for row in rows}


def _static_access(
    role: str, modules: frozenset[str]
) -> EffectiveAccess:
    """Today's behaviour, for an institution that has defined no roles.

    The same static map the application has always used, clamped by the
    module ceiling. This is the path every institution takes until it
    adopts its own role configuration.
    """
    from app.core.rbac.policies import get_role_permissions

    ceiling = module_ceiling(modules)
    granted = {p.value for p in get_role_permissions(role)} & ceiling
    return EffectiveAccess(
        roles=(RoleAssignment(role_key=role, scope_class=scope_class_for_role(role)),),
        permissions=frozenset(granted),
        permission_scopes={p: frozenset({PermissionScope("institution", None)}) for p in granted},
        from_static_map=True,
        evidence={"role": role, "ceiling": len(ceiling)},
    )


async def _load_capability_denies(
    session: AsyncSession, institution_id: str, role: str
) -> set[str]:
    """Capability codes the operator explicitly switched OFF for this persona.

    Only explicit FALSE rows count. A capability that is merely absent from a
    template is not a denial — this keeps the matrix from silently narrowing
    access for institutions that never touched it.
    """
    from app.models.role_capability import RoleCapability

    rows = (
        await session.execute(
            select(RoleCapability).where(
                RoleCapability.institution_id == institution_id,
                RoleCapability.persona == persona_for_role(role),
            )
        )
    ).scalars().all()
    return {row.capability for row in rows if not bool(row.allowed)}


async def effective_capability_denies(
    session: AsyncSession, institution_id: str, user_id: str, role: str
) -> set[str]:
    """Every capability explicitly switched OFF for this person.

    Two sources: the legacy persona matrix and switches on any custom role the
    person holds. Only explicit FALSE rows count — absence is not a denial.
    """
    denies = await _load_capability_denies(session, institution_id, role)
    try:
        from app.models.institution_role import UserRole
        from app.models.institution_user_group import (
            InstitutionUserGroupMember,
            InstitutionUserGroupRole,
        )
        from app.models.role_capability_override import RoleCapabilityOverride

        role_keys = list(
            (
                await session.execute(
                    select(UserRole.role_key).where(
                        UserRole.institution_id == institution_id,
                        UserRole.user_id == user_id,
                    )
                )
            ).scalars().all()
        )
        group_ids = (
            await session.execute(
                select(InstitutionUserGroupMember.group_id).where(
                    InstitutionUserGroupMember.institution_id == institution_id,
                    InstitutionUserGroupMember.user_id == user_id,
                )
            )
        ).scalars().all()
        if group_ids:
            role_keys.extend(
                (
                    await session.execute(
                        select(InstitutionUserGroupRole.role_key).where(
                            InstitutionUserGroupRole.institution_id == institution_id,
                            InstitutionUserGroupRole.group_id.in_(set(group_ids)),
                        )
                    )
                ).scalars().all()
            )
        if role_keys:
            rows = (
                await session.execute(
                    select(RoleCapabilityOverride.capability).where(
                        RoleCapabilityOverride.institution_id == institution_id,
                        RoleCapabilityOverride.role_key.in_(set(role_keys)),
                        RoleCapabilityOverride.allowed.is_(False),
                    )
                )
            ).scalars().all()
            denies.update(str(r) for r in rows)
    except Exception:
        pass  # pre-0082 schema: persona matrix still applies
    return denies


def apply_capability_denies(
    permissions: frozenset[str], denies: set[str]
) -> frozenset[str]:
    """Remove the enforcement permission behind every explicitly denied capability."""
    if not denies:
        return permissions
    withheld: set[str] = set()
    for code in denies:
        try:
            withheld.add(CAPABILITY_PERMISSION[Capability(code)].value)
        except (ValueError, KeyError):
            continue
    return permissions - withheld


async def _resolve_access_core(
    *,
    user_id: str,
    role: str,
    institution_id: str | None,
    modules: frozenset[str],
    session: AsyncSession,
) -> EffectiveAccess:
    """What this person may do here.

    ``institution_id`` of None means a platform operator with no campus —
    they run context-free (I5) and are handled by the platform console's
    own guard.
    """
    if not institution_id:
        return EffectiveAccess(
            roles=(),
            permissions=frozenset(),
            from_static_map=True,
            evidence={"reason": "no institution - platform level"},
        )

    ceiling = module_ceiling(modules)

    assignments = await _load_assignments(session, user_id, institution_id)
    if not assignments:
        # The institution has not adopted its own roles. Today's behaviour.
        return _static_access(role, modules)

    definitions = await _load_role_definitions(
        session, institution_id, {a.role_key for a in assignments}
    )
    if not definitions:
        # The person holds a role the institution has not defined (or the
        # institution has no role configuration at all). Today's behaviour.
        return _static_access(role, modules)

    # User's campus assignments (for intersection; never widening).
    from app.models.user_campus import UserCampus
    campus_rows = (
        await session.execute(
            select(UserCampus.campus_id).where(
                UserCampus.user_id == user_id,
                UserCampus.institution_id == institution_id,
            )
        )
    ).scalars().all()
    user_campuses = {str(c) for c in campus_rows}

    def _scopes_for_assignment(assignment, definition) -> set[PermissionScope]:
        st = assignment.scope_type
        sid = assignment.scope_id
        if st is None:
            # institution-scoped role defaults to institution-wide scope.
            return {PermissionScope("institution", None)}
        if st == "campus":
            if sid is None:
                return set()
            if user_campuses:
                if sid in user_campuses:
                    return {PermissionScope("campus", sid)}
                return set()
            return {PermissionScope("campus", sid)}
        return {PermissionScope(st, sid)}

    granted: set[str] = set()
    withheld: set[str] = set()
    resolved_roles: list[RoleAssignment] = []
    axes: set[str] = set()
    use_static_floor = True
    scopes_by_perm: dict[str, set[PermissionScope]] = {}

    for assignment in assignments:
        definition = definitions.get(assignment.role_key)
        if definition is None:
            continue
        use_static_floor = use_static_floor and definition["use_static_floor"]
        if definition["axis"]:
            axes.add(definition["axis"])
        resolved_roles.append(
            RoleAssignment(
                role_key=assignment.role_key,
                scope_class=definition["scope_class"],
                scope_type=assignment.scope_type,
                scope_id=assignment.scope_id,
                expires_at=assignment.expires_at,
            )
        )
        role_scopes = _scopes_for_assignment(assignment, definition)
        for permission, allowed in definition["permissions"].items():
            if not allowed:
                withheld.add(permission)
            elif permission in ceiling:
                granted.add(permission)
                scopes_by_perm.setdefault(permission, set()).update(role_scopes)

    # A custom role with use_static_floor=false grants exactly what the
    # operator defined — nothing is inherited from the hardcoded map. This is
    # what lets the super admin build a role from scratch.
    if use_static_floor:
        static = {p.value for p in _static_permissions(role)} & ceiling
        granted |= static - withheld
        for p in static - withheld:
            scopes_by_perm.setdefault(p, set()).add(PermissionScope("institution", None))

    # Anti-lockout safety floor for the tenant admin role: even with
    # use_static_floor=False, the three admin-control permissions can never
    # be stripped (prevents locking every admin out of role management).
    if "admin" in {a.role_key for a in assignments} and not use_static_floor:
        from app.modules.platform.roles_service import ADMIN_ANTI_LOCKOUT_PERMISSIONS
        for p in (ADMIN_ANTI_LOCKOUT_PERMISSIONS & set(ceiling)):
            granted.add(p)
            scopes_by_perm.setdefault(p, set()).add(PermissionScope("institution", None))

    overrides = await _load_user_overrides(session, user_id, institution_id)
    for permission, allowed in overrides.items():
        if allowed:
            if permission in ceiling:
                granted.add(permission)
                scopes_by_perm.setdefault(permission, set()).add(PermissionScope("institution", None))
        else:
            granted.discard(permission)
            scopes_by_perm.pop(permission, None)

    granted -= withheld
    for p in withheld:
        scopes_by_perm.pop(p, None)

    permission_scopes = {p: frozenset(scopes_by_perm.get(p, {PermissionScope("institution", None)})) for p in granted}

    return EffectiveAccess(
        roles=tuple(resolved_roles),
        permissions=frozenset(granted),
        permission_scopes=permission_scopes,
        from_static_map=False,
        evidence={
            "roles": [r.role_key for r in resolved_roles],
            "axes": sorted(axes),
            "use_static_floor": use_static_floor,
            "ceiling": len(ceiling),
            "overrides": len(overrides),
        },
    )


async def resolve_access(
    *,
    user_id: str,
    role: str,
    institution_id: str | None,
    modules: frozenset[str],
    session: AsyncSession,
) -> EffectiveAccess:
    """Single answer for 'what may this person do here'.

    Role grants and the module ceiling decide the base. The platform's
    capability matrix then applies as a final withhold layer: a capability
    the operator explicitly switched OFF for this persona removes its mapped
    enforcement permission everywhere, for every API that checks permissions.
    Untouched capabilities never narrow access.
    """
    try:
        access = await _resolve_access_core(
            user_id=user_id,
            role=role,
            institution_id=institution_id,
            modules=modules,
            session=session,
        )
    except Exception as exc:
        # SQLite unit-test harnesses often build partial schemas without the
        # RBAC tables. PostgreSQL always fails closed (never reaches here).
        msg = str(exc).lower()
        if "no such table" not in msg or "user_roles" not in msg:
            raise
        return _static_access(role, modules)
    if not institution_id or not access.permissions:
        return access
    try:
        denies = await effective_capability_denies(session, institution_id, user_id, role)
    except Exception as exc:
        msg = str(exc).lower()
        if "no such table" not in msg and "does not exist" not in msg:
            logger.exception(
                "capability matrix lookup failed for %s/%s; leaving permissions unchanged",
                institution_id,
                role,
            )
        return access
    if not denies:
        return access
    permissions = apply_capability_denies(access.permissions, denies)
    new_scopes = {p: access.permission_scopes[p] for p in permissions if p in access.permission_scopes}
    return EffectiveAccess(
        roles=access.roles,
        permissions=permissions,
        permission_scopes=new_scopes,
        from_static_map=access.from_static_map,
        evidence={**access.evidence, "capability_denies": sorted(denies)},
    )


def _static_permissions(role: str) -> tuple[Permission, ...]:
    from app.core.rbac.policies import get_role_permissions

    return tuple(get_role_permissions(role))


__all__ = [
    "EffectiveAccess",
    "RoleAssignment",
    "ScopeClass",
    "module_ceiling",
    "resolve_access",
    "PermissionScope",
]
