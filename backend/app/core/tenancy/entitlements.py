"""Commercial catalog.

Three things are never the same decision:

- isolation — whose rows (institution_id)
- entitlement — which module was bought (this file)
- variation — how that module runs (typed settings, scope chain)

Plans are sale presets. They expand into module codes once, at activation.
Code gates on module codes only. A deploy that adds a module does not grant
it to tenants who already bought a plan; someone applies the plan again, or
activates the module on its own.

Turning a module off hides its routes. It does not delete its tables.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from app.core.tenancy.errors import (
    ModuleNotEnabledError,
    ModuleNotShippingError,
    UnknownModuleError,
    UnknownPlanError,
    UnsatisfiedDependencyError,
)


class ModuleStatus(StrEnum):
    SHIPPING = "shipping"
    RESERVED = "reserved"


class Module(StrEnum):
    ATTENDANCE_CORE = "attendance_core"
    ADMISSIONS = "admissions"
    ADMIN_CONSOLE = "admin_console"
    EXAMINATIONS = "examinations"
    SMARTBOARD = "smartboard"
    MEDIA_PUSH = "media_push"
    NOTIFICATIONS = "notifications"
    STUDENT_APP = "student_app"
    TRANSPORT = "transport"
    CAMPUS_PERIMETER = "campus_perimeter"
    SYLLABUS = "syllabus"
    LEAVES = "leaves"
    RESOURCES = "resources"
    FEES = "fees"
    KITCHEN_INVENTORY = "kitchen_inventory"
    HOSTEL_SEATS = "hostel_seats"
    ACCOUNTS = "accounts"
    STORES = "stores"
    ID_CARDS = "id_cards"
    RFID_ACCESS = "rfid_access"
    EMPLOYEES = "employees"
    STUDENT_EXPENSES = "student_expenses"


class Plan(StrEnum):
    CAMPUS_CORE = "campus_core"
    SMART_CAMPUS = "smart_campus"
    CAMPUS_ENTERPRISE = "campus_enterprise"


@dataclass(frozen=True)
class ModuleSpec:
    code: Module
    requires: frozenset[Module]
    clients: tuple[str, ...]
    status: ModuleStatus
    summary: str


# Timetable shape (period count, Saturday working, exam-week grid) is variation
# inside attendance_core. It is not a module a school buys.
VARIATION_NOT_MODULES: frozenset[str] = frozenset(
    {"timetable_customization", "period_grid", "branding"}
)


CATALOG: dict[Module, ModuleSpec] = {
    Module.ATTENDANCE_CORE: ModuleSpec(
        Module.ATTENDANCE_CORE,
        frozenset(),
        ("Faculty", "Admin"),
        ModuleStatus.SHIPPING,
        "Sessions, attendance, timetable, sections, faculty, students, enrollments.",
    ),
    Module.ADMISSIONS: ModuleSpec(
        Module.ADMISSIONS,
        frozenset({Module.ATTENDANCE_CORE}),
        ("Admin", "Faculty"),
        ModuleStatus.SHIPPING,
        "Enquiry to enrolment: application, admission, seat, onboarding checklists.",
    ),
    Module.ADMIN_CONSOLE: ModuleSpec(
        Module.ADMIN_CONSOLE,
        # Setup shell must work on a zero-optional-by-default tenant.
        frozenset(),
        ("Admin",),
        ModuleStatus.SHIPPING,
        "Operator surface for the academic graph: timetable, sessions, people, reports.",
    ),
    Module.EXAMINATIONS: ModuleSpec(
        Module.EXAMINATIONS,
        frozenset({Module.ATTENDANCE_CORE}),
        ("Admin", "Faculty", "SmartBoard"),
        ModuleStatus.SHIPPING,
        "Exam calendar, seating, marks, grading, and the exam-day board screen.",
    ),
    Module.SMARTBOARD: ModuleSpec(
        Module.SMARTBOARD,
        frozenset({Module.ATTENDANCE_CORE}),
        ("SmartBoard",),
        ModuleStatus.SHIPPING,
        "Room display of the resolved period, roster, and live session.",
    ),
    Module.MEDIA_PUSH: ModuleSpec(
        Module.MEDIA_PUSH,
        frozenset({Module.SMARTBOARD}),
        ("Admin", "SmartBoard"),
        ModuleStatus.SHIPPING,
        "Push media to a board. Absent when the tenant has no boards.",
    ),
    Module.NOTIFICATIONS: ModuleSpec(
        Module.NOTIFICATIONS,
        frozenset({Module.ATTENDANCE_CORE}),
        ("Parent", "Faculty"),
        ModuleStatus.SHIPPING,
        "Parent and faculty notifications, including WhatsApp mappings.",
    ),
    Module.STUDENT_APP: ModuleSpec(
        Module.STUDENT_APP,
        frozenset({Module.ATTENDANCE_CORE}),
        ("Student",),
        ModuleStatus.SHIPPING,
        "Student phone. Off for K-12 tenants who do not issue student devices.",
    ),
    Module.TRANSPORT: ModuleSpec(
        Module.TRANSPORT,
        frozenset(),
        ("BusUnit",),
        ModuleStatus.SHIPPING,
        "Bus devices, trips, boardings, positions. Independent of the classroom.",
    ),
    Module.CAMPUS_PERIMETER: ModuleSpec(
        Module.CAMPUS_PERIMETER,
        frozenset({Module.ATTENDANCE_CORE}),
        ("Watchman",),
        ModuleStatus.RESERVED,
        "Watchman placement and crowd control. Slot reserved; no routes yet.",
    ),
    Module.SYLLABUS: ModuleSpec(
        Module.SYLLABUS,
        frozenset({Module.ADMIN_CONSOLE}),
        ("Admin", "Faculty"),
        ModuleStatus.SHIPPING,
        "Curriculum, units, and topic completion.",
    ),
    Module.LEAVES: ModuleSpec(
        Module.LEAVES,
        frozenset({Module.ATTENDANCE_CORE}),
        ("Faculty", "Student"),
        ModuleStatus.SHIPPING,
        "Leave requests and approvals.",
    ),
    Module.RESOURCES: ModuleSpec(
        Module.RESOURCES,
        frozenset(),
        ("Faculty", "Student"),
        ModuleStatus.SHIPPING,
        "Resource library. Push-to-board still requires the smartboard module.",
    ),
    Module.FEES: ModuleSpec(
        Module.FEES,
        frozenset({Module.ATTENDANCE_CORE}),
        ("Admin", "Parent", "Student"),
        ModuleStatus.SHIPPING,
        "Fee catalogue, structures, agreements, collection, refunds, and the ledger.",
    ),
    Module.KITCHEN_INVENTORY: ModuleSpec(
        Module.KITCHEN_INVENTORY,
        frozenset({Module.ADMIN_CONSOLE}),
        ("Admin", "Kitchen"),
        ModuleStatus.SHIPPING,
        "Hostel members, meal counts, menus, versioned recipes, ingredient stock, planning, purchases, issues, consumption and wastage.",
    ),
    Module.HOSTEL_SEATS: ModuleSpec(
        Module.HOSTEL_SEATS,
        frozenset({Module.ADMIN_CONSOLE}),
        ("Admin",),
        ModuleStatus.SHIPPING,
        "Hostel seat inventory: rooms, seats, occupancy, availability, transfers and reservations.",
    ),
    Module.ACCOUNTS: ModuleSpec(
        Module.ACCOUNTS,
        frozenset({Module.ADMIN_CONSOLE}),
        ("Admin", "Accounts"),
        ModuleStatus.SHIPPING,
        "Accounts: chart of accounts, vouchers, double-entry ledger, cheques, fuel, vehicle expenses and financial reports.",
    ),
    Module.STORES: ModuleSpec(
        Module.STORES,
        frozenset({Module.ADMIN_CONSOLE}),
        ("Admin", "Stores"),
        ModuleStatus.SHIPPING,
        "Stores: item and category masters, stock, purchases, sales, returns, branch outward/inward transfers, adjustments and store reports.",
    ),
    Module.STUDENT_EXPENSES: ModuleSpec(
        Module.STUDENT_EXPENSES,
        frozenset({Module.ADMIN_CONSOLE}),
        ("Admin", "Student Expenses"),
        ModuleStatus.SHIPPING,
        "Student expenses: deposits, cafeteria, hostel and mess charges, paybacks and mess attendance.",
    ),
    Module.ID_CARDS: ModuleSpec(
        Module.ID_CARDS,
        frozenset({Module.ADMIN_CONSOLE}),
        ("Admin", "Faculty", "Student"),
        ModuleStatus.SHIPPING,
        "Template catalogue, card booking, issue/reissue and printable artifacts.",
    ),
    Module.RFID_ACCESS: ModuleSpec(
        Module.RFID_ACCESS,
        frozenset({Module.ATTENDANCE_CORE}),
        ("Admin", "Watchman", "SmartBoard", "BusUnit"),
        ModuleStatus.SHIPPING,
        "Physical card inventory, UID assignment, adaptive zone policies and tap ledger.",
    ),
    Module.EMPLOYEES: ModuleSpec(
        Module.EMPLOYEES,
        frozenset({Module.ADMIN_CONSOLE}),
        ("Admin", "Faculty"),
        ModuleStatus.SHIPPING,
        "Employee directory, onboarding invitations, statutory masters and salary records.",
    ),
}


# Each plan is the previous plan plus its own modules. Enterprise names every
# module, including reserved ones. Activation grants only what is shipping.
_CORE = frozenset(
    {
        Module.ATTENDANCE_CORE,
        Module.ADMIN_CONSOLE,
        Module.ADMISSIONS,
        Module.FEES,
        Module.EXAMINATIONS,
    }
)
_SMART = _CORE | frozenset({Module.SMARTBOARD, Module.MEDIA_PUSH})
_ENTERPRISE = frozenset(CATALOG)

PLAN_MODULES: dict[Plan, frozenset[Module]] = {
    Plan.CAMPUS_CORE: _CORE,
    Plan.SMART_CAMPUS: _SMART,
    Plan.CAMPUS_ENTERPRISE: _ENTERPRISE,
    Module.ID_CARDS: ModuleSpec(
        Module.ID_CARDS,
        frozenset({Module.ADMIN_CONSOLE}),
        ("Admin", "Faculty", "Student"),
        ModuleStatus.SHIPPING,
        "Template catalogue, card booking, issue/reissue and printable artifacts.",
    ),
    Module.RFID_ACCESS: ModuleSpec(
        Module.RFID_ACCESS,
        frozenset({Module.ATTENDANCE_CORE}),
        ("Admin", "Watchman", "SmartBoard", "BusUnit"),
        ModuleStatus.SHIPPING,
        "Physical card inventory, UID assignment, adaptive zone policies and tap ledger.",
    ),
    Module.EMPLOYEES: ModuleSpec(
        Module.EMPLOYEES,
        frozenset({Module.ADMIN_CONSOLE}),
        ("Admin", "Faculty"),
        ModuleStatus.SHIPPING,
        "Employee directory, onboarding invitations, statutory masters and salary records.",
    ),
}


# Each plan is the previous plan plus its own modules. Enterprise names every
# module, including reserved ones. Activation grants only what is shipping.
# Plan shapes are a commercial contract — leave CAMPUS_CORE unchanged.
# ID cards / RFID are shipping modules activated explicitly (and seeded for
# existing tenants by migration 0054), not silently folded into a sold plan.
_CORE = frozenset(
    {
        Module.ATTENDANCE_CORE,
        Module.ADMIN_CONSOLE,
        Module.ADMISSIONS,
        Module.FEES,
        Module.EXAMINATIONS,
        # API-024: campus communication is a core need, not an enterprise
        # add-on. Core and smart tenants must be able to send notices; keeping
        # this enterprise-only made every notification surface 403 despite a
        # valid session and rendered as a generic "feature switched off".
        Module.NOTIFICATIONS,
    }
)
_SMART = _CORE | frozenset({Module.SMARTBOARD, Module.MEDIA_PUSH})
_ENTERPRISE = frozenset(CATALOG)

PLAN_MODULES: dict[Plan, frozenset[Module]] = {
    Plan.CAMPUS_CORE: _CORE,
    Plan.SMART_CAMPUS: _SMART,
    Plan.CAMPUS_ENTERPRISE: _ENTERPRISE,
}


def spec(code: Module) -> ModuleSpec:
    return CATALOG[code]


def parse_module(code: str) -> Module:
    try:
        return Module(code)
    except ValueError as exc:
        raise UnknownModuleError(f"unknown module code: {code}") from exc


def parse_plan(code: str) -> Plan:
    try:
        return Plan(code)
    except ValueError as exc:
        raise UnknownPlanError(f"unknown plan code: {code}") from exc


@dataclass(frozen=True)
class Activation:
    """What a sale actually turns on in this deploy, and what waits for a later release."""

    granted: frozenset[Module]
    deferred: frozenset[Module]


def activate_plan(plan: Plan) -> Activation:
    """Expand a plan for a new sale. Reserved modules are recorded as deferred, not granted.

    Existing tenants are untouched. Call this only when a sale or an explicit
    upgrade says so.
    """
    selected = PLAN_MODULES[plan]
    granted = frozenset(code for code in selected if spec(code).status is ModuleStatus.SHIPPING)
    deferred = selected - granted
    return Activation(granted=granted, deferred=deferred)


def validate_activation(requested: set[Module]) -> None:
    """Reject a sale that would store a broken or unshipped set.

    Call this before writing institution_modules. A rejected sale writes nothing.
    """
    for code in requested:
        definition = spec(code)
        if definition.status is ModuleStatus.RESERVED:
            raise ModuleNotShippingError(code.value)
        missing = definition.requires - requested
        if missing:
            raise UnsatisfiedDependencyError(code.value, sorted(m.value for m in missing)[0])


def infer_plan(modules: frozenset | set) -> str:
    """Plan code implied by the tenant's effective module set.

    This is the single authoritative plan resolution shared by /me/context
    (what the UI shows) and the commercial gates (what the API enforces).
    Deriving it from modules — instead of the stale per-module `plan_code`
    column — keeps the console honest about what is actually enforced.
    """
    codes = {str(m) for m in modules}
    enterprise = {"notifications", "student_app", "transport", "syllabus", "leaves", "resources"}
    if enterprise & codes:
        return "campus_enterprise"
    if codes & {"smartboard", "media_push"}:
        return "smart_campus"
    return "campus_core"


def effective_modules(
    rows: list[tuple] ,
    *,
    now: datetime,
) -> frozenset[Module]:
    """Modules a request may use (read or write).

    `rows` are `(module_code, enabled, expires_at)` or the newer
    `(module_code, enabled, expires_at, access_mode)`. Unknown codes, disabled
    rows, expired rows, and rows whose dependency is not effective are omitted.
    The omission is fail-closed: a broken row never grants access.
    """
    candidates: set[Module] = set()
    for row in rows:
        code, enabled, expires_at = row[:3]
        mode = row[3] if len(row) > 3 else ("active" if enabled else "disabled")
        if not enabled or mode == AccessMode.DISABLED.value:
            continue
        if is_expired(expires_at, now=now):
            continue
        try:
            module = parse_module(code)
        except UnknownModuleError:
            continue
        if spec(module).status is not ModuleStatus.SHIPPING:
            continue
        candidates.add(module)

    changed = True
    while changed:
        changed = False
        for module in list(candidates):
            if not spec(module).requires <= candidates:
                candidates.remove(module)
                changed = True
    return frozenset(candidates)


def effective_access_modes(rows: list[tuple], *, now: datetime) -> dict[str, str]:
    """Access mode per effective module code (active or grace_read_only)."""
    modes: dict[str, str] = {}
    for row in rows:
        code, enabled, expires_at = row[:3]
        mode = row[3] if len(row) > 3 else ("active" if enabled else "disabled")
        if not enabled or mode == AccessMode.DISABLED.value:
            continue
        if is_expired(expires_at, now=now):
            continue
        try:
            module = parse_module(code)
        except UnknownModuleError:
            continue
        if spec(module).status is not ModuleStatus.SHIPPING:
            continue
        modes[str(module)] = mode
    # A module whose dependency is not effective is pruned exactly as in
    # effective_modules.
    effective = effective_modules(rows, now=now)
    return {code: mode for code, mode in modes.items() if code in {str(m) for m in effective}}


def assert_module_access(
    modes: dict[str, str] | None,
    required: Module,
    *,
    write: bool = False,
) -> None:
    """Three-state gate. Raises ModuleError subclasses with explicit codes."""
    from app.core.tenancy.errors import ModuleDisabledError, ModuleReadOnlyError

    mode = (modes or {}).get(required.value, AccessMode.DISABLED.value)
    if mode == AccessMode.DISABLED.value:
        raise ModuleDisabledError(required.value)
    if write and mode != AccessMode.ACTIVE.value:
        raise ModuleReadOnlyError(required.value)


def assert_module(granted: frozenset[Module] | None, required: Module) -> None:
    """Gate used by routers once the request context exists.

    A missing context fails closed. This function is not attached to live
    routes yet: the request context that fills `granted` is a later phase.
    """
    if granted is None or required not in granted:
        raise ModuleNotEnabledError(required.value)




class AccessMode(StrEnum):
    ACTIVE = "active"
    GRACE_READ_ONLY = "grace_read_only"
    DISABLED = "disabled"


def is_expired(value, *, now):
    return value is not None and value <= now


