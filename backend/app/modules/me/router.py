"""Login is the projection target — me/capabilities is what the UI renders.

One authenticated request answers: what did this tenant buy (modules) and what
may this person do (capabilities). Platform operators get modules + empty
capabilities (their surface is /platform, not the tenant console).
"""

import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.capabilities import (
    TEMPLATES,
    persona_for_role,
    resolve_capabilities,
    resolve_structure,
)
from app.core.tenancy.repository import scope_select
from app.modules.platform.schemas import UpdateProfileRequest

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Me"])


@router.get("/api/v1/me/capabilities")
async def my_capabilities(ctx: AuthContext = Depends(authorize())):
    """Effective modules + capabilities for the signed-in person."""
    if ctx.role == "super_admin" and not ctx.institution_id:
        return {
            "tenant_id": None,
            "persona": "super_admin",
            "modules": [],
            "capabilities": [],
            "template": "platform",
        }
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})

    from app.core.tenancy.entitlements import effective_access_modes, effective_modules
    from app.models.institution_module import InstitutionModule
    from app.models.role_capability import RoleCapability

    factory = get_session_factory()
    try:
        async with factory() as session:
            try:
                rows = (
                    await session.execute(
                        scope_select(
                            select(InstitutionModule.module_code, InstitutionModule.enabled,
                                   InstitutionModule.expires_at, InstitutionModule.access_mode),
                            InstitutionModule,
                        ).where(InstitutionModule.institution_id == ctx.institution_id)
                    )
                ).all()
            except Exception as exc:  # pre-0114 schema (no access_mode)
                logger.warning(
                    "me/capabilities access_mode unavailable (%s); loading legacy columns",
                    exc,
                )
                try:
                    await session.rollback()
                except Exception:
                    pass
                rows = (
                    await session.execute(
                        scope_select(
                            select(InstitutionModule.module_code, InstitutionModule.enabled,
                                   InstitutionModule.expires_at),
                            InstitutionModule,
                        ).where(InstitutionModule.institution_id == ctx.institution_id)
                    )
                ).all()
            now = datetime.now(UTC)
            modules = effective_modules(rows, now=now)
            access_modes = effective_access_modes(rows, now=now)
            # The resolved institution role is the persona when the tenant has
            # defined one (e.g. exam_cell); otherwise derive from the legacy role.
            persona = ctx.persona or {"admin": "admin", "principal": "principal", "hod": "hod", "faculty": "faculty", "student": "student", "watchman": "watchman"}.get(ctx.role, ctx.role)
        overrides = {
            r.capability: bool(r.allowed)
            for r in (
                await session.execute(
                    scope_select(select(RoleCapability), RoleCapability).where(RoleCapability.institution_id == ctx.institution_id, RoleCapability.persona == persona)
                )
            ).scalars().all()
        }
        from app.core.tenancy.capabilities import effective_template

        template = await effective_template(session, ctx.institution_id)
        capabilities = resolve_capabilities(
            template=template, persona=persona, modules=modules, overrides=overrides
        )
    except Exception:
        # Pre-0052 schema (rollout window): template defaults, never 500.
        return {
            "tenant_id": ctx.institution_id,
            "persona": None,
            "modules": [],
            "capabilities": [],
            "template": "departmental",
            "schema": "pre-0052",
        }
    return {
        "tenant_id": ctx.institution_id,
        "persona": persona,
        "modules": sorted(str(m) for m in modules),
        "module_access": access_modes,
        "capabilities": sorted(str(c) for c in capabilities),
        "template": template,
    }


# A dashboard is a *declaration*, not a screen: the AdminPanel renders a card
# only when its module is effective. Turning a module off removes the card and
# the API gated by the same module at the same time.
DASHBOARDS = (
    {"id": "attendance", "label": "Attendance", "module": "attendance_core", "route": "/attendance"},
    {"id": "students", "label": "Students", "module": "attendance_core", "route": "/students"},
    {"id": "sessions", "label": "Sessions", "module": "attendance_core", "route": "/sessions"},
    {"id": "timetable", "label": "Timetable", "module": "attendance_core", "route": "/timetable"},
    {"id": "admissions", "label": "Admissions", "module": "admissions", "route": "/admissions"},
    {"id": "fees", "label": "Fees", "module": "fees", "route": "/fees"},
    {"id": "exams", "label": "Exams", "module": "examinations", "route": "/exams"},
    {"id": "reports", "label": "Reports", "module": "admin_console", "route": "/reports"},
    {"id": "report-catalog", "label": "Report Catalog", "module": "admin_console", "route": "/report-catalog"},
    {"id": "smartboards", "label": "SmartBoards", "module": "smartboard", "route": "/smartboards"},
    {"id": "media-push", "label": "Media Push", "module": "media_push", "route": "/smartboards/media-push"},
    {"id": "notifications", "label": "Notifications", "module": "notifications", "route": "/notifications"},
    {"id": "messaging", "label": "Messaging", "module": "notifications", "route": "/messaging"},
    {"id": "curriculum", "label": "Curriculum", "module": "syllabus", "route": "/curriculum"},
    {"id": "leaves", "label": "Leave Approvals", "module": "leaves", "route": "/leave"},
    {"id": "resources", "label": "Resources", "module": "resources", "route": "/resources"},
    {"id": "transport", "label": "Transport", "module": "transport", "route": "/transport"},
)




# Navigation registry: the single source of truth for the admin panel sidebar.
# The frontend builds its sidebar from this data (filtered by enabled modules,
# surfaces, capabilities, and permissions). No hardcoded menu on the client.
NAVIGATION = (
    # group, label, route, icon, module, allowed_axes, required_permissions
    # --- Infrastructure (Super Admins) ---
    {"group": "Platform", "label": "Dashboard", "route": "/dashboard/infrastructure", "icon": "layout-dashboard", "module": "admin_console", "capability": "user.manage", "axes": ["infra"], "perms": []},
    {"group": "Platform", "label": "Access & Modules", "route": "/dashboard/infrastructure/access", "icon": "key-round", "module": "admin_console", "capability": "settings.edit", "axes": ["infra"], "perms": []},
    {"group": "Platform", "label": "Platform Console", "route": "/dashboard/infrastructure/platform", "icon": "database", "module": "admin_console", "capability": "user.manage", "axes": ["infra"], "perms": ["tenant:view"]},
    {"group": "Platform", "label": "Setup & Customize", "route": "/dashboard/infrastructure/platform/setup", "icon": "sparkles", "module": "admin_console", "capability": "user.manage", "axes": ["infra"], "perms": ["tenant:view"]},
    {"group": "Platform", "label": "Platform (legacy)", "route": "/dashboard/infrastructure/platform/legacy", "icon": "layout-dashboard", "module": "admin_console", "capability": "user.manage", "axes": ["infra"], "perms": []},
    {"group": "Platform", "label": "Institutions", "route": "/dashboard/infrastructure/platform/legacy/institutions", "icon": "building-2", "module": "admin_console", "capability": "user.manage", "axes": ["infra"], "perms": []},
    {"group": "Platform", "label": "Onboard", "route": "/dashboard/infrastructure/platform/legacy/onboard", "icon": "building-2", "module": "admin_console", "capability": "user.manage", "axes": ["infra"], "perms": []},
    {"group": "Platform", "label": "Catalog", "route": "/dashboard/infrastructure/platform/legacy/catalog", "icon": "layers", "module": "admin_console", "capability": "user.manage", "axes": ["infra"], "perms": []},
    {"group": "Platform", "label": "Audit ledger", "route": "/dashboard/infrastructure/platform/legacy/audit", "icon": "fingerprint", "module": "admin_console", "capability": "user.manage", "axes": ["infra"], "perms": []},
    {"group": "Infrastructure", "label": "Infrastructure", "route": "/dashboard/infrastructure/rooms", "icon": "building-2", "module": "admin_console", "capability": "user.manage", "axes": ["infra"], "perms": ["room:view"]},
    {"group": "Infrastructure", "label": "Board Assignment", "route": "/dashboard/infrastructure/boards", "icon": "layers", "module": "admin_console", "capability": "board.display", "axes": ["infra"], "perms": ["smartboard:view"]},
    {"group": "Infrastructure", "label": "Security", "route": "/dashboard/infrastructure/security", "icon": "fingerprint", "module": "admin_console", "capability": "user.manage", "axes": ["infra"], "perms": ["audit:view"]},
    {"group": "Infrastructure", "label": "SmartBoards", "route": "/dashboard/infrastructure/smartboards", "icon": "monitor", "module": "smartboard", "capability": "board.display", "axes": ["infra"], "perms": ["smartboard:view"]},
    {"group": "Infrastructure", "label": "Updates", "route": "/dashboard/infrastructure/updates", "icon": "upload", "module": "admin_console", "capability": "board.update", "axes": ["infra"], "perms": ["smartboard:manage"]},
    {"group": "Infrastructure", "label": "Push Notifications", "route": "/dashboard/infrastructure/notifications", "icon": "bell", "module": "admin_console", "capability": "notify.send", "axes": ["infra"], "perms": ["notification:send"]},
    {"group": "Infrastructure", "label": "Timetable", "route": "/dashboard/infrastructure/timetable", "icon": "calendar", "module": "admin_console", "capability": "timetable.view", "axes": ["infra"], "perms": []},
    {"group": "Infrastructure", "label": "Calendar", "route": "/dashboard/infrastructure/calendar", "icon": "calendar-days", "module": "admin_console", "capability": "report.view", "axes": ["infra"], "perms": []},
    {"group": "Infrastructure", "label": "Exam Sessions", "route": "/dashboard/infrastructure/exam-sessions", "icon": "calendar-clock", "module": "admin_console", "capability": "exams.view", "axes": ["infra"], "perms": []},
    {"group": "Infrastructure", "label": "Exam Series", "route": "/dashboard/infrastructure/exam-series", "icon": "calendar-clock", "module": "admin_console", "capability": "exams.view", "axes": ["infra"], "perms": []},
    {"group": "Infrastructure", "label": "Authority Docs", "route": "/dashboard/infrastructure/authority-documents", "icon": "calendar-clock", "module": "admin_console", "capability": "report.view", "axes": ["infra"], "perms": []},
    {"group": "Infrastructure", "label": "Schedules", "route": "/dashboard/infrastructure/scheduled-actions", "icon": "clock", "module": "admin_console", "capability": "report.view", "axes": ["infra"], "perms": []},
    {"group": "Infrastructure", "label": "Planning Grids", "route": "/dashboard/infrastructure/planning-grids", "icon": "layers", "module": "admin_console", "capability": "report.view", "axes": ["infra"], "perms": []},
    {"group": "Infrastructure", "label": "Slots", "route": "/dashboard/infrastructure/slot-definitions", "icon": "clock", "module": "admin_console", "capability": "report.view", "axes": ["infra"], "perms": []},
    {"group": "Infrastructure", "label": "Resources", "route": "/dashboard/infrastructure/resources", "icon": "file-up", "module": "admin_console", "capability": "report.view", "axes": ["infra"], "perms": []},
    {"group": "Infrastructure", "label": "Storage", "route": "/dashboard/infrastructure/storage", "icon": "database", "module": "admin_console", "capability": "report.view", "axes": ["infra"], "perms": []},
    # --- Academic (Admins) ---
    {"group": "Academics", "label": "Dashboard", "route": "/dashboard/academic", "icon": "layout-dashboard", "module": "admin_console", "capability": "report.view", "axes": ["academic"], "perms": []},
    {"group": "Academics", "label": "Access & Modules", "route": "/dashboard/academic/access", "icon": "key-round", "module": "admin_console", "capability": "settings.edit", "axes": ["academic"], "perms": []},
    {"group": "Academics", "label": "SmartBoards", "route": "/dashboard/academic/smartboards", "icon": "monitor", "module": "smartboard", "capability": "board.display", "axes": ["academic"], "perms": ["smartboard:view"]},
    {"group": "Academics", "label": "Classes", "route": "/dashboard/academic/classes", "icon": "book-open", "module": "attendance_core", "capability": "student.view", "axes": ["academic"], "perms": []},
    {"group": "Academics", "label": "Students", "route": "/dashboard/academic/students", "icon": "users", "module": "attendance_core", "capability": "student.view", "axes": ["academic"], "perms": ["student:view"]},
    {"group": "Academics", "label": "Structure", "route": "/dashboard/academic/structure", "icon": "layers", "module": "admin_console", "capability": "user.manage", "axes": ["academic"], "perms": ["academic:view"]},
    {"group": "Academics", "label": "Admissions", "route": "/dashboard/academic/admissions", "icon": "file-plus-2", "module": "admissions", "capability": "admissions.verify", "axes": ["academic"], "perms": ["admission:submit"]},
    {"group": "Academics", "label": "Workflow", "route": "/dashboard/academic/workflow", "icon": "git-branch", "module": "admin_console", "capability": "office.workflow", "axes": ["academic"], "perms": ["workflow:view"]},
    {"group": "Academics", "label": "Documents", "route": "/dashboard/academic/documents", "icon": "file-text", "module": "admin_console", "capability": "office.workflow", "axes": ["academic"], "perms": ["workflow:view"]},
    {"group": "Academics", "label": "Fees", "route": "/dashboard/academic/fees", "icon": "wallet", "module": "fees", "capability": "fees.view", "axes": ["academic"], "perms": ["fee:view"]},
    {"group": "Academics", "label": "Report Catalog", "route": "/dashboard/academic/report-catalog", "icon": "table-2", "module": "admin_console", "capability": "report.view", "axes": ["academic"], "perms": ["report:view"]},
    {"group": "Academics", "label": "Exams", "route": "/dashboard/academic/exams", "icon": "clipboard-check", "module": "examinations", "capability": "exams.view", "axes": ["academic"], "perms": ["exam:view"]},
    {"group": "Academics", "label": "Exit / TC", "route": "/dashboard/academic/transfers", "icon": "file-badge", "module": "admin_console", "capability": "report.view", "axes": ["academic"], "perms": ["tc:submit"]},
    {"group": "Academics", "label": "Withdrawal", "route": "/dashboard/academic/withdrawal", "icon": "user-x", "module": "admin_console", "capability": "report.view", "axes": ["academic"], "perms": ["withdrawal:view"]},
    {"group": "Academics", "label": "Progression", "route": "/dashboard/academic/progression", "icon": "graduation-cap", "module": "admin_console", "capability": "report.view", "axes": ["academic"], "perms": ["promotion:approve"]},
    {"group": "Academics", "label": "Academics", "route": "/dashboard/academic/academics", "icon": "award", "module": "admin_console", "capability": "report.view", "axes": ["academic"], "perms": ["academic:view"]},
    {"group": "Academics", "label": "Discipline", "route": "/dashboard/academic/discipline", "icon": "shield-alert", "module": "admin_console", "capability": "report.view", "axes": ["academic"], "perms": ["discipline:view"]},
    {"group": "Academics", "label": "Messaging", "route": "/dashboard/academic/messaging", "icon": "message-square", "module": "notifications", "capability": "notify.send", "axes": ["academic"], "perms": ["notification:view"]},
    {"group": "Academics", "label": "Transport", "route": "/dashboard/academic/transport", "icon": "bus", "module": "transport", "capability": "report.view", "axes": ["academic"], "perms": []},
    {"group": "Academics", "label": "Integrations", "route": "/dashboard/academic/integrations", "icon": "key-round", "module": "admin_console", "capability": "report.view", "axes": ["academic"], "perms": ["integration:view"]},
    {"group": "Academics", "label": "Faculty", "route": "/dashboard/academic/faculty", "icon": "user-square-2", "module": "attendance_core", "capability": "faculty.view", "axes": ["academic"], "perms": ["faculty:view"]},
    {"group": "Academics", "label": "Curriculum", "route": "/dashboard/academic/curriculum", "icon": "book-open", "module": "syllabus", "capability": "curriculum.view", "axes": ["academic"], "perms": ["curriculum:view"]},
    {"group": "Academics", "label": "Timetable", "route": "/dashboard/academic/timetable", "icon": "calendar", "module": "attendance_core", "capability": "timetable.view", "axes": ["academic"], "perms": []},
    {"group": "Academics", "label": "Calendar", "route": "/dashboard/academic/calendar", "icon": "calendar-days", "module": "attendance_core", "capability": "report.view", "axes": ["academic"], "perms": []},
    {"group": "Academics", "label": "Exam Sessions", "route": "/dashboard/academic/exam-sessions", "icon": "calendar-clock", "module": "examinations", "capability": "exams.view", "axes": ["academic"], "perms": []},
    {"group": "Academics", "label": "Exam Series", "route": "/dashboard/academic/exam-series", "icon": "calendar-clock", "module": "examinations", "capability": "exams.view", "axes": ["academic"], "perms": []},
    {"group": "Academics", "label": "Authority Docs", "route": "/dashboard/academic/authority-documents", "icon": "calendar-clock", "module": "admin_console", "capability": "report.view", "axes": ["academic"], "perms": []},
    {"group": "Academics", "label": "Schedules", "route": "/dashboard/academic/scheduled-actions", "icon": "clock", "module": "admin_console", "capability": "report.view", "axes": ["academic"], "perms": []},
    {"group": "Academics", "label": "Planning Grids", "route": "/dashboard/academic/planning-grids", "icon": "layers", "module": "admin_console", "capability": "report.view", "axes": ["academic"], "perms": []},
    {"group": "Academics", "label": "Slots", "route": "/dashboard/academic/slot-definitions", "icon": "clock", "module": "attendance_core", "capability": "report.view", "axes": ["academic"], "perms": []},
    {"group": "Academics", "label": "Sessions", "route": "/dashboard/academic/sessions", "icon": "history", "module": "attendance_core", "capability": "session.create", "axes": ["academic"], "perms": ["session:view"]},
    {"group": "Academics", "label": "Attendance", "route": "/dashboard/academic/attendance", "icon": "bar-chart-3", "module": "attendance_core", "capability": "attendance.view", "axes": ["academic"], "perms": ["attendance:view"]},
    {"group": "Academics", "label": "Leave Approvals", "route": "/dashboard/academic/leave", "icon": "calendar-clock", "module": "leaves", "capability": "leave.approve", "axes": ["academic"], "perms": ["leave:approve"]},
    {"group": "Academics", "label": "Reports", "route": "/dashboard/academic/reports", "icon": "file-spreadsheet", "module": "admin_console", "capability": "report.view", "axes": ["academic"], "perms": ["report:view"]},
    # --- Faculty Self-Service ---
    {"group": "Faculty", "label": "Dashboard", "route": "/dashboard/faculty", "icon": "layout-dashboard", "module": "attendance_core", "capability": "faculty.view", "axes": ["faculty"], "perms": []},
    {"group": "Faculty", "label": "Access & Modules", "route": "/dashboard/faculty/access", "icon": "key-round", "module": "attendance_core", "capability": "settings.edit", "axes": ["faculty"], "perms": []},
    {"group": "Faculty", "label": "My Students", "route": "/dashboard/faculty/students", "icon": "users", "module": "attendance_core", "capability": "student.view", "axes": ["faculty"], "perms": []},
    {"group": "Faculty", "label": "Absentees", "route": "/dashboard/faculty/absentees", "icon": "user-x", "module": "attendance_core", "capability": "attendance.view", "axes": ["faculty"], "perms": []},
    {"group": "Faculty", "label": "Timetable", "route": "/dashboard/faculty/timetable", "icon": "calendar", "module": "attendance_core", "capability": "timetable.view", "axes": ["faculty"], "perms": []},
    {"group": "Faculty", "label": "Sessions", "route": "/dashboard/faculty/sessions", "icon": "history", "module": "attendance_core", "capability": "session.create", "axes": ["faculty"], "perms": []},
    {"group": "Faculty", "label": "Attendance", "route": "/dashboard/faculty/attendance", "icon": "bar-chart-3", "module": "attendance_core", "capability": "attendance.mark", "axes": ["faculty"], "perms": []},
    {"group": "Faculty", "label": "Curriculum", "route": "/dashboard/faculty/curriculum", "icon": "book-open", "module": "attendance_core", "capability": "curriculum.view", "axes": ["faculty"], "perms": []},
    {"group": "Faculty", "label": "My Resources", "route": "/dashboard/faculty/resources", "icon": "file-up", "module": "attendance_core", "capability": "report.view", "axes": ["faculty"], "perms": []},
    {"group": "Faculty", "label": "Reports", "route": "/dashboard/faculty/reports", "icon": "bar-chart-3", "module": "attendance_core", "capability": "report.view", "axes": ["faculty"], "perms": []},
    {"group": "Faculty", "label": "Apply Leave", "route": "/dashboard/faculty/leave", "icon": "calendar-clock", "module": "attendance_core", "capability": "leave.approve", "axes": ["faculty"], "perms": []},
    {"group": "Faculty", "label": "Support", "route": "/dashboard/faculty/support", "icon": "help-circle", "module": "attendance_core", "capability": "report.view", "axes": ["faculty"], "perms": []},
    # --- Student Self-Service ---
    {"group": "Student", "label": "Dashboard", "route": "/dashboard/student", "icon": "layout-dashboard", "module": "student_app", "capability": "student.view", "axes": ["student"], "perms": []},
    {"group": "Student", "label": "Access & Modules", "route": "/dashboard/student/access", "icon": "key-round", "module": "student_app", "capability": "settings.edit", "axes": ["student"], "perms": []},
    {"group": "Student", "label": "Curriculum", "route": "/dashboard/student/curriculum", "icon": "book-open", "module": "student_app", "capability": "curriculum.view", "axes": ["student"], "perms": []},
    {"group": "Student", "label": "Resources", "route": "/dashboard/student/resources", "icon": "file-up", "module": "student_app", "capability": "report.view", "axes": ["student"], "perms": []},
    {"group": "Student", "label": "Timetable", "route": "/dashboard/student/timetable", "icon": "calendar", "module": "student_app", "capability": "timetable.view", "axes": ["student"], "perms": []},
    {"group": "Student", "label": "Attendance", "route": "/dashboard/student/attendance", "icon": "bar-chart-3", "module": "student_app", "capability": "attendance.view", "axes": ["student"], "perms": []},
    {"group": "Student", "label": "Apply Leave", "route": "/dashboard/student/leave", "icon": "calendar-clock", "module": "student_app", "capability": "leave.approve", "axes": ["student"], "perms": []},
    {"group": "Student", "label": "Notifications", "route": "/dashboard/student/notifications", "icon": "bell", "module": "student_app", "capability": "notify.send", "axes": ["student"], "perms": []},
    {"group": "Student", "label": "Progress", "route": "/dashboard/student/progress", "icon": "bar-chart-3", "module": "student_app", "capability": "report.view", "axes": ["student"], "perms": []},
    # --- HOD ---
    {"group": "HOD", "label": "Dashboard", "route": "/dashboard/hod", "icon": "layout-dashboard", "module": "attendance_core", "capability": "faculty.view", "axes": ["hod"], "perms": []},
    {"group": "HOD", "label": "Access & Modules", "route": "/dashboard/hod/access", "icon": "key-round", "module": "attendance_core", "capability": "settings.edit", "axes": ["hod"], "perms": []},
    {"group": "HOD", "label": "Department Students", "route": "/dashboard/hod/students", "icon": "users", "module": "attendance_core", "capability": "student.view", "axes": ["hod"], "perms": ["student:view"]},
    {"group": "HOD", "label": "Department Faculty", "route": "/dashboard/hod/faculty", "icon": "user-square-2", "module": "attendance_core", "capability": "faculty.view", "axes": ["hod"], "perms": ["faculty:view"]},
    {"group": "HOD", "label": "Leave Approvals", "route": "/dashboard/hod/leave", "icon": "calendar-clock", "module": "attendance_core", "capability": "leave.approve", "axes": ["hod"], "perms": ["leave:approve"]},
    {"group": "HOD", "label": "Allocation", "route": "/dashboard/hod/allocation", "icon": "clipboard-list", "module": "attendance_core", "capability": "report.view", "axes": ["hod"], "perms": []},
    {"group": "HOD", "label": "Sessions", "route": "/dashboard/hod/sessions", "icon": "history", "module": "attendance_core", "capability": "session.create", "axes": ["hod"], "perms": ["session:view"]},
    {"group": "HOD", "label": "Reports", "route": "/dashboard/hod/reports", "icon": "bar-chart-3", "module": "attendance_core", "capability": "report.view", "axes": ["hod"], "perms": ["report:view"]},
    {"group": "HOD", "label": "Curriculum", "route": "/dashboard/hod/curriculum", "icon": "book-open", "module": "attendance_core", "capability": "curriculum.view", "axes": ["hod"], "perms": ["curriculum:view"]},
    {"group": "HOD", "label": "Timetable", "route": "/dashboard/hod/timetable", "icon": "calendar", "module": "attendance_core", "capability": "timetable.view", "axes": ["hod"], "perms": []},
    {"group": "HOD", "label": "Calendar", "route": "/dashboard/hod/calendar", "icon": "calendar-days", "module": "attendance_core", "capability": "report.view", "axes": ["hod"], "perms": []},
    {"group": "HOD", "label": "Push Notifications", "route": "/dashboard/hod/notifications", "icon": "bell", "module": "attendance_core", "capability": "notify.send", "axes": ["hod"], "perms": ["notification:send"]},
    {"group": "HOD", "label": "SmartBoards", "route": "/dashboard/hod/smartboards", "icon": "monitor", "module": "attendance_core", "capability": "board.display", "axes": ["hod"], "perms": ["smartboard:view"]},
    # --- Principal / Oversight ---
    {"group": "Oversight", "label": "Dashboard", "route": "/dashboard/oversight", "icon": "layout-dashboard", "module": "admin_console", "capability": "report.view", "axes": ["oversight"], "perms": []},
    {"group": "Oversight", "label": "Access & Modules", "route": "/dashboard/oversight/access", "icon": "key-round", "module": "admin_console", "capability": "settings.edit", "axes": ["oversight"], "perms": []},
    {"group": "Oversight", "label": "All Departments", "route": "/dashboard/oversight/departments", "icon": "building-2", "module": "admin_console", "capability": "user.manage", "axes": ["oversight"], "perms": ["department:view"]},
    {"group": "Oversight", "label": "All Faculty", "route": "/dashboard/oversight/faculty", "icon": "user-square-2", "module": "admin_console", "capability": "faculty.view", "axes": ["oversight"], "perms": ["faculty:view"]},
    {"group": "Oversight", "label": "Leave Approvals", "route": "/dashboard/oversight/leave", "icon": "calendar-clock", "module": "admin_console", "capability": "leave.approve", "axes": ["oversight"], "perms": ["leave:approve"]},
    {"group": "Oversight", "label": "All Students", "route": "/dashboard/oversight/students", "icon": "users", "module": "admin_console", "capability": "student.view", "axes": ["oversight"], "perms": ["student:view"]},
    {"group": "Oversight", "label": "Sessions", "route": "/dashboard/oversight/sessions", "icon": "history", "module": "admin_console", "capability": "session.create", "axes": ["oversight"], "perms": ["session:view"]},
    {"group": "Oversight", "label": "Reports", "route": "/dashboard/oversight/reports", "icon": "bar-chart-3", "module": "admin_console", "capability": "report.view", "axes": ["oversight"], "perms": ["report:view"]},
    {"group": "Oversight", "label": "Classes", "route": "/dashboard/oversight/classes", "icon": "layers", "module": "admin_console", "capability": "report.view", "axes": ["oversight"], "perms": []},
    {"group": "Oversight", "label": "Calendar", "route": "/dashboard/oversight/calendar", "icon": "calendar-days", "module": "admin_console", "capability": "report.view", "axes": ["oversight"], "perms": []},
    {"group": "Oversight", "label": "Curriculum", "route": "/dashboard/oversight/curriculum", "icon": "book-open", "module": "admin_console", "capability": "curriculum.view", "axes": ["oversight"], "perms": ["curriculum:view"]},
    {"group": "Oversight", "label": "Allocation", "route": "/dashboard/oversight/allocation", "icon": "clipboard-list", "module": "admin_console", "capability": "report.view", "axes": ["oversight"], "perms": []},
    {"group": "Oversight", "label": "SmartBoards", "route": "/dashboard/oversight/smartboards", "icon": "monitor", "module": "admin_console", "capability": "board.display", "axes": ["oversight"], "perms": ["smartboard:view"]},
    {"group": "Oversight", "label": "Security Events", "route": "/dashboard/oversight/security", "icon": "shield-alert", "module": "admin_console", "capability": "user.manage", "axes": ["oversight"], "perms": []},
    {"group": "Oversight", "label": "Push Notifications", "route": "/dashboard/oversight/notifications", "icon": "bell", "module": "admin_console", "capability": "notify.send", "axes": ["oversight"], "perms": ["notification:send"]},
    {"group": "Oversight", "label": "Settings", "route": "/dashboard/oversight/settings", "icon": "settings", "module": "admin_console", "capability": "settings.edit", "axes": ["oversight"], "perms": []},
)

def _infer_plan(modules: frozenset) -> str:
    """Backwards-compatible alias; the shared resolver lives in entitlements."""
    from app.core.tenancy.entitlements import infer_plan

    return infer_plan(modules)


async def _load_institution(session: Any, institution_id: str) -> Any:
    """Load the institution row, tolerant of a database that predates 0114.

    ``select(Institution)`` selects every mapped column, including
    ``entitlement_version`` (added in 0114). A database that has not been
    migrated to 0114 therefore raises on the whole row. Fall back to the
    columns that do exist so identity context still loads; callers must read
    newer columns defensively (``getattr(row, "entitlement_version", 1)``).
    """
    from app.models.institution import Institution

    try:
        return (
            await session.execute(
                select(Institution).where(Institution.id == institution_id)
            )
        ).scalar_one_or_none()
    except Exception as exc:  # pre-0114 schema (no entitlement_version)
        msg = str(exc).lower()
        if "does not exist" not in msg and "no such table" not in msg:
            raise
        logger.warning(
            "Institution row unreadable on this schema (%s); loading legacy columns",
            exc,
        )
        try:
            await session.rollback()
        except Exception:
            pass
        legacy_columns = [
            column
            for column in Institution.__table__.columns
            if column.name != "entitlement_version"
        ]
        return (
            await session.execute(
                select(*legacy_columns).where(Institution.id == institution_id)
            )
        ).first()


@router.get("/api/v1/me/context")
async def my_context(ctx: AuthContext = Depends(authorize())):
    """The single UI source of truth: identity, plan, modules, rights, dashboards.

    The AdminPanel builds its sidebar, dashboard cards and action gates from
    this response. It must never hard-code a module/role decision.
    """
    if ctx.role == "super_admin" and not ctx.institution_id:
        return {
            "tenant_id": None,
            "role": "super_admin",
            "persona": "super_admin",
            "plan": "platform",
            "modules": [],
            "capabilities": [],
            "permissions": sorted(ctx.permissions),
            "template": "platform",
            "role_definition": None,
            "role_axis": None,
            "dashboards": [],
            "navigation": list(NAVIGATION),
        }
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})

    from app.core.settings import get_setting
    from app.core.tenancy.entitlements import effective_access_modes, effective_modules
    from app.models.institution import Institution
    from app.models.institution_module import InstitutionModule
    from app.models.role_capability import RoleCapability

    factory = get_session_factory()
    institution = None
    surfaces: list[dict] = []
    try:
        async with factory() as session:
            inst = await _load_institution(session, ctx.institution_id)
            if inst is not None:
                institution = {
                    "id": inst.id,
                    "name": inst.name,
                    "legal_name": inst.legal_name,
                    "display_name": inst.display_name,
                    "code": inst.code,
                    "slug": inst.slug,
                    "institution_type": inst.institution_type,
                    "archetype": await get_setting("tenant_archetype", session=session),
                    "working_days": await get_setting("working_days", session=session),
                    **{
                        f"label_{name}": await get_setting(f"label_{name}", session=session)
                        for name in ("department", "program", "section", "term")
                    },
                    "affiliation_board": inst.affiliation_board,
                    "affiliation_code": inst.affiliation_code,
                    "address_line1": inst.address_line1,
                    "address_line2": inst.address_line2,
                    "city": inst.city,
                    "state": inst.state,
                    "postal_code": inst.postal_code,
                    "country": inst.country,
                    "contact_email": inst.contact_email,
                    "contact_phone": inst.contact_phone,
                    "fiscal_year_start_month": inst.fiscal_year_start_month,
                    "progression_rule": inst.progression_rule,
                    "address": {
                        "line1": inst.address_line1,
                        "line2": inst.address_line2,
                        "city": inst.city,
                        "state": inst.state,
                        "postal_code": inst.postal_code,
                        "country": inst.country,
                    },
                    "contact": {"email": inst.contact_email, "phone": inst.contact_phone},
                    "status": inst.status,
                    "entitlement_version": int(getattr(inst, "entitlement_version", 1) or 1),
                }
            try:
                rows = (
                    await session.execute(
                        scope_select(
                            select(
                                InstitutionModule.module_code,
                                InstitutionModule.enabled,
                                InstitutionModule.expires_at,
                                InstitutionModule.access_mode,
                            ),
                            InstitutionModule,
                        ).where(InstitutionModule.institution_id == ctx.institution_id)
                    )
                ).all()
            except Exception as exc:  # pre-0114 schema (no access_mode)
                logger.warning(
                    "Institution modules access_mode unavailable (%s); loading legacy columns",
                    exc,
                )
                try:
                    await session.rollback()
                except Exception:
                    pass
                rows = (
                    await session.execute(
                        scope_select(
                            select(
                                InstitutionModule.module_code,
                                InstitutionModule.enabled,
                                InstitutionModule.expires_at,
                            ),
                            InstitutionModule,
                        ).where(InstitutionModule.institution_id == ctx.institution_id)
                    )
                ).all()
            now = datetime.now(UTC)
            modules = effective_modules(rows, now=now)
            access_modes = effective_access_modes(rows, now=now)
            # The resolved institution role is the persona when the tenant has
            # defined one (e.g. exam_cell); otherwise derive from the legacy role.
            persona = ctx.persona or persona_for_role(ctx.role)
            overrides = {
                r.capability: bool(r.allowed)
                for r in (
                    await session.execute(
                        scope_select(select(RoleCapability), RoleCapability).where(
                            RoleCapability.institution_id == ctx.institution_id,
                            RoleCapability.persona == persona,
                        )
                    )
                ).scalars().all()
            }
            from app.core.tenancy.capabilities import PERSONA_ORDER, effective_template
            from app.models.institution_persona import InstitutionPersona

            template = await effective_template(session, ctx.institution_id)

            presence_rows = {
                r.persona: bool(r.present)
                for r in (
                    await session.execute(
                        scope_select(select(InstitutionPersona), InstitutionPersona).where(
                            InstitutionPersona.institution_id == ctx.institution_id
                        )
                    )
                ).scalars().all()
            }
            presence = {p: presence_rows.get(p, True) for p in PERSONA_ORDER}
            structure = resolve_structure(
                template=template,
                modules=modules,
                presence=presence,
                overrides={(persona, cap): allowed for cap, allowed in overrides.items()},
            )
            capabilities = structure.get(persona, frozenset())
            # Only explicit OFF switches. Absence from a template is not a denial.
            capability_denied = sorted(k for k, allowed in overrides.items() if not allowed)
            from app.core.tenancy.features import effective_surfaces
            from app.modules.platform.service import CLIENT_SURFACES, SURFACE_FUNCTIONS

            surfaces = await effective_surfaces(
                session,
                ctx.institution_id,
                client_specs=CLIENT_SURFACES,
                surface_functions=SURFACE_FUNCTIONS,
                modules=modules,
            )
            from app.core.tenancy.plan_catalog import effective_plan

            plan_definition = await effective_plan(session, _infer_plan(modules))
            feature_flags = plan_definition["feature_flags"]

            from app.models.institution_role import InstitutionRole, UserRole

            assignments = (
                await session.execute(
                    select(UserRole)
                    .where(
                        UserRole.institution_id == ctx.institution_id,
                        UserRole.user_id == ctx.user_id,
                    )
                    .order_by(UserRole.granted_at.asc())
                )
            ).scalars().all()
            role_def = None
            # The first assignment may be a legacy role with no stored
            # definition. Use the first one the operator actually defined.
            for assignment in assignments:
                found = (
                    await session.execute(
                        scope_select(select(InstitutionRole), InstitutionRole).where(
                            InstitutionRole.institution_id == ctx.institution_id,
                            InstitutionRole.role_key == assignment.role_key,
                        )
                    )
                ).scalar_one_or_none()
                if found is not None:
                    role_def = found
                    break
            role_definition = (
                {
                    "role_key": role_def.role_key,
                    "name": role_def.name,
                    "axis": role_def.axis,
                    "scope_class": role_def.scope_class,
                    "use_static_floor": bool(role_def.use_static_floor),
                }
                if role_def is not None
                else None
            )
    except Exception:
        logger.exception("me/context entitlement resolution failed — returning empty context")
        # Pre-0052 schema (rollout window): never 500 the console.
        modules = frozenset()
        access_modes = {}
        capabilities = frozenset()
        persona = None
        capability_denied = []
        presence = {}
        template = "departmental"
        feature_flags = {}
        role_definition = None

    module_codes = {str(m) for m in modules}
    return {
        "tenant_id": ctx.institution_id,
        "institution": institution,
        "role": ctx.role,
        "persona": persona,
        "plan": _infer_plan(modules),
        "feature_flags": feature_flags,
        "modules": sorted(module_codes),
        "module_access": access_modes,
        "entitlement_version": int((institution or {}).get("entitlement_version", 1)),
        "surfaces": surfaces,
        "capabilities": sorted(str(c) for c in capabilities),
        "capability_denied": capability_denied,
        "persona_presence": presence,
        "authority_template": template,
        "role_definition": role_definition,
        "role_axis": (role_definition or {}).get("axis"),
        "permissions": sorted(ctx.permissions),
        "template": "departmental",
        "dashboards": [d for d in DASHBOARDS if d["module"] in module_codes],
        "navigation": [n for n in NAVIGATION if (n["module"] is None or n["module"] in module_codes) and (n.get("capability") is None or n["capability"] not in capability_denied)],
    }


@router.get("/api/v1/me/org-units")
async def my_scope_nodes(ctx: AuthContext = Depends(authorize())):
    """Tree nodes this person can operate in. Empty when no tree is configured."""
    from app.core.database import get_session_factory
    from app.models.org_structure import ScopeAssignment, ScopeNode

    factory = get_session_factory()
    async with factory() as session:
        units = (
            await session.execute(
                select(ScopeNode).where(ScopeNode.institution_id == ctx.institution_id)
            )
        ).scalars().all()
        bound = set(
            (
                await session.execute(
                    select(ScopeAssignment.scope_node_id).where(
                        ScopeAssignment.institution_id == ctx.institution_id,
                        ScopeAssignment.user_id == ctx.user_id,
                    )
                )
            ).scalars().all()
        )
    return {
        "units": [
            {
                "id": u.id, "code": u.code, "name": u.name,
                "kind": u.kind, "parent_id": u.parent_id,
                "bound": u.id in bound,
            }
            for u in units
        ],
    }


@router.get("/api/v1/me/scoped-context")
async def my_scoped_context(scope_node: str, ctx: AuthContext = Depends(authorize())):
    """Effective authority and data scope at one organizational node.

    The node is verified to belong to the actor's institution before any
    capability is resolved. An unknown or foreign node returns an empty,
    deny-by-default context.
    """
    from app.core.database import get_session_factory
    from app.core.tenancy.scoped import effective_capabilities, subtree, unit_chain

    factory = get_session_factory()
    async with factory() as session:
        chain = await unit_chain(session, ctx.institution_id, scope_node)
        if not chain:
            raise HTTPException(status_code=403, detail={"error_code": "UNKNOWN_SCOPE_NODE"})
        caps = await effective_capabilities(
            session,
            institution_id=ctx.institution_id,
            user_id=ctx.user_id,
            unit_id=scope_node,
            role=ctx.role,
        )
        scope = await subtree(session, ctx.institution_id, scope_node)
    return {
        "institution_id": ctx.institution_id,
        "scope_node_id": scope_node,
        "ancestor_chain": chain,
        "data_scope_unit_ids": scope,
        "capabilities": sorted(c.value for c in caps),
    }


def _profile_payload(inst) -> dict:
    return {
        "id": inst.id,
        "name": inst.name,
        "legal_name": inst.legal_name,
        "display_name": inst.display_name,
        "code": inst.code,
        "slug": inst.slug,
        "institution_type": inst.institution_type,
        "affiliation_board": inst.affiliation_board,
        "affiliation_code": inst.affiliation_code,
        "address_line1": inst.address_line1,
        "address_line2": inst.address_line2,
        "city": inst.city,
        "state": inst.state,
        "postal_code": inst.postal_code,
        "country": inst.country,
        "contact_email": inst.contact_email,
        "contact_phone": inst.contact_phone,
        "fiscal_year_start_month": inst.fiscal_year_start_month,
        "progression_rule": inst.progression_rule,
        "timezone": inst.timezone,
        "status": inst.status,
    }


@router.get("/api/v1/institution/profile")
async def get_institution_profile(ctx: AuthContext = Depends(authorize())):
    """The signed-in tenant's own editable identity. Platform identity has none."""
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "PLATFORM_REQUIRED"})
    from app.models.institution import Institution

    factory = get_session_factory()
    async with factory() as session:
        inst = await session.get(Institution, ctx.institution_id)
        if inst is None:
            raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
        return _profile_payload(inst)


@router.put("/api/v1/institution/profile")
async def update_institution_profile(
    body: UpdateProfileRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    """School-side edit of its own identity. The platform ledger records it."""
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "PLATFORM_REQUIRED"})
    from app.modules.platform.service import update_profile

    factory = get_session_factory()
    async with factory() as session:
        result = await update_profile(
            session,
            institution_id=ctx.institution_id,
            fields=body.model_dump(exclude_none=True),
            actor_id=ctx.user_id,
            actor_email=getattr(ctx, "email", None),
        )
        return result
