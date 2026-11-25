"""Capability registry — what a role may do inside one institution.

Capabilities, not role names (P7, CONTEXT.md rule 7): routes and UI gate on
`attendance.mark`, never on `role == "faculty"`. A role is a named bundle of
capabilities, seeded from a template and overridden per user.

Templates are seed presets, not code paths: `solo_operator` (one person does
everything), `departmental` (typical college), `committee` (office split).
The DB stores only per-user overrides; granting here changes what a login
sees via `me/context` without any deployment.
"""

from __future__ import annotations

from enum import StrEnum


class Capability(StrEnum):
    ATTENDANCE_MARK = "attendance.mark"
    ATTENDANCE_VIEW = "attendance.view"
    TIMETABLE_VIEW = "timetable.view"
    TIMETABLE_PUBLISH = "timetable.publish"
    SESSION_CREATE = "session.create"
    REPORT_VIEW = "report.view"
    REPORT_EXPORT = "report.export"
    STUDENT_VIEW = "student.view"
    FACULTY_VIEW = "faculty.view"
    BOARD_DISPLAY = "board.display"
    BOARD_UPDATE = "board.update"
    EXAMS_SCHEDULE = "exams.schedule"
    EXAMS_VIEW = "exams.view"
    FEES_VIEW = "fees.view"
    FEES_RECONCILE = "fees.reconcile"
    ADMISSIONS_VERIFY = "admissions.verify"
    OFFICE_WORKFLOW = "office.workflow"
    NOTIFY_SEND = "notify.send"
    LEAVE_APPROVE = "leave.approve"
    SETTINGS_EDIT = "settings.edit"
    USER_MANAGE = "user.manage"
    ACCESS_ASSIGN = "access.assign"
    KITCHEN_VIEW = "kitchen.view"
    KITCHEN_MEMBER_MANAGE = "kitchen.member.manage"
    KITCHEN_MENU_MANAGE = "kitchen.menu.manage"
    KITCHEN_RECIPE_MANAGE = "kitchen.recipe.manage"
    KITCHEN_INGREDIENT_MANAGE = "kitchen.ingredient.manage"
    KITCHEN_STOCK_VIEW = "kitchen.stock.view"
    KITCHEN_STOCK_POST = "kitchen.stock.post"
    KITCHEN_PLAN_MANAGE = "kitchen.plan.manage"
    KITCHEN_PLAN_APPROVE = "kitchen.plan.approve"
    KITCHEN_PURCHASE_MANAGE = "kitchen.purchase.manage"
    KITCHEN_PURCHASE_APPROVE = "kitchen.purchase.approve"
    KITCHEN_ISSUE_POST = "kitchen.issue.post"
    KITCHEN_CONSUMPTION_POST = "kitchen.consumption.post"
    KITCHEN_WASTAGE_POST = "kitchen.wastage.post"
    KITCHEN_REPORT_VIEW = "kitchen.report.view"
    KITCHEN_REPORT_EXPORT = "kitchen.report.export"
    KITCHEN_AUDIT_VIEW = "kitchen.audit.view"
    HOSTEL_VIEW = "hostel.view"
    HOSTEL_SEAT_MANAGE = "hostel.seat.manage"
    HOSTEL_ALLOCATE = "hostel.allocate"
    HOSTEL_REPORT_VIEW = "hostel.report.view"
    HOSTEL_PLAN_VIEW = "hostel.plan.view"
    HOSTEL_PLAN_MANAGE = "hostel.plan.manage"
    HOSTEL_PLAN_PURCHASE = "hostel.plan.purchase"
    HOSTEL_PLAN_REPORT_VIEW = "hostel.plan.report.view"
    HOSTEL_ATTENDANCE_VIEW = "hostel.attendance.view"
    HOSTEL_ATTENDANCE_MARK = "hostel.attendance.mark"
    HOSTEL_GUEST_MANAGE = "hostel.guest.manage"
    HOSTEL_BED_AVAILABILITY_VIEW = "hostel.bed.view"
    HOSTEL_BED_AVAILABILITY_APPROVE = "hostel.bed.approve"


CAPABILITY_MODULE: dict[Capability, str] = {
    Capability.ATTENDANCE_MARK: "attendance_core",
    Capability.ATTENDANCE_VIEW: "attendance_core",
    Capability.TIMETABLE_VIEW: "attendance_core",
    Capability.TIMETABLE_PUBLISH: "attendance_core",
    Capability.SESSION_CREATE: "attendance_core",
    Capability.REPORT_VIEW: "attendance_core",
    Capability.REPORT_EXPORT: "attendance_core",
    Capability.STUDENT_VIEW: "attendance_core",
    Capability.FACULTY_VIEW: "attendance_core",
    Capability.BOARD_DISPLAY: "smartboard",
    Capability.BOARD_UPDATE: "smartboard",
    Capability.EXAMS_SCHEDULE: "examinations",
    Capability.EXAMS_VIEW: "examinations",
    Capability.FEES_VIEW: "fees",
    Capability.FEES_RECONCILE: "fees",
    Capability.ADMISSIONS_VERIFY: "office",
    Capability.OFFICE_WORKFLOW: "office",
    Capability.NOTIFY_SEND: "notifications",
    Capability.LEAVE_APPROVE: "leaves",
    Capability.SETTINGS_EDIT: "admin_console",
    Capability.USER_MANAGE: "admin_console",
    Capability.ACCESS_ASSIGN: "admin_console",
    Capability.KITCHEN_VIEW: "kitchen_inventory",
    Capability.KITCHEN_MEMBER_MANAGE: "kitchen_inventory",
    Capability.KITCHEN_MENU_MANAGE: "kitchen_inventory",
    Capability.KITCHEN_RECIPE_MANAGE: "kitchen_inventory",
    Capability.KITCHEN_INGREDIENT_MANAGE: "kitchen_inventory",
    Capability.KITCHEN_STOCK_VIEW: "kitchen_inventory",
    Capability.KITCHEN_STOCK_POST: "kitchen_inventory",
    Capability.KITCHEN_PLAN_MANAGE: "kitchen_inventory",
    Capability.KITCHEN_PLAN_APPROVE: "kitchen_inventory",
    Capability.KITCHEN_PURCHASE_MANAGE: "kitchen_inventory",
    Capability.KITCHEN_PURCHASE_APPROVE: "kitchen_inventory",
    Capability.KITCHEN_ISSUE_POST: "kitchen_inventory",
    Capability.KITCHEN_CONSUMPTION_POST: "kitchen_inventory",
    Capability.KITCHEN_WASTAGE_POST: "kitchen_inventory",
    Capability.KITCHEN_REPORT_VIEW: "kitchen_inventory",
    Capability.KITCHEN_REPORT_EXPORT: "kitchen_inventory",
    Capability.KITCHEN_AUDIT_VIEW: "kitchen_inventory",
    Capability.HOSTEL_VIEW: "hostel_seats",
    Capability.HOSTEL_SEAT_MANAGE: "hostel_seats",
    Capability.HOSTEL_ALLOCATE: "hostel_seats",
    Capability.HOSTEL_REPORT_VIEW: "hostel_seats",
    Capability.HOSTEL_PLAN_VIEW: "hostel_seats",
    Capability.HOSTEL_PLAN_MANAGE: "hostel_seats",
    Capability.HOSTEL_PLAN_PURCHASE: "hostel_seats",
    Capability.HOSTEL_PLAN_REPORT_VIEW: "hostel_seats",
    Capability.HOSTEL_ATTENDANCE_VIEW: "hostel_seats",
    Capability.HOSTEL_ATTENDANCE_MARK: "hostel_seats",
    Capability.HOSTEL_GUEST_MANAGE: "hostel_seats",
    Capability.HOSTEL_BED_AVAILABILITY_VIEW: "hostel_seats",
    Capability.HOSTEL_BED_AVAILABILITY_APPROVE: "hostel_seats",
}


_KITCHEN_MANAGER_CAPABILITIES = frozenset(
    {
        Capability.KITCHEN_VIEW,
        Capability.KITCHEN_MEMBER_MANAGE,
        Capability.KITCHEN_MENU_MANAGE,
        Capability.KITCHEN_RECIPE_MANAGE,
        Capability.KITCHEN_INGREDIENT_MANAGE,
        Capability.KITCHEN_STOCK_VIEW,
        Capability.KITCHEN_STOCK_POST,
        Capability.KITCHEN_PLAN_MANAGE,
        Capability.KITCHEN_PLAN_APPROVE,
        Capability.KITCHEN_PURCHASE_MANAGE,
        Capability.KITCHEN_PURCHASE_APPROVE,
        Capability.KITCHEN_ISSUE_POST,
        Capability.KITCHEN_CONSUMPTION_POST,
        Capability.KITCHEN_WASTAGE_POST,
        Capability.KITCHEN_REPORT_VIEW,
        Capability.KITCHEN_REPORT_EXPORT,
        Capability.KITCHEN_AUDIT_VIEW,
    }
)

_KITCHEN_STORE_CAPABILITIES = frozenset(
    {
        Capability.KITCHEN_VIEW,
        Capability.KITCHEN_INGREDIENT_MANAGE,
        Capability.KITCHEN_STOCK_VIEW,
        Capability.KITCHEN_STOCK_POST,
        Capability.KITCHEN_PURCHASE_MANAGE,
        Capability.KITCHEN_ISSUE_POST,
        Capability.KITCHEN_REPORT_VIEW,
    }
)

_KITCHEN_ACCOUNTANT_CAPABILITIES = frozenset(
    {
        Capability.KITCHEN_VIEW,
        Capability.KITCHEN_STOCK_VIEW,
        Capability.KITCHEN_PURCHASE_APPROVE,
        Capability.KITCHEN_REPORT_VIEW,
        Capability.KITCHEN_REPORT_EXPORT,
        Capability.KITCHEN_AUDIT_VIEW,
    }
)

_KITCHEN_VIEWER_CAPABILITIES = frozenset(
    {
        Capability.KITCHEN_VIEW,
        Capability.KITCHEN_STOCK_VIEW,
        Capability.KITCHEN_REPORT_VIEW,
    }
)

_HOSTEL_CAPABILITIES = frozenset(
    {
        Capability.HOSTEL_VIEW,
        Capability.HOSTEL_SEAT_MANAGE,
        Capability.HOSTEL_ALLOCATE,
        Capability.HOSTEL_REPORT_VIEW,
    }
)

# Hostel staff own joining plans as well as seat inventory. Kitchen access
# stays with kitchen personas; institution admin keeps only the base hostel
# capabilities (see the explicit admin template entries below).
_HOSTEL_PLAN_CAPABILITIES = frozenset(
    {
        Capability.HOSTEL_PLAN_VIEW,
        Capability.HOSTEL_PLAN_MANAGE,
        Capability.HOSTEL_PLAN_PURCHASE,
        Capability.HOSTEL_PLAN_REPORT_VIEW,
    }
)
# Wardens record attendance and run guest check-in/check-out. Temporary bed
# approval is reserved for the hostel administrator persona.
_HOSTEL_WARDEN_OPERATIONS = frozenset(
    {
        Capability.HOSTEL_ATTENDANCE_VIEW,
        Capability.HOSTEL_ATTENDANCE_MARK,
        Capability.HOSTEL_GUEST_MANAGE,
        Capability.HOSTEL_BED_AVAILABILITY_VIEW,
    }
)
_HOSTEL_ADMIN_OPERATIONS = _HOSTEL_WARDEN_OPERATIONS | frozenset(
    {Capability.HOSTEL_BED_AVAILABILITY_APPROVE}
)
_HOSTEL_ADMIN_CAPABILITIES = (
    _HOSTEL_CAPABILITIES | _HOSTEL_PLAN_CAPABILITIES | _HOSTEL_ADMIN_OPERATIONS
)
_WARDEN_CAPABILITIES = (
    _HOSTEL_CAPABILITIES | _HOSTEL_PLAN_CAPABILITIES | _HOSTEL_WARDEN_OPERATIONS
)


def capabilities_for_modules(modules: frozenset) -> frozenset[Capability]:
    """All capabilities whose owning module is enabled — the ceiling."""
    bought = {str(m) for m in modules}
    return frozenset(c for c, mod in CAPABILITY_MODULE.items() if mod in bought)


ALL_CAPABILITIES: frozenset[Capability] = frozenset(Capability)

# persona -> capabilities. Values are the template default; per-user
# overrides (grants/revokes) are resolved at request time on top.
_ADMIN_OPERATIONS = frozenset(
    {
        Capability.STUDENT_VIEW,
        Capability.FACULTY_VIEW,
        Capability.USER_MANAGE,
        Capability.ACCESS_ASSIGN,
        Capability.SETTINGS_EDIT,
        Capability.REPORT_VIEW,
    }
)

TEMPLATES: dict[str, dict[str, frozenset[Capability]]] = {
    "solo_operator": {
        "principal": ALL_CAPABILITIES,
        "admin": ALL_CAPABILITIES,
        "hod": frozenset({Capability.TIMETABLE_PUBLISH, Capability.REPORT_VIEW}),
        "faculty": frozenset({Capability.ATTENDANCE_MARK, Capability.ATTENDANCE_VIEW}),
        "student": frozenset({Capability.ATTENDANCE_VIEW, Capability.TIMETABLE_VIEW}),
        "kitchen_manager": _KITCHEN_MANAGER_CAPABILITIES,
        "hostel_admin": _HOSTEL_ADMIN_CAPABILITIES,
        "store_keeper": _KITCHEN_STORE_CAPABILITIES,
        "accountant": _KITCHEN_ACCOUNTANT_CAPABILITIES,
        "viewer": _KITCHEN_VIEWER_CAPABILITIES,
        "warden": _WARDEN_CAPABILITIES,
    },
    "departmental": {
        "principal": ALL_CAPABILITIES,
        "admin": _ADMIN_OPERATIONS | _HOSTEL_CAPABILITIES | _KITCHEN_MANAGER_CAPABILITIES,
        "hod": frozenset(
            {
                Capability.TIMETABLE_PUBLISH,
                Capability.REPORT_VIEW,
                Capability.FACULTY_VIEW,
                Capability.LEAVE_APPROVE,
            }
        ),
        "faculty": frozenset(
            {
                Capability.ATTENDANCE_MARK,
                Capability.ATTENDANCE_VIEW,
                Capability.TIMETABLE_VIEW,
                Capability.SESSION_CREATE,
            }
        ),
        "registrar": frozenset(
            {Capability.EXAMS_SCHEDULE, Capability.ADMISSIONS_VERIFY, Capability.OFFICE_WORKFLOW}
        ),
        "accounts": frozenset({Capability.FEES_VIEW, Capability.FEES_RECONCILE}),
        "kitchen_manager": _KITCHEN_MANAGER_CAPABILITIES,
        "hostel_admin": _HOSTEL_ADMIN_CAPABILITIES,
        "store_keeper": _KITCHEN_STORE_CAPABILITIES,
        "accountant": _KITCHEN_ACCOUNTANT_CAPABILITIES,
        "viewer": _KITCHEN_VIEWER_CAPABILITIES,
        "warden": _WARDEN_CAPABILITIES,
    },
    "committee": {
        "principal": ALL_CAPABILITIES,
    },
}

# Committee template completes the picture: office split across people,
# no single operator holding everything except the principal.
TEMPLATES["committee"] = {
    "principal": ALL_CAPABILITIES,
    "admin": _ADMIN_OPERATIONS | _HOSTEL_CAPABILITIES | _KITCHEN_MANAGER_CAPABILITIES,
    "registrar": frozenset({Capability.ADMISSIONS_VERIFY, Capability.OFFICE_WORKFLOW}),
    "exam_cell": frozenset({Capability.EXAMS_SCHEDULE, Capability.EXAMS_VIEW}),
    "accounts": frozenset({Capability.FEES_VIEW, Capability.FEES_RECONCILE}),
    "hod": frozenset({Capability.TIMETABLE_PUBLISH, Capability.REPORT_VIEW}),
    "faculty": frozenset({Capability.ATTENDANCE_MARK, Capability.ATTENDANCE_VIEW}),
    "kitchen_manager": _KITCHEN_MANAGER_CAPABILITIES,
    "hostel_admin": _HOSTEL_ADMIN_CAPABILITIES,
    "store_keeper": _KITCHEN_STORE_CAPABILITIES,
    "accountant": _KITCHEN_ACCOUNTANT_CAPABILITIES,
    "viewer": _KITCHEN_VIEWER_CAPABILITIES,
    "warden": _WARDEN_CAPABILITIES,
}


def default_capabilities(template: str, persona: str) -> frozenset[Capability]:
    """Template default for a persona; unknown persona/template -> empty (fail closed)."""
    return TEMPLATES.get(template, {}).get(persona, frozenset())


PERSONAS: frozenset[str] = frozenset(
    {
        "principal",
        "admin",
        "hod",
        "faculty",
        "student",
        "registrar",
        "accounts",
        "exam_cell",
        "watchman",
        "kitchen_manager",
        "hostel_admin",
        "store_keeper",
        "accountant",
        "viewer",
        "warden",
    }
)
"""Person-types a tenant operator can toggle — user.role values plus office personas."""


def resolve_capabilities(
    *,
    template: str,
    persona: str,
    modules: frozenset,
    overrides: dict[str, bool] | None = None,
) -> frozenset[Capability]:
    """Effective capabilities: template default ∩ module ceiling, then overrides.

    The module ceiling is the hard limit: a persona cannot hold a capability
    whose module the tenant did not buy, even if a template grants it.
    """
    ceiling = capabilities_for_modules(modules)
    base = default_capabilities(template, persona) & ceiling
    if not overrides:
        return base
    result = set(base)
    for cap, allowed in overrides.items():
        try:
            kind = Capability(cap)
        except ValueError:
            continue
        if allowed:
            if kind in ceiling:
                result.add(kind)
        else:
            result.discard(kind)
    return frozenset(result)


def persona_matrix(
    *,
    template: str,
    modules: frozenset,
    overrides: dict[tuple[str, str], bool] | None = None,
) -> dict[str, dict[str, bool]]:
    """{persona: {capability: allowed}} — the platform edit surface."""
    overrides = overrides or {}
    out: dict[str, dict[str, bool]] = {}
    for persona in sorted(PERSONAS):
        per_persona = {cap: allowed for (p, cap), allowed in overrides.items() if p == persona}
        effective = resolve_capabilities(
            template=template, persona=persona, modules=modules, overrides=per_persona
        )
        out[persona] = {c.value: (c in effective) for c in Capability}
    return out


__all__ = [
    "ALL_CAPABILITIES",
    "CAPABILITY_MODULE",
    "PERSONAS",
    "Capability",
    "TEMPLATES",
    "capabilities_for_modules",
    "default_capabilities",
    "persona_matrix",
    "resolve_capabilities",
]
