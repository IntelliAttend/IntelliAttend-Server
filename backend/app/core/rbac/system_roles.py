"""The platform's catalogue of system roles.

An institution does not start with a blank page: the platform offers a
set of roles, and each institution may rename them, change what they
grant, add its own, and decide who holds them.

This module is that catalogue. It is **code**, and that is deliberate — the
same reason the permission list is code. A permission that no route
enforces is a promise the system cannot keep.

The catalogue is materialised into an institution by
``seed_institution_roles()``, which writes rows into ``institution_roles``
and ``institution_role_permissions``. From that moment the institution
owns them: it can rename "Principal" to "Director", revoke
``fee:manage`` from its HODs, or add a "Dean" that holds half of each.

Scope classes
-------------
``scope_class`` is the *default* reach of a role. An assignment may
narrow it — a dean of one department — never widen it. The mapping here
is the same one the old hardcoded ``ROLE_PERMISSIONS`` implied, written
out explicitly so it can be changed per institution.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.core.constants import UserRole
from app.core.rbac.permissions import Permission
from app.core.rbac.scope_class import ScopeClass


@dataclass(frozen=True)
class SystemRole:
    """A role the platform offers every institution."""

    key: str
    name: str
    scope_class: ScopeClass
    permissions: tuple[Permission, ...]
    description: str = ""
    rank: int = 0

    #: Whether the role may reach across campuses. Only the platform
    #: operator may (I5) — a school admin is campus-scoped, full stop.
    @property
    def cross_tenant(self) -> bool:
        return self.scope_class is ScopeClass.PLATFORM


def _from_static(
    key: str,
    name: str,
    scope_class: ScopeClass,
    description: str = "",
    rank: int = 0,
) -> SystemRole:
    """Build a role from the legacy static permission map.

    The legacy map stays the source of truth for *what* each role may do
    today, so materialising the catalogue reproduces today's behaviour
    exactly. When the static map is retired, this reads from the
    catalogue instead.
    """
    from app.core.rbac.policies import ROLE_PERMISSIONS

    return SystemRole(
        key=key,
        name=name,
        scope_class=scope_class,
        permissions=tuple(ROLE_PERMISSIONS.get(key, [])),
        description=description,
        rank=rank,
    )


#: Every role the platform offers. Materialised per institution.
#: Axis every seeded role starts with. Institutions may change it later.
ROLE_AXIS: dict[str, str] = {
    UserRole.SUPER_ADMIN: "infra",
    UserRole.PRINCIPAL: "oversight",
    UserRole.ADMIN: "academic",
    UserRole.HOD: "hod",
    UserRole.FACULTY: "faculty",
    UserRole.STUDENT: "student",
    UserRole.BOARD: "board",
    UserRole.WATCHMAN: "operational",
    UserRole.INSTITUTION_ADMIN: "infra",
    "accountant": "academic",
    "admission_clerk": "academic",
}

SYSTEM_ROLES: tuple[SystemRole, ...] = (
    _from_static(
        UserRole.SUPER_ADMIN,
        "Super Admin",
        ScopeClass.PLATFORM,
        "Platform operator. The only cross-campus role (I5).",
        rank=100,
    ),
    _from_static(
        UserRole.PRINCIPAL,
        "Principal",
        ScopeClass.INSTITUTION,
        "The head of the campus. Sees and decides across the whole institution.",
        rank=90,
    ),
    _from_static(
        UserRole.ADMIN,
        "Administrator",
        ScopeClass.INSTITUTION,
        "Runs the campus day to day: people, fees, exams, settings.",
        rank=80,
    ),
    _from_static(
        UserRole.HOD,
        "Head of Department",
        ScopeClass.DEPARTMENT,
        "Owns one department: its people, its timetable, its results.",
        rank=70,
    ),
    _from_static(
        UserRole.FACULTY,
        "Faculty",
        ScopeClass.CLASS,
        "Teaches allocated classes. Marks attendance for their own sessions.",
        rank=60,
    ),
    _from_static(
        UserRole.STUDENT,
        "Student",
        ScopeClass.SELF,
        "Sees their own record only.",
        rank=10,
    ),
    _from_static(
        UserRole.BOARD,
        "SmartBoard",
        ScopeClass.SELF,
        "A classroom board. Sees its own room and session.",
        rank=20,
    ),
    _from_static(
        UserRole.WATCHMAN,
        "Watchman",
        ScopeClass.CAMPUS,
        "Runs the perimeter: gate passes and manual exits.",
        rank=30,
    ),
    _from_static(
        UserRole.INSTITUTION_ADMIN,
        "Institution Admin",
        ScopeClass.CAMPUS,
        "Provisions and locks rooms and boards.",
        rank=40,
    ),
    _from_static(
        "accountant",
        "Accountant",
        ScopeClass.INSTITUTION,
        "Admissions and fees desk: enrolment, fee collection and daily reports.",
        rank=50,
    ),
    SystemRole(
        key="admission_clerk",
        name="Admission Clerk",
        scope_class=ScopeClass.INSTITUTION,
        permissions=(Permission.ADMISSION_VIEW, Permission.ADMISSION_SUBMIT),
        description="Data-entry only: view and complete admission records. No approval, enrolment or fee access.",
        rank=45,
    ),
)

SYSTEM_ROLE_KEYS: frozenset[str] = frozenset(role.key for role in SYSTEM_ROLES)

#: The office personas the old capability templates knew about. They were
#: never assignable to a login - ``users.role`` had a CHECK constraint
#: that did not include them - which is exactly the gap the institution's
#: own roles close. An institution that wants a registrar creates one.
OFFICE_PERSONAS: dict[str, str] = {
    "registrar": "Handles admissions, enrolment and student records.",
    "accounts": "Handles fees, collection and reconciliation.",
    "exam_cell": "Runs the examination cycle: scheduling, marking, publishing.",
    "dean": "Leads a faculty across departments.",
}


@dataclass(frozen=True)
class RolePreset:
    """A starting set of roles for a new institution.

    The presets are the three the capability templates described:
    ``solo_operator`` (one person does everything), ``departmental`` (a
    typical college) and ``committee`` (the office split). They are
    presets, not code paths - an institution may start from one and change
    everything about it.
    """

    key: str
    name: str
    description: str
    roles: tuple[str, ...] = field(default=())


ROLE_PRESETS: tuple[RolePreset, ...] = (
    RolePreset(
        key="solo_operator",
        name="Solo operator",
        description="One person runs the campus. Principal holds everything.",
        roles=(
            UserRole.SUPER_ADMIN,
            UserRole.PRINCIPAL,
            UserRole.ADMIN,
            UserRole.HOD,
            UserRole.FACULTY,
            UserRole.STUDENT,
            UserRole.BOARD,
        ),
    ),
    RolePreset(
        key="departmental",
        name="Departmental",
        description="A typical college: principal, admin, HODs, faculty, registrar, accounts.",
        roles=(
            UserRole.SUPER_ADMIN,
            UserRole.PRINCIPAL,
            UserRole.ADMIN,
            UserRole.HOD,
            UserRole.FACULTY,
            UserRole.STUDENT,
            UserRole.BOARD,
            UserRole.WATCHMAN,
            UserRole.INSTITUTION_ADMIN,
            "accountant",
        ),
    ),
    RolePreset(
        key="committee",
        name="Committee",
        description="The office split: principal, admin, HOD, faculty, and the office personas.",
        roles=(
            UserRole.SUPER_ADMIN,
            UserRole.PRINCIPAL,
            UserRole.ADMIN,
            UserRole.HOD,
            UserRole.FACULTY,
            UserRole.STUDENT,
            UserRole.BOARD,
            UserRole.WATCHMAN,
            UserRole.INSTITUTION_ADMIN,
        ),
    ),
)


__all__ = [
    "OFFICE_PERSONAS",
    "ROLE_PRESETS",
    "SYSTEM_ROLE_KEYS",
    "SYSTEM_ROLES",
    "RolePreset",
    "SystemRole",
    "seed_institution_roles",
    "seed_user_role_assignments",
]


async def seed_institution_roles(
    session,
    institution_id: str,
    *,
    preset_key: str = "departmental",
    actor: str | None = None,
) -> int:
    """Materialise the platform's roles for one institution.

    Idempotent: a role that already exists is left alone, so an
    institution that has renamed "Principal" does not get it renamed back.
    What is (re)written is the permission set — until the institution
    changes it, the role grants what the platform's catalogue says, which
    is what it granted before this model existed.

    Returns the number of roles the institution now has.
    """
    from sqlalchemy import select

    from app.models.institution_role import (
        InstitutionRole,
        InstitutionRolePermission,
    )

    preset = next((p for p in ROLE_PRESETS if p.key == preset_key), None)
    wanted = tuple(dict.fromkeys((*preset.roles, "admission_clerk"))) if preset else tuple(SYSTEM_ROLE_KEYS)

    existing = {
        row.role_key
        for row in (
            await session.execute(
                select(
                    InstitutionRole
                ).where(  # audit-exempt: tenant creation - the tenant is the one being created, so there is no tenant context to scope by.
                    InstitutionRole.institution_id == institution_id
                )
            )
        )
        .scalars()
        .all()
    }

    created = 0
    for role in SYSTEM_ROLES:
        if role.key not in wanted:
            continue
        if role.key in existing:
            continue
        session.add(
            InstitutionRole(
                institution_id=institution_id,
                role_key=role.key,
                axis=ROLE_AXIS.get(role.key),
                name=role.name,
                description=role.description or None,
                scope_class=str(role.scope_class),
                is_system=True,
                rank=role.rank,
                is_active=True,
                # Least-privilege roles must not inherit the broader legacy
                # static floor of the users.role column.
                use_static_floor=(role.key not in {"accountant", "admission_clerk"}),
                created_by=actor,
                updated_by=actor,
            )
        )
        created += 1

    # The permission grants. Written for every seeded role, whether the row
    # was just created or already existed, so an institution's roles start
    # from the platform's catalogue.
    for role in SYSTEM_ROLES:
        if role.key not in wanted:
            continue
        granted = {
            row.permission
            for row in (
                await session.execute(
                    select(
                        InstitutionRolePermission
                    ).where(  # audit-exempt: tenant creation - the tenant is the one being created, so there is no tenant context to scope by.
                        InstitutionRolePermission.institution_id == institution_id,
                        InstitutionRolePermission.role_key == role.key,
                    )
                )
            )
            .scalars()
            .all()
        }
        for permission in role.permissions:
            if permission.value in granted:
                continue
            session.add(
                InstitutionRolePermission(
                    institution_id=institution_id,
                    role_key=role.key,
                    permission=permission.value,
                    allowed=True,
                    updated_by=actor,
                )
            )

    await session.flush()
    total = len(
        (
            await session.execute(
                select(
                    InstitutionRole
                ).where(  # audit-exempt: tenant creation - the tenant is the one being created, so there is no tenant context to scope by.
                    InstitutionRole.institution_id == institution_id
                )
            )
        )
        .scalars()
        .all()
    )
    return total


async def seed_user_role_assignments(
    session,
    institution_id: str,
    *,
    actor: str | None = None,
) -> int:
    """Give every existing person the role they already had.

    The legacy ``users.role`` column says what a person is. This copies
    it into ``user_roles`` so the two agree, and so the institution can
    then change a person's roles without touching the legacy column.

    Idempotent: a person who already holds the role is left alone.
    """
    from sqlalchemy import select

    from app.models.institution_role import UserRole
    from app.models.user import User

    users = (
        (
            await session.execute(
                select(
                    User
                ).where(  # audit-exempt: tenant creation - the tenant is the one being created, so there is no tenant context to scope by.
                    User.institution_id == institution_id
                )
            )
        )
        .scalars()
        .all()
    )
    if not users:
        return 0

    existing = {
        row.user_id
        for row in (
            await session.execute(
                select(
                    UserRole
                ).where(  # audit-exempt: tenant creation - the tenant is the one being created, so there is no tenant context to scope by.
                    UserRole.institution_id == institution_id
                )
            )
        )
        .scalars()
        .all()
    }

    created = 0
    for user in users:
        if user.id in existing or not user.role:
            continue
        session.add(
            UserRole(
                id=f"ur_{user.id}_{user.role}"[:40],
                user_id=user.id,
                institution_id=institution_id,
                role_key=user.role,
                scope_type="department" if user.department_id else None,
                scope_id=user.department_id,
                granted_by=actor,
            )
        )
        created += 1

    await session.flush()
    return created
