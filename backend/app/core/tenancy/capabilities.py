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
    Capability.IDCARD_VIEW: "id_cards",
    Capability.IDCARD_ISSUE: "id_cards",
    Capability.IDCARD_MANAGE: "id_cards",
    Capability.RFID_INVENTORY: "rfid_access",
    Capability.RFID_ASSIGN: "rfid_access",
    Capability.RFID_SUSPEND: "rfid_access",
    Capability.RFID_REISSUE: "rfid_access",
    Capability.RFID_RETIRE: "rfid_access",
    Capability.RFID_LOOKUP: "rfid_access",
    Capability.RFID_SIMULATE: "rfid_access",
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
        "admin": ALL_CAPABILITIES,
        "hod": frozenset({Capability.TIMETABLE_PUBLISH, Capability.REPORT_VIEW}),
        "faculty": frozenset({Capability.ATTENDANCE_MARK, Capability.ATTENDANCE_VIEW}),
        "student": frozenset({Capability.ATTENDANCE_VIEW, Capability.TIMETABLE_VIEW}),
    },
    "departmental": {
        "principal": ALL_CAPABILITIES,
        "admin": frozenset(
            {
                Capability.STUDENT_VIEW,
                Capability.FACULTY_VIEW,
                Capability.USER_MANAGE,
                Capability.SETTINGS_EDIT,
                Capability.REPORT_VIEW,
                *_CARD_OPERATIONS,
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
    "admin": frozenset(
        {
            Capability.STUDENT_VIEW,
            Capability.USER_MANAGE,
            Capability.SETTINGS_EDIT,
            Capability.REPORT_VIEW,
            *_CARD_OPERATIONS,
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


PERSONAS: frozenset[str] = frozenset(
    {"principal", "admin", "hod", "faculty", "student", "registrar", "accounts", "exam_cell", "watchman"}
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
    "DEFAULT_TEMPLATE",
    "TEMPLATES",
    "capabilities_for_modules",
    "default_capabilities",
    "persona_matrix",
    "resolve_capabilities",
    "template_for_config",
]
