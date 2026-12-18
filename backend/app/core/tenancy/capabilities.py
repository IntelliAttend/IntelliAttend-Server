"""Capability registry — what a role may do inside one institution.

Capabilities, not role names (P7, CONTEXT.md rule 7): routes and UI gate on
`attendance.mark`, never on `role == "faculty"`. A role is a named bundle of
capabilities, seeded from a template and overridden per user.

Templates are seed presets, not code paths: `solo_operator` (one person does
everything), `departmental` (typical college), `committee` (office split).
The DB stores only per-user overrides; granting here changes what a login
sees via `me/context` without any deployment.

.. note::

   **This vocabulary is on its way out.** It duplicated the RBAC
   `Permission` enum with a coarser alias for each one, and — because no
   route ever checked a capability — the two drifted: `admissions.verify`
   and `office.workflow` were mapped to a module named ``office`` that is
   not a module at all, so they were unreachable under any configuration.

   `Permission` is now the single enforcement vocabulary, and
   `PERMISSION_MODULE` in `app.core.rbac.permissions` is the single module
   mapping. This module keeps the alias table so the platform console and
   the older clients can still speak the coarse vocabulary, and so the
   mapping is not lost in the rename.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from app.core.rbac.permissions import PERMISSION_MODULE, Permission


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
    # Identity cards + physical RFID credentials (see C:\Dev\todolist.Md)
    IDCARD_VIEW = "idcard.view"
    IDCARD_ISSUE = "idcard.issue"
    IDCARD_MANAGE = "idcard.manage"
    RFID_INVENTORY = "rfid.inventory"
    RFID_ASSIGN = "rfid.assign"
    RFID_SUSPEND = "rfid.suspend"
    RFID_REISSUE = "rfid.reissue"
    RFID_RETIRE = "rfid.retire"
    RFID_LOOKUP = "rfid.lookup"
    RFID_SIMULATE = "rfid.simulate"
    EMPLOYEE_VIEW = "employee.view"
    EMPLOYEE_MANAGE = "employee.manage"
    EMPLOYEE_ONBOARDING = "employee.onboarding"


#: Each coarse capability is the alias of exactly one enforcement
#: permission. This is the single place the two vocabularies meet.
CAPABILITY_PERMISSION: dict[Capability, Permission] = {
    Capability.ATTENDANCE_MARK: Permission.ATTENDANCE_OVERRIDE,
    Capability.ATTENDANCE_VIEW: Permission.ATTENDANCE_VIEW,
    Capability.TIMETABLE_VIEW: Permission.TIMETABLE_VIEW,
    Capability.TIMETABLE_PUBLISH: Permission.TIMETABLE_PUBLISH,
    Capability.SESSION_CREATE: Permission.SESSION_CREATE,
    Capability.REPORT_VIEW: Permission.REPORT_VIEW,
    Capability.REPORT_EXPORT: Permission.REPORT_EXPORT,
    Capability.STUDENT_VIEW: Permission.STUDENT_VIEW,
    Capability.FACULTY_VIEW: Permission.FACULTY_VIEW,
    Capability.BOARD_DISPLAY: Permission.SMARTBOARD_VIEW,
    Capability.BOARD_UPDATE: Permission.SMARTBOARD_MANAGE,
    Capability.EXAMS_SCHEDULE: Permission.EXAM_SCHEDULE,
    Capability.EXAMS_VIEW: Permission.EXAM_VIEW,
    Capability.FEES_VIEW: Permission.FEE_VIEW,
    Capability.FEES_RECONCILE: Permission.FEE_MANAGE,
    Capability.ADMISSIONS_VERIFY: Permission.ADMISSION_APPROVE,
    Capability.OFFICE_WORKFLOW: Permission.WORKFLOW_ACT,
    Capability.NOTIFY_SEND: Permission.NOTIFICATION_SEND,
    Capability.LEAVE_APPROVE: Permission.LEAVE_APPROVE,
    Capability.SETTINGS_EDIT: Permission.CONFIG_UPDATE,
    Capability.USER_MANAGE: Permission.USER_UPDATE,
    Capability.IDCARD_VIEW: Permission.IDCARD_VIEW,
    Capability.IDCARD_ISSUE: Permission.IDCARD_ISSUE,
    Capability.IDCARD_MANAGE: Permission.IDCARD_MANAGE,
    Capability.RFID_INVENTORY: Permission.RFID_INVENTORY,
    Capability.RFID_ASSIGN: Permission.RFID_ASSIGN,
    Capability.RFID_SUSPEND: Permission.RFID_SUSPEND,
    Capability.RFID_REISSUE: Permission.RFID_REISSUE,
    Capability.RFID_RETIRE: Permission.RFID_RETIRE,
    Capability.RFID_LOOKUP: Permission.RFID_LOOKUP,
    Capability.RFID_SIMULATE: Permission.RFID_SIMULATE,
    Capability.EMPLOYEE_VIEW: Permission.EMPLOYEE_VIEW,
    Capability.EMPLOYEE_MANAGE: Permission.EMPLOYEE_UPDATE,
    Capability.EMPLOYEE_ONBOARDING: Permission.EMPLOYEE_ONBOARDING_APPROVE,
}


#: The module that owns each capability, derived from the permission it
#: aliases. Deriving it rather than declaring it is what fixed the
#: ``office`` bug: ``admissions.verify`` and ``office.workflow`` pointed at
#: a module named ``office``, which is not a module, so they sat outside
#: every ceiling and could never be granted - not even explicitly.
CAPABILITY_MODULE: dict[Capability, str] = {
    capability: PERMISSION_MODULE[permission]
    for capability, permission in CAPABILITY_PERMISSION.items()
}


def capabilities_for_modules(modules: frozenset) -> frozenset[Capability]:
    """All capabilities whose owning module is enabled — the ceiling."""
    bought = {str(m) for m in modules}
    return frozenset(c for c, mod in CAPABILITY_MODULE.items() if mod in bought)


ALL_CAPABILITIES: frozenset[Capability] = frozenset(Capability)

_CARD_CAPS = frozenset(
    {Capability.IDCARD_VIEW, Capability.IDCARD_ISSUE, Capability.IDCARD_MANAGE}
)
_RFID_CAPS = frozenset(
    {
        Capability.RFID_INVENTORY,
        Capability.RFID_ASSIGN,
        Capability.RFID_SUSPEND,
        Capability.RFID_REISSUE,
        Capability.RFID_RETIRE,
        Capability.RFID_LOOKUP,
        Capability.RFID_SIMULATE,
    }
)
_CARD_OPERATIONS = _CARD_CAPS | _RFID_CAPS

# persona -> capabilities. Values are the template default; per-user
# overrides (grants/revokes) are resolved at request time on top.
TEMPLATES: dict[str, dict[str, frozenset[Capability]]] = {
    "solo_operator": {
        "principal": ALL_CAPABILITIES,
        "dean": ALL_CAPABILITIES,
        "admin": ALL_CAPABILITIES,
        "hod": frozenset({Capability.TIMETABLE_PUBLISH, Capability.REPORT_VIEW}),
        "faculty": frozenset({Capability.ATTENDANCE_MARK, Capability.ATTENDANCE_VIEW}),
        "student": frozenset({Capability.ATTENDANCE_VIEW, Capability.TIMETABLE_VIEW}),
    },
    "departmental": {
        "principal": ALL_CAPABILITIES,
        "dean": ALL_CAPABILITIES - frozenset({Capability.STUDENT_VIEW, Capability.USER_MANAGE}),
        "admin": frozenset(
            {
                Capability.STUDENT_VIEW,
                Capability.FACULTY_VIEW,
                Capability.USER_MANAGE,
                Capability.SETTINGS_EDIT,
                Capability.REPORT_VIEW,
                *_CARD_OPERATIONS,
                Capability.EMPLOYEE_VIEW,
                Capability.EMPLOYEE_MANAGE,
                Capability.EMPLOYEE_ONBOARDING,
            }
        ),
        "hod": frozenset(
            {
                Capability.TIMETABLE_PUBLISH,
                Capability.REPORT_VIEW,
                Capability.FACULTY_VIEW,
                Capability.LEAVE_APPROVE,
                Capability.IDCARD_VIEW,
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
        "watchman": frozenset({Capability.RFID_LOOKUP}),
    },
    "committee": {
        "principal": ALL_CAPABILITIES,
    },
}

# Committee template completes the picture: office split across people,
# no single operator holding everything except the principal.
TEMPLATES["committee"] = {
    "principal": ALL_CAPABILITIES,
    "dean": ALL_CAPABILITIES - frozenset({Capability.STUDENT_VIEW, Capability.USER_MANAGE}),
    "admin": frozenset(
        {
            Capability.STUDENT_VIEW,
            Capability.USER_MANAGE,
            Capability.SETTINGS_EDIT,
            Capability.REPORT_VIEW,
            *_CARD_OPERATIONS,
            Capability.EMPLOYEE_VIEW,
            Capability.EMPLOYEE_MANAGE,
            Capability.EMPLOYEE_ONBOARDING,
        }
    ),
    "registrar": frozenset(
        {Capability.ADMISSIONS_VERIFY, Capability.OFFICE_WORKFLOW, Capability.IDCARD_ISSUE}
    ),
    "exam_cell": frozenset({Capability.EXAMS_SCHEDULE, Capability.EXAMS_VIEW}),
    "accounts": frozenset({Capability.FEES_VIEW, Capability.FEES_RECONCILE}),
    "hod": frozenset(
        {Capability.TIMETABLE_PUBLISH, Capability.REPORT_VIEW, Capability.IDCARD_VIEW}
    ),
    "faculty": frozenset({Capability.ATTENDANCE_MARK, Capability.ATTENDANCE_VIEW}),
    "watchman": frozenset({Capability.RFID_LOOKUP}),
}


DEFAULT_TEMPLATE = "departmental"


def template_for_config(config: dict | None) -> str:
    """Resolve a tenant's capability template from module config.

    Unknown or missing values fall back to the documented default so a bad
    override can never widen permissions.
    """
    value = (config or {}).get("capability_template")
    return value if value in TEMPLATES else DEFAULT_TEMPLATE


def default_capabilities(template: str, persona: str) -> frozenset[Capability]:
    """Template default for a persona; unknown persona/template -> empty (fail closed)."""
    return TEMPLATES.get(template, {}).get(persona, frozenset())


async def effective_template(session: Any, institution_id: str | None) -> str:
    """The tenant's stored authority preset, or the safe default.

    One resolver for every reader — the platform matrix, `me/context` and
    `me/capabilities`. A bad or missing setting must never change behaviour
    silently into a different preset, so unknown values fall back to
    ``departmental``.
    """
    if not institution_id:
        return "departmental"
    try:
        from app.core.settings import resolve_setting
        from app.core.tenancy.context import tenant_scope

        # Readers include platform services, which run with no tenant context.
        # Supply one explicitly so the settings read is scoped to this tenant.
        with tenant_scope(institution_id, role="super_admin", status="platform"):
            value = await resolve_setting(
                session, "capability_template", institution_id=institution_id
            )
        return str(value) if value in TEMPLATES else "departmental"
    except Exception:
        return "departmental"


PERSONAS: frozenset[str] = frozenset(
    {
        "principal", "admin", "dean", "hod", "faculty", "student",
        "registrar", "accounts", "exam_cell", "watchman",
    }
)
"""Person-types a tenant operator can toggle — user.role values plus office personas."""

# Top authority first. Used for roll-up: when a persona is absent from an
# institution, its capabilities move to the nearest active ancestor.
PERSONA_ORDER: tuple[str, ...] = (
    "principal",
    "admin", "dean", "registrar", "exam_cell", "accounts", "watchman",
    "hod",
    "faculty",
    "student",
)
PERSONA_PARENT: dict[str, str] = {
    "admin": "principal",
    "dean": "principal",
    "registrar": "principal",
    "exam_cell": "principal",
    "accounts": "principal",
    "watchman": "principal",
    "hod": "dean",
    "faculty": "hod",
    "student": "faculty",
}
TOP_PERSONA = "principal"

ROLE_PERSONA: dict[str, str] = {
    "admin": "admin",
    "principal": "principal",
    "dean": "dean",
    "hod": "hod",
    "faculty": "faculty",
    "student": "student",
    "watchman": "watchman",
}
"""Login role -> capability persona. Office personas are already role keys."""


def persona_for_role(role: str) -> str:
    """The persona a login role maps to in the capability matrix."""
    return ROLE_PERSONA.get(str(role), str(role))


def rollup_target(persona: str, present: dict[str, bool]) -> str:
    """Nearest active ancestor for an absent persona; always ends at principal."""
    parent = PERSONA_PARENT.get(persona, TOP_PERSONA)
    seen: set[str] = set()
    while parent in seen:
        return TOP_PERSONA
    seen.add(parent)
    while parent != TOP_PERSONA and not present.get(parent, False):
        parent = PERSONA_PARENT.get(parent, TOP_PERSONA)
        if parent in seen:
            return TOP_PERSONA
        seen.add(parent)
    return parent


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


def resolve_structure(
    *,
    template: str,
    modules: frozenset,
    presence: dict[str, bool] | None = None,
    overrides: dict[tuple[str, str], bool] | None = None,
) -> dict[str, frozenset[Capability]]:
    """Effective capabilities for every persona after role roll-up.

    A persona the operator marked ABSENT contributes nothing itself: its
    template capabilities move to the nearest active ancestor (ultimately the
    principal). So an institution with one authority concentrates every
    capability there, while an institution with a full office keeps them split.
    Personas not mentioned in `presence` are present, so nothing changes for
    institutions that have not configured their structure.
    """
    ceiling = capabilities_for_modules(modules)
    presence = presence or {}
    overrides = overrides or {}

    active = {p: bool(presence.get(p, True)) for p in PERSONA_ORDER}
    active[TOP_PERSONA] = True

    effective: dict[str, set[Capability]] = {
        p: set(default_capabilities(template, p) & ceiling) for p in PERSONA_ORDER
    }

    # Deepest first: an absent parent carries up everything already rolled
    # into it from its own absent children.
    for persona in reversed(PERSONA_ORDER):
        if persona == TOP_PERSONA or active[persona]:
            continue
        target = rollup_target(persona, active)
        effective[target] |= effective[persona]
        effective[persona] = set()

    for (persona, code), allowed in overrides.items():
        if persona not in effective or not active.get(persona, False):
            continue
        try:
            kind = Capability(code)
        except ValueError:
            continue
        if allowed:
            if kind in ceiling:
                effective[persona].add(kind)
        else:
            effective[persona].discard(kind)

    return {p: frozenset(caps) for p, caps in effective.items()}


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
    "PERSONA_ORDER",
    "PERSONA_PARENT",
    "TOP_PERSONA",
    "Capability",
    "DEFAULT_TEMPLATE",
    "TEMPLATES",
    "capabilities_for_modules",
    "default_capabilities",
    "persona_matrix",
    "resolve_capabilities",
    "template_for_config",
    "resolve_structure",
    "rollup_target",
]
