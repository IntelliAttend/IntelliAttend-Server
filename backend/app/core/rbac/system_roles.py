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
    "registrar": "academic",
    "accounts": "academic",
    "exam_cell": "academic",
    "dean": "hod",
    "warden": "operational",
    "hostel_admin": "operational",
    "store_keeper": "operational",
    "kitchen_manager": "operational",
    "transport_manager": "operational",
    "viewer": "academic",
    "vice_principal": "oversight",
}

SYSTEM_ROLES: tuple[SystemRole, ...] = (
    _from_static(
        UserRole.PRINCIPAL,
        "Principal",
        ScopeClass.INSTITUTION,
        "The head of the campus. Sees and decides across the whole institution.",
        rank=80,
    ),
    _from_static(
        UserRole.ADMIN,
        "Institution Admin",
        ScopeClass.INSTITUTION,
        "Runs the campus day to day: people, fees, exams, settings.",
        rank=90,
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
        "Board Provisioner",
        ScopeClass.CAMPUS,
        "Provisions and locks rooms and boards.",
        rank=40,
    ),
    SystemRole(
        key="accountant",
        name="Accountant",
        scope_class=ScopeClass.INSTITUTION,
        permissions=(
            Permission.FEE_VIEW, Permission.FEE_MANAGE, Permission.FEE_COLLECT,
            Permission.REFUND_SUBMIT, Permission.REFUND_APPROVE, Permission.REFUND_PAY,
            Permission.REPORT_VIEW, Permission.REPORT_EXPORT,
        ),
        description="Fees desk: view, collect and reconcile fees and refunds.",
        rank=50,
    ),
    SystemRole(
        key="admission_clerk",
        name="Admission Clerk",
        scope_class=ScopeClass.INSTITUTION,
        permissions=(Permission.ADMISSION_VIEW, Permission.ADMISSION_SUBMIT, Permission.ADMISSION_ENROL, Permission.ADMISSION_FEE),
        description="Admissions data entry: view, submit, enrol and agree fees. No approval or fee collection.",
        rank=45,
    ),
    SystemRole(
        key="registrar",
        name="Registrar",
        scope_class=ScopeClass.INSTITUTION,
        permissions=(Permission.ADMISSION_VIEW, Permission.ADMISSION_SUBMIT, Permission.ADMISSION_APPROVE, Permission.ADMISSION_ENROL, Permission.STUDENT_VIEW, Permission.STUDENT_CREATE, Permission.STUDENT_UPDATE, Permission.TC_SUBMIT, Permission.TC_CLEAR, Permission.TC_ISSUE, Permission.TC_APPROVE, Permission.WITHDRAWAL_VIEW, Permission.WORKFLOW_VIEW, Permission.WORKFLOW_ACT),
        description="Handles admissions, enrolment and student records.",
        rank=70,
    ),
    SystemRole(
        key="accounts",
        name="Accounts Officer",
        scope_class=ScopeClass.INSTITUTION,
        permissions=(Permission.FEE_VIEW, Permission.FEE_MANAGE, Permission.FEE_COLLECT, Permission.REFUND_SUBMIT, Permission.REFUND_APPROVE, Permission.REFUND_PAY, Permission.ACCOUNTS_VIEW, Permission.ACCOUNTS_DASHBOARD_VIEW, Permission.ACCOUNTS_VOUCHER_CREATE, Permission.ACCOUNTS_VOUCHER_EDIT, Permission.ACCOUNTS_VOUCHER_APPROVE, Permission.ACCOUNTS_VOUCHER_CANCEL, Permission.ACCOUNTS_LEDGER_MANAGE, Permission.ACCOUNTS_REPORT_VIEW, Permission.ACCOUNTS_REPORT_EXPORT, Permission.REPORT_EXPORT, Permission.REPORT_VIEW),
        description="Handles fees, collection and reconciliation.",
        rank=50,
    ),
    SystemRole(
        key="exam_cell",
        name="Examination Cell",
        scope_class=ScopeClass.INSTITUTION,
        permissions=(Permission.EXAM_VIEW, Permission.EXAM_MANAGE, Permission.EXAM_SCHEDULE, Permission.EXAM_APPROVE, Permission.EXAM_CONDUCT, Permission.EXAM_EVALUATE, Permission.EXAM_PUBLISH, Permission.REPORT_VIEW, Permission.REPORT_EXPORT),
        description="Runs the examination cycle: scheduling, marking, publishing.",
        rank=70,
    ),
    SystemRole(
        key="dean",
        name="Dean",
        scope_class=ScopeClass.DEPARTMENT,
        permissions=(Permission.ACADEMIC_VIEW, Permission.ACADEMIC_MANAGE, Permission.FACULTY_VIEW, Permission.STUDENT_VIEW, Permission.REPORT_VIEW, Permission.REPORT_EXPORT, Permission.WORKFLOW_VIEW),
        description="Leads a faculty across departments.",
        rank=70,
    ),
    SystemRole(
        key="warden",
        name="Warden",
        scope_class=ScopeClass.CAMPUS,
        permissions=(Permission.HOSTEL_VIEW, Permission.HOSTEL_ALLOCATE, Permission.HOSTEL_REPORT_VIEW, Permission.LEAVE_APPROVE, Permission.STUDENT_VIEW, Permission.NOTIFICATION_VIEW),
        description="Hostel warden: manages hostel allocation and student welfare.",
        rank=50,
    ),
    SystemRole(
        key="hostel_admin",
        name="Hostel Admin",
        scope_class=ScopeClass.CAMPUS,
        permissions=(Permission.HOSTEL_VIEW, Permission.HOSTEL_ALLOCATE, Permission.HOSTEL_SEAT_MANAGE, Permission.HOSTEL_GUEST_MANAGE, Permission.HOSTEL_REPORT_VIEW, Permission.HOSTEL_PLAN_VIEW, Permission.HOSTEL_PLAN_MANAGE, Permission.HOSTEL_PLAN_PURCHASE, Permission.HOSTEL_BED_AVAILABILITY_VIEW, Permission.HOSTEL_BED_AVAILABILITY_APPROVE, Permission.KITCHEN_VIEW, Permission.KITCHEN_STOCK_VIEW, Permission.STORES_VIEW, Permission.STUDENT_VIEW, Permission.NOTIFICATION_VIEW),
        description="Full hostel and kitchen access.",
        rank=50,
    ),
    SystemRole(
        key="store_keeper",
        name="Store Keeper",
        scope_class=ScopeClass.CAMPUS,
        permissions=(Permission.STORES_VIEW, Permission.STORES_ITEM_MANAGE, Permission.STORES_STOCK_MANAGE, Permission.STORES_INWARD_MANAGE, Permission.STORES_OUTWARD_MANAGE, Permission.STORES_SALE_MANAGE, Permission.STORES_REPORT_VIEW, Permission.KITCHEN_STOCK_VIEW),
        description="Kitchen store-scoped: manages stock and purchases.",
        rank=40,
    ),
    SystemRole(
        key="kitchen_manager",
        name="Kitchen Manager",
        scope_class=ScopeClass.CAMPUS,
        permissions=(Permission.KITCHEN_VIEW, Permission.KITCHEN_MEMBER_MANAGE, Permission.KITCHEN_MENU_MANAGE, Permission.KITCHEN_RECIPE_MANAGE, Permission.KITCHEN_INGREDIENT_MANAGE, Permission.KITCHEN_STOCK_VIEW, Permission.KITCHEN_STOCK_POST, Permission.KITCHEN_PLAN_MANAGE, Permission.KITCHEN_PLAN_APPROVE, Permission.KITCHEN_PURCHASE_MANAGE, Permission.KITCHEN_PURCHASE_APPROVE, Permission.KITCHEN_ISSUE_POST, Permission.KITCHEN_CONSUMPTION_POST, Permission.KITCHEN_WASTAGE_POST, Permission.KITCHEN_REPORT_VIEW, Permission.KITCHEN_REPORT_EXPORT, Permission.KITCHEN_AUDIT_VIEW, Permission.STORES_STOCK_MANAGE, Permission.STORES_REPORT_VIEW),
        description="Manages kitchen planning, recipes, stock and operations.",
        rank=50,
    ),
    SystemRole(
        key="transport_manager",
        name="Transport Manager",
        scope_class=ScopeClass.INSTITUTION,
        permissions=(Permission.PERIMETER_LOOKUP, Permission.PERIMETER_SCAN, Permission.PERIMETER_MANUAL_EXIT, Permission.PERIMETER_SYNC, Permission.ACCOUNTS_VEHICLE_EXPENSE_VIEW, Permission.ACCOUNTS_VEHICLE_EXPENSE_CREATE, Permission.ACCOUNTS_VEHICLE_EXPENSE_EDIT, Permission.ACCOUNTS_VEHICLE_EXPENSE_APPROVE, Permission.ACCOUNTS_VEHICLE_EXPENSE_MANAGE, Permission.ACCOUNTS_VEHICLE_EXPENSE_PRINT, Permission.ACCOUNTS_VEHICLE_EXPENSE_EXPORT, Permission.REPORT_VIEW),
        description="Manages transport, vehicles, and fuel expenses.",
        rank=50,
    ),
    SystemRole(
        key="viewer",
        name="Viewer (Read-Only)",
        scope_class=ScopeClass.INSTITUTION,
        permissions=(Permission.ACADEMIC_VIEW, Permission.STUDENT_VIEW, Permission.FACULTY_VIEW, Permission.FEE_VIEW, Permission.ADMISSION_VIEW, Permission.EXAM_VIEW, Permission.REPORT_VIEW, Permission.ATTENDANCE_VIEW, Permission.TIMETABLE_VIEW, Permission.NOTIFICATION_VIEW, Permission.STORES_VIEW, Permission.KITCHEN_VIEW, Permission.HOSTEL_VIEW, Permission.STUDENT_EXPENSES_VIEW, Permission.ACCOUNTS_VIEW, Permission.ACCOUNTS_DASHBOARD_VIEW, Permission.ACCOUNTS_REPORT_VIEW, Permission.DISCIPLINE_VIEW, Permission.WITHDRAWAL_VIEW, Permission.LEAVE_VIEW, Permission.INTEGRATION_VIEW, Permission.WORKFLOW_VIEW, Permission.CURRICULUM_VIEW),
        description="Read-only access to all modules.",
        rank=20,
    ),
    SystemRole(
        key="vice_principal",
        name="Vice Principal / Campus Admin",
        scope_class=ScopeClass.CAMPUS,
        permissions=(Permission.ACADEMIC_VIEW, Permission.ACADEMIC_MANAGE, Permission.ADMISSION_VIEW, Permission.ADMISSION_SUBMIT, Permission.ADMISSION_APPROVE, Permission.ADMISSION_ENROL, Permission.FEE_VIEW, Permission.FEE_MANAGE, Permission.FEE_COLLECT, Permission.EXAM_VIEW, Permission.EXAM_MANAGE, Permission.EXAM_SCHEDULE, Permission.EXAM_APPROVE, Permission.REPORT_VIEW, Permission.REPORT_EXPORT, Permission.REPORT_MANAGE, Permission.STUDENT_VIEW, Permission.STUDENT_CREATE, Permission.STUDENT_UPDATE, Permission.FACULTY_VIEW, Permission.FACULTY_CREATE, Permission.FACULTY_UPDATE, Permission.USER_VIEW, Permission.CONFIG_VIEW, Permission.WORKFLOW_VIEW, Permission.WORKFLOW_ACT),
        description="Academic and operational head for a campus.",
        rank=80,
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
    # Always include all office roles so every institution gets the full catalog.
    _OFFICE_ROLES = ("registrar", "accounts", "exam_cell", "dean", "warden",
                     "hostel_admin", "store_keeper", "kitchen_manager",
                     "transport_manager", "viewer", "vice_principal")
    wanted = tuple(dict.fromkeys((*preset.roles, "admission_clerk", *_OFFICE_ROLES))) if preset else tuple(SYSTEM_ROLE_KEYS)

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
                use_static_floor=(role.key not in {"accountant", "admission_clerk", "registrar", "accounts", "exam_cell", "dean", "warden", "hostel_admin", "store_keeper", "kitchen_manager", "transport_manager", "viewer", "vice_principal"}),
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


from app.core.rbac.permissions import PERMISSION_SCOPE


@dataclass(frozen=True)
class RoleTemplate:
    key: str
    name: str
    description: str
    category: str
    axis: str
    scope_class: ScopeClass
    rank: int
    permissions: tuple[Permission, ...]


def _tenant_perms(pred) -> tuple[Permission, ...]:
    return tuple(p for p in Permission if PERMISSION_SCOPE.get(p) == "tenant" and pred(p))


ROLE_TEMPLATES: tuple[RoleTemplate, ...] = (
    RoleTemplate(
        key="registrar",
        name="Registrar",
        description="Student records and admissions operations.",
        category="academic",
        axis="academic",
        scope_class=ScopeClass.INSTITUTION,
        rank=70,
        permissions=(
            Permission.STUDENT_VIEW, Permission.STUDENT_CREATE, Permission.STUDENT_UPDATE,
            Permission.ADMISSION_VIEW, Permission.ADMISSION_CANCEL, Permission.ADMISSION_DELETE,
            Permission.COURSE_VIEW, Permission.SESSION_VIEW, Permission.ATTENDANCE_VIEW,
            Permission.REPORT_VIEW, Permission.REPORT_DEPARTMENT,
            Permission.NOTIFICATION_VIEW,
        ),
    ),
    RoleTemplate(
        key="accounts",
        name="Accounts Officer",
        description="Fee collection, vouchers and accounts.",
        category="finance",
        axis="academic",
        scope_class=ScopeClass.INSTITUTION,
        rank=50,
        permissions=_tenant_perms(lambda p: p.value.startswith("accounts:") or p.value.startswith("fee:") or p.value.startswith("refund:")),
    ),
    RoleTemplate(
        key="exam_cell",
        name="Examination Cell",
        description="Examination scheduling and paper management.",
        category="academic",
        axis="academic",
        scope_class=ScopeClass.INSTITUTION,
        rank=70,
        permissions=_tenant_perms(lambda p: p.value.startswith("exam:")),
    ),
    RoleTemplate(
        key="dean",
        name="Dean",
        description="Department-level academic oversight.",
        category="academic",
        axis="hod",
        scope_class=ScopeClass.DEPARTMENT,
        rank=70,
        permissions=(
            Permission.CURRICULUM_UPDATE, Permission.CURRICULUM_VIEW,
            Permission.COURSE_CREATE, Permission.COURSE_VIEW,
            Permission.FACULTY_VIEW, Permission.FACULTY_UPDATE,
            Permission.STUDENT_VIEW, Permission.REPORT_DEPARTMENT,
            Permission.NOTIFICATION_VIEW,
        ),
    ),
    RoleTemplate(
        key="warden",
        name="Warden",
        description="Perimeter and gate operations.",
        category="operations",
        axis="operational",
        scope_class=ScopeClass.CAMPUS,
        rank=50,
        permissions=(
            Permission.PERIMETER_SCAN, Permission.PERIMETER_SYNC,
            Permission.PERIMETER_LOOKUP, Permission.PERIMETER_MANUAL_EXIT,
            Permission.GATEPASS_ISSUE, Permission.NOTIFICATION_VIEW,
        ),
    ),
    RoleTemplate(
        key="hostel_admin",
        name="Hostel Admin",
        description="Hostel seating, allocation and reports.",
        category="hostel",
        axis="operational",
        scope_class=ScopeClass.CAMPUS,
        rank=50,
        permissions=_tenant_perms(lambda p: p.value.startswith("hostel:")),
    ),
    RoleTemplate(
        key="store_keeper",
        name="Store Keeper",
        description="Stores inventory and purchases.",
        category="operations",
        axis="operational",
        scope_class=ScopeClass.CAMPUS,
        rank=40,
        permissions=_tenant_perms(lambda p: p.value.startswith("stores:")),
    ),
    RoleTemplate(
        key="kitchen_manager",
        name="Kitchen Manager",
        description="Kitchen inventory and planning.",
        category="operations",
        axis="operational",
        scope_class=ScopeClass.CAMPUS,
        rank=50,
        permissions=_tenant_perms(lambda p: p.value.startswith("kitchen:")),
    ),
    RoleTemplate(
        key="transport_manager",
        name="Transport Manager",
        description="Transport and vehicle expense management.",
        category="operations",
        axis="operational",
        scope_class=ScopeClass.INSTITUTION,
        rank=50,
        permissions=_tenant_perms(lambda p: "vehicle" in p.value or "fuel" in p.value),
    ),
    RoleTemplate(
        key="viewer",
        name="Viewer (Read-Only)",
        description="Read-only access to all tenant modules.",
        category="oversight",
        axis="academic",
        scope_class=ScopeClass.INSTITUTION,
        rank=20,
        permissions=_tenant_perms(lambda p: p.name.endswith("_VIEW") or p.name.endswith("_LOOKUP")),
    ),
    RoleTemplate(
        key="vice_principal",
        name="Vice Principal / Campus Admin",
        description="Campus-level oversight and approvals.",
        category="oversight",
        axis="oversight",
        scope_class=ScopeClass.CAMPUS,
        rank=80,
        permissions=_tenant_perms(lambda p: True),
    ),
)

ROLE_TEMPLATE_KEYS: frozenset[str] = frozenset(t.key for t in ROLE_TEMPLATES)
