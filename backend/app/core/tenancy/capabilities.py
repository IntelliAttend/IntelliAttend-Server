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
}


def capabilities_for_modules(modules: frozenset) -> frozenset[Capability]:
    """All capabilities whose owning module is enabled — the ceiling."""
    bought = {str(m) for m in modules}
    return frozenset(c for c, mod in CAPABILITY_MODULE.items() if mod in bought)


ALL_CAPABILITIES: frozenset[Capability] = frozenset(Capability)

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
            }
        ),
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
        }
    ),
    "registrar": frozenset({Capability.ADMISSIONS_VERIFY, Capability.OFFICE_WORKFLOW}),
    "exam_cell": frozenset({Capability.EXAMS_SCHEDULE, Capability.EXAMS_VIEW}),
    "accounts": frozenset({Capability.FEES_VIEW, Capability.FEES_RECONCILE}),
    "hod": frozenset({Capability.TIMETABLE_PUBLISH, Capability.REPORT_VIEW}),
    "faculty": frozenset({Capability.ATTENDANCE_MARK, Capability.ATTENDANCE_VIEW}),
}


def default_capabilities(template: str, persona: str) -> frozenset[Capability]:
    """Template default for a persona; unknown persona/template -> empty (fail closed)."""
    return TEMPLATES.get(template, {}).get(persona, frozenset())


__all__ = [
    "ALL_CAPABILITIES",
    "CAPABILITY_MODULE",
    "Capability",
    "TEMPLATES",
    "capabilities_for_modules",
    "default_capabilities",
]
