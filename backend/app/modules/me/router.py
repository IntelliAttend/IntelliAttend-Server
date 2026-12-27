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
from app.core.tenancy.org_session import authorize_me
from app.core.tenancy.repository import scope_select
from app.modules.platform.schemas import UpdateProfileRequest

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Me"])


async def _org_context_payload(ctx: AuthContext) -> tuple[Any, str | None, str | None, list[dict[str, Any]]]:
    """Resolve organization identity and the user's accessible institutions."""
    from app.core.tenancy.context import system_context
    from app.models.institution import Institution
    from app.models.organization import Organization
    from app.models.organization_member import OrganizationMember
    from app.models.user import User

    empty = (None, ctx.institution_id, None, [])
    try:
        factory = get_session_factory()
        with system_context("me-context-org"):
            async with factory() as session:
                user_rows = (
                    await session.execute(
                        select(User).where(  # audit-exempt: cross-unit identity resolution under system_context
                            User.firebase_uid == ctx.uid, User.is_active.is_(True)
                        )
                    )
                ).scalars().all()
                org_id = ctx.organization_id or next(
                    (r.institution_id for r in user_rows if r.institution_id == ctx.institution_id),
                    None,
                )
                active_inst = None
                if ctx.institution_id:
                    active_inst = await session.get(Institution, ctx.institution_id)
                    if active_inst and active_inst.organization_id:
                        org_id = active_inst.organization_id
                org = await session.get(Organization, org_id) if org_id else None
                members = (
                    await session.execute(
                        select(OrganizationMember).where(
                            OrganizationMember.organization_id == org_id,
                            OrganizationMember.status == "active",
                            OrganizationMember.org_role.in_(("org_owner", "org_admin")),
                        )
                    )
                ).scalars().all() if org_id else []
                org_member = next(
                    (m for m in members if m.firebase_uid == ctx.uid or (
                        ctx.email and m.email.lower() == ctx.email.lower()
                    )), None
                )
                accessible_ids = {r.institution_id for r in user_rows if r.institution_id}
                if org_member:
                    org_inst_ids = (
                        await session.execute(
                            select(Institution.id).where(
                                Institution.organization_id == org_id,
                                Institution.status == "active",
                            )
                        )
                    ).scalars().all()
                    accessible_ids.update(org_inst_ids)
                institutions = (
                    await session.execute(
                        select(Institution).where(Institution.id.in_(accessible_ids))
                    )
                ).scalars().all() if accessible_ids else []
                by_id = {r.institution_id: r.role for r in user_rows if r.institution_id}
                accessible = [
                    {
                        "id": i.id,
                        "name": i.name,
                        "code": i.code,
                        "slug": i.slug,
                        "unit_type": getattr(i, "unit_type", "academic"),
                        "institution_type": i.institution_type,
                        "role": by_id.get(i.id, org_member.org_role if org_member else None),
                    }
                    for i in sorted(institutions, key=lambda x: (getattr(x, "unit_type", "academic") != "academic", x.id))
                ]
                organization = (
                    {
                        "id": org.id,
                        "name": org.name,
                        "slug": org.slug,
                        "org_role": org_member.org_role if org_member else ctx.org_role,
                    }
                    if org is not None else None
                )
                return (
                    organization,
                    ctx.institution_id,
                    getattr(active_inst, "unit_type", None) if active_inst else None,
                    accessible,
                )
    except Exception as exc:
        logger.debug("org context unavailable (%s)", exc)
    return empty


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
# The frontend builds its sidebar from this data. /me/context filters it by
# enabled module, capability deny-list, resolved axis, all-of permissions and
# any-of permissions. No hardcoded menu on the client.
NAVIGATION = (
    {"group": "Platform", "label": "Dashboard", "route": "/platform/id-cards", "icon": "layout-dashboard", "module": "admin_console", "capability": None, "axes": ["platform"], "perms": [], "any_of_perms": []},
    {"group": "Platform", "label": "Templates", "route": "/platform/id-cards/templates", "icon": "layers", "module": "admin_console", "capability": None, "axes": ["platform"], "perms": [], "any_of_perms": []},
    {"group": "Platform", "label": "Features", "route": "/platform/id-cards/features", "icon": "settings2", "module": "admin_console", "capability": None, "axes": ["platform"], "perms": [], "any_of_perms": []},
    {"group": "Platform", "label": "Platform Admins", "route": "/platform/id-cards/admins", "icon": "shield-check", "module": "admin_console", "capability": None, "axes": ["platform"], "perms": [], "any_of_perms": []},
    {"group": "Platform", "label": "User Access", "route": "/platform/id-cards/user-access", "icon": "users", "module": "admin_console", "capability": None, "axes": ["platform"], "perms": [], "any_of_perms": []},
    {"group": "Overview", "label": "Dashboard", "route": "/dashboard/infrastructure", "icon": "layout-dashboard", "module": "admin_console", "capability": None, "axes": ["infra"], "perms": [], "any_of_perms": []},
    {"group": "Platform", "label": "Access & Modules", "route": "/dashboard/infrastructure/access", "icon": "key-round", "module": "admin_console", "capability": None, "axes": ["infra"], "perms": [], "any_of_perms": []},
    {"group": "Platform", "label": "Platform Console", "route": "/dashboard/infrastructure/platform", "icon": "database", "module": "admin_console", "capability": None, "axes": ["infra"], "perms": ["tenant:view"], "any_of_perms": []},
    {"group": "Platform", "label": "Setup & Customize", "route": "/dashboard/infrastructure/platform/setup", "icon": "sparkles", "module": "admin_console", "capability": None, "axes": ["infra"], "perms": ["tenant:view"], "any_of_perms": []},
    {"group": "Platform", "label": "R2 Storage", "route": "/dashboard/infrastructure/platform/storage", "icon": "database", "module": "admin_console", "capability": None, "axes": ["infra"], "perms": ["tenant:view"], "any_of_perms": []},
    {"group": "Platform (legacy)", "label": "Platform (legacy)", "route": "/dashboard/infrastructure/platform/legacy", "icon": "layout-dashboard", "module": "admin_console", "capability": None, "axes": ["infra"], "perms": [], "any_of_perms": []},
    {"group": "Platform (legacy)", "label": "Institutions", "route": "/dashboard/infrastructure/platform/legacy/institutions", "icon": "building2", "module": "admin_console", "capability": None, "axes": ["infra"], "perms": [], "any_of_perms": []},
    {"group": "Platform (legacy)", "label": "Onboard", "route": "/dashboard/infrastructure/platform/legacy/onboard", "icon": "building2", "module": "admin_console", "capability": None, "axes": ["infra"], "perms": [], "any_of_perms": []},
    {"group": "Platform (legacy)", "label": "Catalog", "route": "/dashboard/infrastructure/platform/legacy/catalog", "icon": "layers", "module": "admin_console", "capability": None, "axes": ["infra"], "perms": [], "any_of_perms": []},
    {"group": "Platform (legacy)", "label": "Audit ledger", "route": "/dashboard/infrastructure/platform/legacy/audit", "icon": "fingerprint", "module": "admin_console", "capability": None, "axes": ["infra"], "perms": [], "any_of_perms": []},
    {"group": "Infrastructure", "label": "Infrastructure", "route": "/dashboard/infrastructure/rooms", "icon": "building2", "module": "admin_console", "capability": None, "axes": ["infra"], "perms": ["room:view"], "any_of_perms": []},
    {"group": "Infrastructure", "label": "Board Assignment", "route": "/dashboard/infrastructure/boards", "icon": "layers", "module": "admin_console", "capability": None, "axes": ["infra"], "perms": ["smartboard:view"], "any_of_perms": []},
    {"group": "Infrastructure", "label": "SmartBoards", "route": "/dashboard/infrastructure/smartboards", "icon": "monitor", "module": "admin_console", "capability": None, "axes": ["infra"], "perms": ["smartboard:view"], "any_of_perms": []},
    {"group": "Infrastructure", "label": "Updates", "route": "/dashboard/infrastructure/updates", "icon": "upload", "module": "admin_console", "capability": None, "axes": ["infra"], "perms": ["smartboard:manage"], "any_of_perms": []},
    {"group": "Infrastructure", "label": "Push Notifications", "route": "/dashboard/infrastructure/notifications", "icon": "bell", "module": "admin_console", "capability": None, "axes": ["infra"], "perms": ["notification:send"], "any_of_perms": []},
    {"group": "Infrastructure", "label": "Resources", "route": "/dashboard/infrastructure/resources", "icon": "file-up", "module": "admin_console", "capability": None, "axes": ["infra"], "perms": [], "any_of_perms": []},
    {"group": "Infrastructure", "label": "Storage", "route": "/dashboard/infrastructure/storage", "icon": "database", "module": "admin_console", "capability": None, "axes": ["infra"], "perms": [], "any_of_perms": []},
<<<<<<< HEAD
=======
    {"group": "Schedule", "label": "Authority Docs", "route": "/dashboard/infrastructure/authority-documents", "icon": "calendar-clock", "module": "admin_console", "capability": None, "axes": ["infra"], "perms": [], "any_of_perms": []},
    {"group": "Schedule", "label": "Schedules", "route": "/dashboard/infrastructure/scheduled-actions", "icon": "clock", "module": "admin_console", "capability": None, "axes": ["infra"], "perms": [], "any_of_perms": []},
>>>>>>> ba250532 (feat(p0): zero-optional provisioning, module gating, and governance fixes)
    {"group": "Security", "label": "Security", "route": "/dashboard/infrastructure/security", "icon": "fingerprint", "module": "admin_console", "capability": None, "axes": ["infra"], "perms": ["audit:view"], "any_of_perms": []},
    {"group": "ID Cards", "label": "ID Cards", "route": "/dashboard/academic/id-cards", "icon": "credit-card", "module": "id_cards", "capability": "idcard.view", "axes": ["academic"], "perms": [], "any_of_perms": []},
    {"group": "ID Cards", "label": "RFID Credentials", "route": "/dashboard/academic/rfid", "icon": "radio", "module": "rfid_access", "capability": "rfid.inventory", "axes": ["academic"], "perms": [], "any_of_perms": []},
    {"group": "Overview", "label": "Dashboard", "route": "/dashboard/academic", "icon": "layout-dashboard", "module": None, "capability": None, "axes": ["academic"], "perms": [], "any_of_perms": []},
    {"group": "Setup", "label": "Institution Settings", "route": "/dashboard/academic/settings", "icon": "sparkles", "module": "admin_console", "capability": "settings.edit", "axes": ["academic"], "perms": ["academic:view"], "any_of_perms": []},
    {"group": "Setup", "label": "Structure", "route": "/dashboard/academic/structure", "icon": "layers", "module": None, "capability": None, "axes": ["academic"], "perms": ["academic:view"], "any_of_perms": []},
    {"group": "Administration", "label": "Access", "route": "/dashboard/access", "icon": "key-round", "module": None, "capability": None, "axes": ["academic"], "perms": ["role:manage", "access:assign", "user:manage", "user:view"], "any_of_perms": []},
    {"group": "Setup", "label": "Classes", "route": "/dashboard/academic/classes", "icon": "book-open", "module": "attendance_core", "capability": None, "axes": ["academic"], "perms": [], "any_of_perms": []},
    {"group": "Setup", "label": "Academics", "route": "/dashboard/academic/academics", "icon": "award", "module": None, "capability": None, "axes": ["academic"], "perms": ["academic:view"], "any_of_perms": []},
    {"group": "Setup", "label": "Faculty", "route": "/dashboard/academic/faculty", "icon": "user-square2", "module": "attendance_core", "capability": "faculty.view", "axes": ["academic"], "perms": ["faculty:view"], "any_of_perms": []},
    {"group": "Setup", "label": "Curriculum", "route": "/dashboard/academic/curriculum", "icon": "book-open", "module": "syllabus", "capability": None, "axes": ["academic"], "perms": ["curriculum:view"], "any_of_perms": []},
    {"group": "Admissions", "label": "Admissions", "route": "/dashboard/academic/admissions", "icon": "file-plus2", "module": "admissions", "capability": "admissions.verify", "axes": ["academic"], "perms": ["admission:submit"], "any_of_perms": []},
    {"group": "Admissions", "label": "New admission", "route": "/dashboard/academic/admissions/new", "icon": "file-plus2", "module": "admissions", "capability": "admissions.verify", "axes": ["academic"], "perms": ["admission:submit"], "any_of_perms": []},
    {"group": "Admissions", "label": "Section allotment", "route": "/dashboard/academic/admissions/section-allotment", "icon": "layers", "module": "admissions", "capability": None, "axes": ["academic"], "perms": ["admission:submit"], "any_of_perms": []},
    {"group": "Admissions", "label": "Edit admission", "route": "/dashboard/academic/admissions/edit", "icon": "settings2", "module": "admissions", "capability": None, "axes": ["academic"], "perms": ["admission:submit"], "any_of_perms": []},
    {"group": "Admissions", "label": "Workflow", "route": "/dashboard/academic/workflow", "icon": "git-branch", "module": "admissions", "capability": "office.workflow", "axes": ["academic"], "perms": ["workflow:view"], "any_of_perms": []},
    {"group": "Admissions", "label": "Documents", "route": "/dashboard/academic/documents", "icon": "file-text", "module": "admissions", "capability": None, "axes": ["academic"], "perms": ["workflow:view"], "any_of_perms": []},
    {"group": "Employees", "label": "Employees", "route": "/dashboard/academic/employees", "icon": "users", "module": "employees", "capability": None, "axes": ["academic"], "perms": ["employee:view"], "any_of_perms": []},
    {"group": "Employees", "label": "Manage Employees", "route": "/dashboard/academic/employees/manage", "icon": "users", "module": "employees", "capability": None, "axes": ["academic"], "perms": ["employee:view"], "any_of_perms": []},
    {"group": "Students & lifecycle", "label": "Students", "route": "/dashboard/academic/students", "icon": "users", "module": "attendance_core", "capability": "student.view", "axes": ["academic"], "perms": ["student:view"], "any_of_perms": []},
    {"group": "Students & lifecycle", "label": "Progression", "route": "/dashboard/academic/progression", "icon": "graduation-cap", "module": "admissions", "capability": None, "axes": ["academic"], "perms": ["promotion:approve"], "any_of_perms": []},
    {"group": "Students & lifecycle", "label": "Withdrawal", "route": "/dashboard/academic/withdrawal", "icon": "user-x", "module": "admissions", "capability": None, "axes": ["academic"], "perms": ["withdrawal:view"], "any_of_perms": []},
    {"group": "Students & lifecycle", "label": "Exit / TC", "route": "/dashboard/academic/transfers", "icon": "file-badge", "module": "admissions", "capability": None, "axes": ["academic"], "perms": ["tc:submit"], "any_of_perms": []},
    {"group": "Students & lifecycle", "label": "Attendance", "route": "/dashboard/academic/attendance", "icon": "bar-chart3", "module": "attendance_core", "capability": "attendance.view", "axes": ["academic"], "perms": ["attendance:view"], "any_of_perms": []},
    {"group": "Schedule", "label": "Timetable", "route": "/dashboard/academic/timetable", "icon": "calendar", "module": "attendance_core", "capability": "timetable.view", "axes": ["academic"], "perms": [], "any_of_perms": []},
    {"group": "Schedule", "label": "Calendar", "route": "/dashboard/academic/calendar", "icon": "calendar-days", "module": "admin_console", "capability": None, "axes": ["academic"], "perms": [], "any_of_perms": []},
    {"group": "Schedule", "label": "Schedules", "route": "/dashboard/academic/scheduled-actions", "icon": "clock", "module": "admin_console", "capability": None, "axes": ["academic"], "perms": [], "any_of_perms": []},
    {"group": "Schedule", "label": "Slots", "route": "/dashboard/academic/slot-definitions", "icon": "clock", "module": "admin_console", "capability": None, "axes": ["academic"], "perms": [], "any_of_perms": []},
    {"group": "Schedule", "label": "Sessions", "route": "/dashboard/academic/sessions", "icon": "history", "module": "attendance_core", "capability": "session.create", "axes": ["academic"], "perms": ["session:view"], "any_of_perms": []},
    {"group": "Schedule", "label": "Planning Grids", "route": "/dashboard/academic/planning-grids", "icon": "layers", "module": "admin_console", "capability": None, "axes": ["academic"], "perms": [], "any_of_perms": []},
    {"group": "Exams", "label": "Exams", "route": "/dashboard/academic/exams", "icon": "clipboard-check", "module": "examinations", "capability": "exams.view", "axes": ["academic"], "perms": ["exam:view"], "any_of_perms": []},
    {"group": "Exams", "label": "Examination Management", "route": "/dashboard/examinations", "icon": "file-text", "module": "examinations", "capability": None, "axes": ["academic"], "perms": [], "any_of_perms": ["exam:template_manage", "exam:paper_manage", "exam:paper_assign", "exam:paper_review", "exam:paper_contribute"]},
    {"group": "Exams", "label": "Exam Sessions", "route": "/dashboard/academic/exam-sessions", "icon": "calendar-clock", "module": "examinations", "capability": None, "axes": ["academic"], "perms": [], "any_of_perms": []},
    {"group": "Exams", "label": "Exam Series", "route": "/dashboard/academic/exam-series", "icon": "calendar-clock", "module": "examinations", "capability": None, "axes": ["academic"], "perms": [], "any_of_perms": []},
    {"group": "Exams", "label": "Authority Docs", "route": "/dashboard/academic/authority-documents", "icon": "calendar-clock", "module": "examinations", "capability": None, "axes": ["academic"], "perms": [], "any_of_perms": []},
    {"group": "Money & reports", "label": "Fees", "route": "/dashboard/academic/fees", "icon": "wallet", "module": "fees", "capability": "fees.view", "axes": ["academic"], "perms": ["fee:view"], "any_of_perms": []},
    {"group": "Money & reports", "label": "Fee transactions", "route": "/dashboard/academic/fees/transactions", "icon": "table2", "module": "fees", "capability": "fees.view", "axes": ["academic"], "perms": ["fee:view"], "any_of_perms": []},
    {"group": "Money & reports", "label": "Fee catalogue", "route": "/dashboard/academic/fees/catalogue", "icon": "book-open", "module": "fees", "capability": "fees.view", "axes": ["academic"], "perms": ["fee:view"], "any_of_perms": []},
    {"group": "Money & reports", "label": "Fee structures", "route": "/dashboard/academic/fees/structures", "icon": "layers", "module": "fees", "capability": "fees.view", "axes": ["academic"], "perms": ["fee:view"], "any_of_perms": []},
    {"group": "Money & reports", "label": "Fee operations", "route": "/dashboard/academic/fees/operations", "icon": "settings", "module": "fees", "capability": "fees.view", "axes": ["academic"], "perms": ["fee:view"], "any_of_perms": []},
    {"group": "Money & reports", "label": "Fee receipts", "route": "/dashboard/academic/fees/receipts", "icon": "file-text", "module": "fees", "capability": "fees.view", "axes": ["academic"], "perms": ["fee:view"], "any_of_perms": []},
    {"group": "Money & reports", "label": "Refunds & adjustments", "route": "/dashboard/academic/fees/refunds", "icon": "arrow-left-right", "module": "fees", "capability": "fees.view", "axes": ["academic"], "perms": ["fee:view"], "any_of_perms": []},
    {"group": "Money & reports", "label": "Fee reports & coverage", "route": "/dashboard/academic/fees/reports", "icon": "file-spreadsheet", "module": "fees", "capability": "fees.view", "axes": ["academic"], "perms": ["fee:view"], "any_of_perms": []},
    {"group": "Money & reports", "label": "Instalments", "route": "/dashboard/academic/fees/instalments", "icon": "calendar-clock", "module": "fees", "capability": "fees.view", "axes": ["academic"], "perms": ["fee:view"], "any_of_perms": []},
    {"group": "Money & reports", "label": "Report Catalog", "route": "/dashboard/academic/report-catalog", "icon": "table2", "module": "admin_console", "capability": "report.view", "axes": ["academic"], "perms": ["report:view"], "any_of_perms": []},
    {"group": "Money & reports", "label": "Reports", "route": "/dashboard/academic/reports", "icon": "file-spreadsheet", "module": "admin_console", "capability": "report.view", "axes": ["academic"], "perms": ["report:view"], "any_of_perms": []},
    {"group": "Communication & admin", "label": "Messaging", "route": "/dashboard/academic/messaging", "icon": "message-square", "module": "notifications", "capability": "notify.send", "axes": ["academic"], "perms": ["notification:view"], "any_of_perms": []},
    {"group": "Communication & admin", "label": "Discipline", "route": "/dashboard/academic/discipline", "icon": "shield-alert", "module": "admin_console", "capability": None, "axes": ["academic"], "perms": ["discipline:view"], "any_of_perms": []},
    {"group": "Communication & admin", "label": "Transport", "route": "/dashboard/academic/transport", "icon": "bus", "module": "transport", "capability": None, "axes": ["academic"], "perms": [], "any_of_perms": []},
    {"group": "Communication & admin", "label": "Integrations", "route": "/dashboard/academic/integrations", "icon": "key-round", "module": "admin_console", "capability": None, "axes": ["academic"], "perms": ["integration:view"], "any_of_perms": []},
    {"group": "Communication & admin", "label": "SmartBoards", "route": "/dashboard/academic/smartboards", "icon": "monitor", "module": "smartboard", "capability": "board.display", "axes": ["academic"], "perms": ["smartboard:view"], "any_of_perms": []},
    {"group": "Communication & admin", "label": "Leave Approvals", "route": "/dashboard/academic/leave", "icon": "calendar-clock", "module": "leaves", "capability": "leave.approve", "axes": ["academic"], "perms": ["leave:approve"], "any_of_perms": []},
    {"group": "Overview", "label": "Dashboard", "route": "/dashboard/faculty", "icon": "layout-dashboard", "module": "attendance_core", "capability": None, "axes": ["faculty"], "perms": [], "any_of_perms": []},
    {"group": "Overview", "label": "Access & Modules", "route": "/dashboard/faculty/access", "icon": "key-round", "module": "attendance_core", "capability": None, "axes": ["faculty"], "perms": [], "any_of_perms": []},
    {"group": "Teaching", "label": "My Students", "route": "/dashboard/faculty/students", "icon": "users", "module": "attendance_core", "capability": None, "axes": ["faculty"], "perms": [], "any_of_perms": []},
    {"group": "Teaching", "label": "Curriculum", "route": "/dashboard/faculty/curriculum", "icon": "book-open", "module": "attendance_core", "capability": None, "axes": ["faculty"], "perms": [], "any_of_perms": []},
    {"group": "Teaching", "label": "Timetable", "route": "/dashboard/faculty/timetable", "icon": "calendar", "module": "attendance_core", "capability": None, "axes": ["faculty"], "perms": [], "any_of_perms": []},
    {"group": "Teaching", "label": "Sessions", "route": "/dashboard/faculty/sessions", "icon": "history", "module": "attendance_core", "capability": None, "axes": ["faculty"], "perms": [], "any_of_perms": []},
    {"group": "Teaching", "label": "Attendance", "route": "/dashboard/faculty/attendance", "icon": "bar-chart3", "module": "attendance_core", "capability": None, "axes": ["faculty"], "perms": [], "any_of_perms": []},
    {"group": "Teaching", "label": "Absentees", "route": "/dashboard/faculty/absentees", "icon": "user-x", "module": "attendance_core", "capability": None, "axes": ["faculty"], "perms": [], "any_of_perms": []},
    {"group": "Teaching", "label": "Exam Papers", "route": "/dashboard/faculty/exam-papers", "icon": "file-text", "module": "examinations", "capability": None, "axes": ["faculty"], "perms": [], "any_of_perms": ["exam:paper_contribute"]},
    {"group": "Teaching", "label": "My Resources", "route": "/dashboard/faculty/resources", "icon": "file-up", "module": "attendance_core", "capability": None, "axes": ["faculty"], "perms": [], "any_of_perms": []},
    {"group": "Personal", "label": "Apply Leave", "route": "/dashboard/faculty/leave", "icon": "calendar-clock", "module": "attendance_core", "capability": None, "axes": ["faculty"], "perms": [], "any_of_perms": []},
    {"group": "Personal", "label": "My SmartBoard", "route": "/dashboard/faculty/pin", "icon": "monitor", "module": "attendance_core", "capability": None, "axes": ["faculty"], "perms": [], "any_of_perms": []},
    {"group": "Personal", "label": "Reports", "route": "/dashboard/faculty/reports", "icon": "bar-chart3", "module": "attendance_core", "capability": None, "axes": ["faculty"], "perms": [], "any_of_perms": []},
    {"group": "Personal", "label": "Support", "route": "/dashboard/faculty/support", "icon": "help-circle", "module": "attendance_core", "capability": None, "axes": ["faculty"], "perms": [], "any_of_perms": []},
    {"group": "Overview", "label": "Dashboard", "route": "/dashboard/student", "icon": "layout-dashboard", "module": "student_app", "capability": None, "axes": ["student"], "perms": [], "any_of_perms": []},
    {"group": "Overview", "label": "Access & Modules", "route": "/dashboard/student/access", "icon": "key-round", "module": "student_app", "capability": None, "axes": ["student"], "perms": [], "any_of_perms": []},
    {"group": "Learning", "label": "Curriculum", "route": "/dashboard/student/curriculum", "icon": "book-open", "module": "student_app", "capability": None, "axes": ["student"], "perms": [], "any_of_perms": []},
    {"group": "Learning", "label": "Resources", "route": "/dashboard/student/resources", "icon": "file-up", "module": "student_app", "capability": None, "axes": ["student"], "perms": [], "any_of_perms": []},
    {"group": "Learning", "label": "Timetable", "route": "/dashboard/student/timetable", "icon": "calendar", "module": "student_app", "capability": None, "axes": ["student"], "perms": [], "any_of_perms": []},
    {"group": "Learning", "label": "Attendance", "route": "/dashboard/student/attendance", "icon": "bar-chart3", "module": "student_app", "capability": None, "axes": ["student"], "perms": [], "any_of_perms": []},
    {"group": "Learning", "label": "Progress", "route": "/dashboard/student/progress", "icon": "bar-chart3", "module": "student_app", "capability": None, "axes": ["student"], "perms": [], "any_of_perms": []},
    {"group": "Personal", "label": "Apply Leave", "route": "/dashboard/student/leave", "icon": "calendar-clock", "module": "student_app", "capability": None, "axes": ["student"], "perms": [], "any_of_perms": []},
    {"group": "Personal", "label": "Notifications", "route": "/dashboard/student/notifications", "icon": "bell", "module": "student_app", "capability": None, "axes": ["student"], "perms": [], "any_of_perms": []},
    {"group": "Overview", "label": "Dashboard", "route": "/dashboard/hod", "icon": "layout-dashboard", "module": "attendance_core", "capability": None, "axes": ["hod"], "perms": [], "any_of_perms": []},
    {"group": "Overview", "label": "Access & Modules", "route": "/dashboard/hod/access", "icon": "key-round", "module": "attendance_core", "capability": None, "axes": ["hod"], "perms": [], "any_of_perms": []},
    {"group": "Department", "label": "Department Students", "route": "/dashboard/hod/students", "icon": "users", "module": "attendance_core", "capability": None, "axes": ["hod"], "perms": ["student:view"], "any_of_perms": []},
    {"group": "Department", "label": "Department Faculty", "route": "/dashboard/hod/faculty", "icon": "user-square2", "module": "attendance_core", "capability": None, "axes": ["hod"], "perms": ["faculty:view"], "any_of_perms": []},
    {"group": "Department", "label": "Curriculum", "route": "/dashboard/hod/curriculum", "icon": "book-open", "module": "attendance_core", "capability": None, "axes": ["hod"], "perms": ["curriculum:view"], "any_of_perms": []},
    {"group": "Department", "label": "Allocation", "route": "/dashboard/hod/allocation", "icon": "clipboard-list", "module": "attendance_core", "capability": None, "axes": ["hod"], "perms": [], "any_of_perms": []},
    {"group": "Operations", "label": "Leave Approvals", "route": "/dashboard/hod/leave", "icon": "calendar-clock", "module": "attendance_core", "capability": None, "axes": ["hod"], "perms": ["leave:approve"], "any_of_perms": []},
    {"group": "Operations", "label": "Sessions", "route": "/dashboard/hod/sessions", "icon": "history", "module": "attendance_core", "capability": None, "axes": ["hod"], "perms": ["session:view"], "any_of_perms": []},
    {"group": "Operations", "label": "Reports", "route": "/dashboard/hod/reports", "icon": "bar-chart3", "module": "attendance_core", "capability": None, "axes": ["hod"], "perms": ["report:view"], "any_of_perms": []},
    {"group": "Operations", "label": "Timetable", "route": "/dashboard/hod/timetable", "icon": "calendar", "module": "attendance_core", "capability": None, "axes": ["hod"], "perms": [], "any_of_perms": []},
    {"group": "Operations", "label": "Calendar", "route": "/dashboard/hod/calendar", "icon": "calendar-days", "module": "attendance_core", "capability": None, "axes": ["hod"], "perms": [], "any_of_perms": []},
    {"group": "Communication", "label": "Push Notifications", "route": "/dashboard/hod/notifications", "icon": "bell", "module": "attendance_core", "capability": None, "axes": ["hod"], "perms": ["notification:send"], "any_of_perms": []},
    {"group": "Communication", "label": "SmartBoards", "route": "/dashboard/hod/smartboards", "icon": "monitor", "module": "attendance_core", "capability": None, "axes": ["hod"], "perms": ["smartboard:view"], "any_of_perms": []},
    {"group": "Overview", "label": "Dashboard", "route": "/dashboard/oversight", "icon": "layout-dashboard", "module": "admin_console", "capability": None, "axes": ["oversight"], "perms": [], "any_of_perms": []},
    {"group": "Overview", "label": "Access & Modules", "route": "/dashboard/oversight/access", "icon": "key-round", "module": "admin_console", "capability": None, "axes": ["oversight"], "perms": [], "any_of_perms": []},
    {"group": "Institution", "label": "All Departments", "route": "/dashboard/oversight/departments", "icon": "building2", "module": "admin_console", "capability": None, "axes": ["oversight"], "perms": ["department:view"], "any_of_perms": []},
    {"group": "Institution", "label": "All Faculty", "route": "/dashboard/oversight/faculty", "icon": "user-square2", "module": "admin_console", "capability": None, "axes": ["oversight"], "perms": ["faculty:view"], "any_of_perms": []},
    {"group": "Institution", "label": "All Students", "route": "/dashboard/oversight/students", "icon": "users", "module": "admin_console", "capability": None, "axes": ["oversight"], "perms": ["student:view"], "any_of_perms": []},
    {"group": "Institution", "label": "Classes", "route": "/dashboard/oversight/classes", "icon": "layers", "module": "admin_console", "capability": None, "axes": ["oversight"], "perms": [], "any_of_perms": []},
    {"group": "Institution", "label": "Curriculum", "route": "/dashboard/oversight/curriculum", "icon": "book-open", "module": "admin_console", "capability": None, "axes": ["oversight"], "perms": ["curriculum:view"], "any_of_perms": []},
    {"group": "Institution", "label": "Allocation", "route": "/dashboard/oversight/allocation", "icon": "clipboard-list", "module": "admin_console", "capability": None, "axes": ["oversight"], "perms": [], "any_of_perms": []},
    {"group": "Operations", "label": "Leave Approvals", "route": "/dashboard/oversight/leave", "icon": "calendar-clock", "module": "admin_console", "capability": None, "axes": ["oversight"], "perms": ["leave:approve"], "any_of_perms": []},
    {"group": "Operations", "label": "Sessions", "route": "/dashboard/oversight/sessions", "icon": "history", "module": "admin_console", "capability": None, "axes": ["oversight"], "perms": ["session:view"], "any_of_perms": []},
    {"group": "Operations", "label": "Reports", "route": "/dashboard/oversight/reports", "icon": "bar-chart3", "module": "admin_console", "capability": None, "axes": ["oversight"], "perms": ["report:view"], "any_of_perms": []},
    {"group": "Operations", "label": "Calendar", "route": "/dashboard/oversight/calendar", "icon": "calendar-days", "module": "admin_console", "capability": None, "axes": ["oversight"], "perms": [], "any_of_perms": []},
    {"group": "Oversight", "label": "Security Events", "route": "/dashboard/oversight/security", "icon": "fingerprint", "module": "admin_console", "capability": None, "axes": ["oversight"], "perms": ["audit:view"], "any_of_perms": []},
    {"group": "Oversight", "label": "Push Notifications", "route": "/dashboard/oversight/notifications", "icon": "bell", "module": "admin_console", "capability": None, "axes": ["oversight"], "perms": ["notification:send"], "any_of_perms": []},
    {"group": "Oversight", "label": "SmartBoards", "route": "/dashboard/oversight/smartboards", "icon": "monitor", "module": "admin_console", "capability": None, "axes": ["oversight"], "perms": ["smartboard:view"], "any_of_perms": []},
    {"group": "Stores", "label": "Stores Dashboard", "route": "/dashboard/stores", "icon": "layout-dashboard", "module": "stores", "capability": "stores.view", "axes": ["accounts", "academic"], "perms": ["stores:view"], "any_of_perms": []},
    {"group": "Stores", "label": "Purchase Entry", "route": "/dashboard/stores/purchases/entry", "icon": "shopping-cart", "module": "stores", "capability": "stores.purchase.manage", "axes": ["accounts", "academic"], "perms": ["stores:view"], "any_of_perms": []},
    {"group": "Stores", "label": "Purchase View", "route": "/dashboard/stores/purchases", "icon": "clipboard-list", "module": "stores", "capability": "stores.view", "axes": ["accounts", "academic"], "perms": ["stores:view"], "any_of_perms": []},
    {"group": "Stores", "label": "Purchase Returns", "route": "/dashboard/stores/purchases/returns", "icon": "file-spreadsheet", "module": "stores", "capability": "stores.purchase.manage", "axes": ["accounts", "academic"], "perms": ["stores:view"], "any_of_perms": []},
    {"group": "Stores", "label": "Sale Entry", "route": "/dashboard/stores/sales/entry", "icon": "wallet", "module": "stores", "capability": "stores.sale.manage", "axes": ["accounts", "academic"], "perms": ["stores:view"], "any_of_perms": []},
    {"group": "Stores", "label": "Sale View", "route": "/dashboard/stores/sales", "icon": "clipboard-list", "module": "stores", "capability": "stores.view", "axes": ["accounts", "academic"], "perms": ["stores:view"], "any_of_perms": []},
    {"group": "Stores", "label": "Sale Returns", "route": "/dashboard/stores/sales/returns", "icon": "file-spreadsheet", "module": "stores", "capability": "stores.sale.manage", "axes": ["accounts", "academic"], "perms": ["stores:view"], "any_of_perms": []},
    {"group": "Stores", "label": "Outward Entry", "route": "/dashboard/stores/outward/entry", "icon": "bus", "module": "stores", "capability": "stores.outward.manage", "axes": ["accounts", "academic"], "perms": ["stores:view"], "any_of_perms": []},
    {"group": "Stores", "label": "Outward View", "route": "/dashboard/stores/outward", "icon": "clipboard-list", "module": "stores", "capability": "stores.view", "axes": ["accounts", "academic"], "perms": ["stores:view"], "any_of_perms": []},
    {"group": "Stores", "label": "Manage Inwards", "route": "/dashboard/stores/inwards", "icon": "package", "module": "stores", "capability": "stores.inward.manage", "axes": ["accounts", "academic"], "perms": ["stores:view"], "any_of_perms": []},
    {"group": "Stores", "label": "Stock Overview", "route": "/dashboard/stores/stock", "icon": "database", "module": "stores", "capability": "stores.view", "axes": ["accounts", "academic"], "perms": ["stores:view"], "any_of_perms": []},
    {"group": "Stores", "label": "Adjustment Entry", "route": "/dashboard/stores/adjustments/entry", "icon": "clipboard-check", "module": "stores", "capability": "stores.stock.manage", "axes": ["accounts", "academic"], "perms": ["stores:view"], "any_of_perms": []},
    {"group": "Stores", "label": "Adjustment View", "route": "/dashboard/stores/adjustments", "icon": "clipboard-list", "module": "stores", "capability": "stores.view", "axes": ["accounts", "academic"], "perms": ["stores:view"], "any_of_perms": []},
    {"group": "Stores", "label": "Item Categories", "route": "/dashboard/stores/categories", "icon": "layers", "module": "stores", "capability": "stores.item.manage", "axes": ["accounts", "academic"], "perms": ["stores:view"], "any_of_perms": []},
    {"group": "Stores", "label": "Item Management", "route": "/dashboard/stores/items", "icon": "package", "module": "stores", "capability": "stores.item.manage", "axes": ["accounts", "academic"], "perms": ["stores:view"], "any_of_perms": []},
    {"group": "Stores", "label": "Stock Transfers", "route": "/dashboard/stores/transfers", "icon": "arrow-left-right", "module": "stores", "capability": "stores.view", "axes": ["accounts", "academic"], "perms": ["stores:view"], "any_of_perms": []},
    {"group": "Stores", "label": "Low Stock", "route": "/dashboard/stores/low-stock", "icon": "trending-up", "module": "stores", "capability": "stores.view", "axes": ["accounts", "academic"], "perms": ["stores:view"], "any_of_perms": []},
    {"group": "Stores", "label": "Stores Reports", "route": "/dashboard/stores/reports", "icon": "file-spreadsheet", "module": "stores", "capability": "stores.report.view", "axes": ["accounts", "academic"], "perms": ["stores:view"], "any_of_perms": []},
    {"group": "Stores", "label": "Management Reports", "route": "/dashboard/stores/management-reports", "icon": "bar-chart3", "module": "stores", "capability": "stores.report.view", "axes": ["accounts", "academic"], "perms": ["stores:view"], "any_of_perms": []},
    {"group": "Student Expenses", "label": "Student Expenses Dashboard", "route": "/dashboard/student-expenses", "icon": "layout-dashboard", "module": "student_expenses", "capability": "student-expenses.view", "axes": ["accounts", "academic"], "perms": ["student-expenses:view"], "any_of_perms": []},
    {"group": "Student Expenses", "label": "Students View", "route": "/dashboard/student-expenses/students", "icon": "users", "module": "student_expenses", "capability": "student-expenses.view", "axes": ["accounts", "academic"], "perms": ["student-expenses:view"], "any_of_perms": []},
    {"group": "Student Expenses", "label": "Deposit Entry", "route": "/dashboard/student-expenses/deposits", "icon": "file-plus2", "module": "student_expenses", "capability": "student-expenses.deposit", "axes": ["accounts", "academic"], "perms": ["student-expenses:view"], "any_of_perms": []},
    {"group": "Student Expenses", "label": "Cafeteria Entry", "route": "/dashboard/student-expenses/cafeteria/entry", "icon": "coffee", "module": "student_expenses", "capability": "student-expenses.manage", "axes": ["accounts", "academic"], "perms": ["student-expenses:view"], "any_of_perms": []},
    {"group": "Student Expenses", "label": "Cafeteria View", "route": "/dashboard/student-expenses/cafeteria", "icon": "clipboard-list", "module": "student_expenses", "capability": "student-expenses.view", "axes": ["accounts", "academic"], "perms": ["student-expenses:view"], "any_of_perms": []},
    {"group": "Student Expenses", "label": "Hostel Expense Entry", "route": "/dashboard/student-expenses/hostel-expenses/entry", "icon": "bed-double", "module": "student_expenses", "capability": "student-expenses.manage", "axes": ["accounts", "academic"], "perms": ["student-expenses:view"], "any_of_perms": []},
    {"group": "Student Expenses", "label": "Hostel Expense View", "route": "/dashboard/student-expenses/hostel-expenses", "icon": "clipboard-list", "module": "student_expenses", "capability": "student-expenses.view", "axes": ["accounts", "academic"], "perms": ["student-expenses:view"], "any_of_perms": []},
    {"group": "Student Expenses", "label": "Mess Expense Entry", "route": "/dashboard/student-expenses/mess-expenses/entry", "icon": "utensils-crossed", "module": "student_expenses", "capability": "student-expenses.manage", "axes": ["accounts", "academic"], "perms": ["student-expenses:view"], "any_of_perms": []},
    {"group": "Student Expenses", "label": "Mess Expense View", "route": "/dashboard/student-expenses/mess-expenses", "icon": "clipboard-list", "module": "student_expenses", "capability": "student-expenses.view", "axes": ["accounts", "academic"], "perms": ["student-expenses:view"], "any_of_perms": []},
    {"group": "Student Expenses", "label": "Payback Entry", "route": "/dashboard/student-expenses/paybacks", "icon": "indian-rupee", "module": "student_expenses", "capability": "student-expenses.manage", "axes": ["accounts", "academic"], "perms": ["student-expenses:view"], "any_of_perms": []},
    {"group": "Student Expenses", "label": "Mess Attendance", "route": "/dashboard/student-expenses/mess-attendance", "icon": "scan-line", "module": "student_expenses", "capability": "student-expenses.attendance", "axes": ["accounts", "academic"], "perms": ["student-expenses:view"], "any_of_perms": []},
    {"group": "Student Expenses", "label": "Expense Categories", "route": "/dashboard/student-expenses/categories", "icon": "layers", "module": "student_expenses", "capability": "student-expenses.manage", "axes": ["accounts", "academic"], "perms": ["student-expenses:view"], "any_of_perms": []},
    {"group": "Student Expenses", "label": "Student Expenses Reports", "route": "/dashboard/student-expenses/reports", "icon": "bar-chart3", "module": "student_expenses", "capability": "student-expenses.report.view", "axes": ["accounts", "academic"], "perms": ["student-expenses:view"], "any_of_perms": []},
    {"group": "Access", "label": "Role Assignments", "route": "/dashboard/academic/role-assignments", "icon": "shield-check", "module": None, "capability": "access.assign", "axes": ["academic"], "perms": ["user:update"], "any_of_perms": []},
    {"group": "Hostel", "label": "Overview", "route": "/dashboard/hostel", "icon": "bed-double", "module": "hostel_seats", "capability": "hostel.view", "axes": ["hostel", "academic"], "perms": ["hostel:view"], "any_of_perms": []},
    {"group": "Hostel", "label": "Masters", "route": "/dashboard/hostel/masters", "icon": "clipboard-list", "module": "hostel_seats", "capability": "hostel.view", "axes": ["hostel", "academic"], "perms": ["hostel:view"], "any_of_perms": []},
    {"group": "Hostel", "label": "Availability", "route": "/dashboard/hostel/availability", "icon": "bar-chart3", "module": "hostel_seats", "capability": "hostel.view", "axes": ["hostel", "academic"], "perms": ["hostel:view"], "any_of_perms": []},
    {"group": "Hostel", "label": "Allocations", "route": "/dashboard/hostel/allocations", "icon": "history", "module": "hostel_seats", "capability": "hostel.view", "axes": ["hostel", "academic"], "perms": ["hostel:view"], "any_of_perms": []},
    {"group": "Hostel", "label": "Joining Package", "route": "/dashboard/hostel/joining", "icon": "shopping-cart", "module": "hostel_seats", "capability": "hostel.view", "axes": ["hostel", "academic"], "perms": ["hostel:view"], "any_of_perms": []},
    {"group": "Hostel", "label": "Attendance", "route": "/dashboard/hostel/attendance", "icon": "clipboard-check", "module": "hostel_seats", "capability": "hostel.view", "axes": ["hostel", "academic"], "perms": ["hostel:view"], "any_of_perms": []},
    {"group": "Hostel", "label": "Guest Beds", "route": "/dashboard/hostel/guests", "icon": "user-plus", "module": "hostel_seats", "capability": "hostel.view", "axes": ["hostel", "academic"], "perms": ["hostel:view"], "any_of_perms": []},
    {"group": "Kitchen", "label": "Kitchen Overview", "route": "/dashboard/kitchen", "icon": "layout-dashboard", "module": "kitchen_inventory", "capability": "kitchen.view", "axes": ["kitchen", "academic"], "perms": ["kitchen:view"], "any_of_perms": []},
    {"group": "Kitchen", "label": "Sessions", "route": "/dashboard/kitchen/snacks", "icon": "coffee", "module": "kitchen_inventory", "capability": "kitchen.view", "axes": ["kitchen", "academic"], "perms": ["kitchen:view"], "any_of_perms": []},
    {"group": "Kitchen", "label": "Kitchen Masters", "route": "/dashboard/kitchen/masters", "icon": "clipboard-list", "module": "kitchen_inventory", "capability": "kitchen.ingredient.manage", "axes": ["kitchen", "academic"], "perms": ["kitchen:view"], "any_of_perms": []},
    {"group": "Kitchen", "label": "Members & Counts", "route": "/dashboard/kitchen/members", "icon": "users", "module": "kitchen_inventory", "capability": "kitchen.member.manage", "axes": ["kitchen", "academic"], "perms": ["kitchen:view"], "any_of_perms": []},
    {"group": "Kitchen", "label": "Menus", "route": "/dashboard/kitchen/menus", "icon": "book-open", "module": "kitchen_inventory", "capability": "kitchen.menu.manage", "axes": ["kitchen", "academic"], "perms": ["kitchen:view"], "any_of_perms": []},
    {"group": "Kitchen", "label": "Recipes", "route": "/dashboard/kitchen/recipes", "icon": "package", "module": "kitchen_inventory", "capability": "kitchen.recipe.manage", "axes": ["kitchen", "academic"], "perms": ["kitchen:view"], "any_of_perms": []},
    {"group": "Kitchen", "label": "Daily Planning", "route": "/dashboard/kitchen/planning", "icon": "trending-up", "module": "kitchen_inventory", "capability": "kitchen.plan.manage", "axes": ["kitchen", "academic"], "perms": ["kitchen:view"], "any_of_perms": []},
    {"group": "Kitchen", "label": "Stock & Ledger", "route": "/dashboard/kitchen/stock", "icon": "database", "module": "kitchen_inventory", "capability": "kitchen.stock.view", "axes": ["kitchen", "academic"], "perms": ["kitchen:view"], "any_of_perms": []},
    {"group": "Kitchen", "label": "Purchases", "route": "/dashboard/kitchen/purchases", "icon": "shopping-cart", "module": "kitchen_inventory", "capability": "kitchen.purchase.manage", "axes": ["kitchen", "academic"], "perms": ["kitchen:view"], "any_of_perms": []},
    {"group": "Kitchen", "label": "Kitchen Operations", "route": "/dashboard/kitchen/operations", "icon": "file-up", "module": "kitchen_inventory", "capability": "kitchen.issue.post", "axes": ["kitchen", "academic"], "perms": ["kitchen:view"], "any_of_perms": []},
    {"group": "Kitchen", "label": "Reports & Audit", "route": "/dashboard/kitchen/reports", "icon": "file-spreadsheet", "module": "kitchen_inventory", "capability": "kitchen.report.view", "axes": ["kitchen", "academic"], "perms": ["kitchen:view"], "any_of_perms": []},
    {"group": "Accounts", "label": "Capture", "route": "/dashboard/accounts/capture", "icon": "camera", "module": "accounts", "capability": "accounts.view", "axes": ["accounts", "academic"], "perms": ["accounts:view"], "any_of_perms": []},
    {"group": "Accounts", "label": "Accounts Overview", "route": "/dashboard/accounts", "icon": "layout-dashboard", "module": "accounts", "capability": "accounts.view", "axes": ["accounts", "academic"], "perms": ["accounts:view"], "any_of_perms": []},
    {"group": "Accounts", "label": "Manage Vouchers", "route": "/dashboard/accounts/vouchers", "icon": "file-spreadsheet", "module": "accounts", "capability": "accounts.view", "axes": ["accounts", "academic"], "perms": ["accounts:view"], "any_of_perms": []},
    {"group": "Accounts", "label": "Voucher Entry", "route": "/dashboard/accounts/vouchers/entry", "icon": "file-plus2", "module": "accounts", "capability": "accounts.voucher.create", "axes": ["accounts", "academic"], "perms": ["accounts:view"], "any_of_perms": []},
    {"group": "Accounts", "label": "Ledger Report", "route": "/dashboard/accounts/ledger", "icon": "database", "module": "accounts", "capability": "accounts.view", "axes": ["accounts", "academic"], "perms": ["accounts:view"], "any_of_perms": []},
    {"group": "Accounts", "label": "Vehicles & Expenses", "route": "/dashboard/accounts/vehicles", "icon": "bus", "module": "accounts", "capability": "accounts.vehicle-expense.manage", "axes": ["accounts", "academic"], "perms": ["accounts:view"], "any_of_perms": []},
    {"group": "Accounts", "label": "Vehicle Expense Entry", "route": "/dashboard/accounts/vehicle-expenses", "icon": "bus", "module": "accounts", "capability": "accounts.vehicle-expense.view", "axes": ["accounts", "academic"], "perms": ["accounts:view"], "any_of_perms": []},
    {"group": "Accounts", "label": "Fuel Register", "route": "/dashboard/accounts/fuel", "icon": "fuel", "module": "accounts", "capability": "accounts.fuel.manage", "axes": ["accounts", "academic"], "perms": ["accounts:view"], "any_of_perms": []},
    {"group": "Accounts", "label": "Fuel Entry", "route": "/dashboard/accounts/fuel-entry", "icon": "trending-up", "module": "accounts", "capability": "accounts.fuel.view", "axes": ["accounts", "academic"], "perms": ["accounts:view"], "any_of_perms": []},
    {"group": "Accounts", "label": "Manage Fuel", "route": "/dashboard/accounts/fuel-management/manage-fuel", "icon": "settings", "module": "accounts", "capability": "accounts.fuel.view", "axes": ["accounts", "academic"], "perms": ["accounts:view"], "any_of_perms": []},
    {"group": "Accounts", "label": "Fuel Report", "route": "/dashboard/accounts/fuel-management/fuel-report", "icon": "file-spreadsheet", "module": "accounts", "capability": "accounts.fuel.view", "axes": ["accounts", "academic"], "perms": ["accounts:view"], "any_of_perms": []},
    {"group": "Accounts", "label": "Cheques", "route": "/dashboard/accounts/cheques", "icon": "wallet", "module": "accounts", "capability": "accounts.cheque.reconcile", "axes": ["accounts", "academic"], "perms": ["accounts:view"], "any_of_perms": []},
    {"group": "Accounts", "label": "To Be Cleared Cheques", "route": "/dashboard/accounts/cheque-management/to-be-cleared", "icon": "wallet", "module": "accounts", "capability": "accounts.cheque.view", "axes": ["accounts", "academic"], "perms": ["accounts:view"], "any_of_perms": []},
    {"group": "Accounts", "label": "Sent for Clearance", "route": "/dashboard/accounts/cheque-management/sent-for-clearance", "icon": "wallet", "module": "accounts", "capability": "accounts.cheque.view", "axes": ["accounts", "academic"], "perms": ["accounts:view"], "any_of_perms": []},
    {"group": "Accounts", "label": "Reports", "route": "/dashboard/accounts/reports", "icon": "file-spreadsheet", "module": "accounts", "capability": "accounts.report.view", "axes": ["accounts", "academic"], "perms": ["accounts:view"], "any_of_perms": []},
    {"group": "Accounts", "label": "Settings", "route": "/dashboard/accounts/settings", "icon": "settings", "module": "accounts", "capability": "accounts.settings.manage", "axes": ["accounts", "academic"], "perms": ["accounts:view"], "any_of_perms": []},
    {"group": "Accounts", "label": "Audit Trail", "route": "/dashboard/accounts/audit", "icon": "shield-check", "module": "accounts", "capability": "accounts.audit.view", "axes": ["accounts", "academic"], "perms": ["accounts:view"], "any_of_perms": []},
)


<<<<<<< HEAD
# Fail closed: every non-universal navigation entry must declare an explicit
# permission/capability gate matching its underlying feature.
_UNIVERSAL_NAV_ROUTES = frozenset({
    "/platform", "/dashboard", "/dashboard/academic", "/dashboard/faculty",
    "/dashboard/student", "/dashboard/hod", "/dashboard/oversight",
    "/dashboard/infrastructure", "/profile", "/change-password",
})


def _default_nav_gate(route: str) -> list[str]:
    if route.startswith("/platform/") or "/platform/legacy" in route:
        return ["platform:manage"]
    if "/access" in route:
        return ["role:manage", "user:view", "user:manage"]
    if "/calendar" in route or "/scheduled-actions" in route or "/slot-definitions" in route or "/planning-grids" in route or "/timetable" in route:
        return ["academic:manage", "config:update", "schedule:view"]
    if "/classes" in route or "/allocation" in route:
        return ["academic:view", "academic:manage"]
    if "/attendance" in route or "/absentees" in route:
        return ["attendance:view", "session:view"]
    if "/curriculum" in route or "/resources" in route:
        return ["curriculum:view", "resource:view"]
    if "/leave" in route:
        return ["leave:view", "leave:approve"]
    if "/reports" in route or "/progress" in route:
        return ["report:view", "student:view"]
    if "/students" in route:
        return ["student:view"]
    if "/notifications" in route or "/support" in route:
        return ["notification:view"]
    if "/pin" in route or "/smartboards" in route:
        return ["smartboard:view"]
    if "/infrastructure/" in route:
        return ["config:update"]
    return ["academic:view", "config:update"]


NAVIGATION = tuple(
    {
        **entry,
        "any_of_perms": (entry.get("any_of_perms") or []) or (
            [] if (entry.get("perms") or entry.get("capability") or entry["route"] in _UNIVERSAL_NAV_ROUTES)
            else _default_nav_gate(entry["route"])
        ),
    }
    for entry in NAVIGATION
)
=======
# Single source of truth for route -> module, so the AdminPanel can render a
# real "Module not enabled" screen for a disabled module's URL.
ROUTE_MODULES: dict[str, str] = {
    n["route"]: n["module"] for n in NAVIGATION if n.get("module")
}
>>>>>>> ba250532 (feat(p0): zero-optional provisioning, module gating, and governance fixes)


def _nav_permitted(n: dict, *, modules: set[str], permissions: set[str],
                   capability_denied: set[str], axis: str) -> bool:
    """Single filter for NAVIGATION, shared by tenant and platform responses."""
    module = n.get("module")
    if module and module not in modules:
        return False
    capability = n.get("capability")
    if capability and capability in capability_denied:
        return False
    axes = n.get("axes") or []
    if axes and axis not in axes:
        return False
    perms = n.get("perms") or []
    if perms and not all(p in permissions for p in perms):
        return False
    any_perms = n.get("any_of_perms") or []
    if any_perms and not any(p in permissions for p in any_perms):
        return False
    return True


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


@router.get("/api/v1/me/dashboard")
async def my_dashboard(
    ctx: AuthContext = Depends(authorize()),
):
    """Permission-aware composable dashboard manifest (Phase 1 BFF)."""
    from app.core.tenancy.context import get_tenant_context
    from app.modules.me.dashboard_service import build_dashboard_manifest

    if not ctx.institution_id:
        return {"domains": [], "alerts": [], "quick_actions": [], "widgets": []}
    factory = get_session_factory()
    async with factory() as session:
        return await build_dashboard_manifest(
            session,
            user_id=ctx.user_id,
            role=ctx.role,
            institution_id=ctx.institution_id,
            modules=frozenset(str(m) for m in (get_tenant_context().modules if get_tenant_context() else ())),
        )


@router.get("/api/v1/me/context")
async def my_context(
    auth: tuple[str, Any] = Depends(authorize_me()),
):
    """The single UI source of truth: identity, plan, modules, rights, dashboards.

    The AdminPanel builds its sidebar, dashboard cards and action gates from
    this response. It must never hard-code a module/role decision.
    """
    kind, principal = auth
    if kind == "org":
        org_name, org_slug = principal.organization_id, principal.organization_id
        try:
            from app.core.tenancy.context import system_context
            from app.models.organization import Organization

            with system_context("me-org"):
                async with get_session_factory() as s:
                    org = await s.get(Organization, principal.organization_id)
                    if org is not None:
                        org_name, org_slug = org.name, org.slug
        except Exception:
            pass
        return {
            "tenant_id": None,
            "organization": {
                "id": principal.organization_id,
                "name": org_name,
                "slug": org_slug,
                "org_role": principal.org_role,
            },
            "active_institution_id": None,
            "active_unit_type": None,
            "accessible_institutions": [],
            "role": principal.org_role,
            "persona": None,
            "plan": "organization",
            "modules": [],
            "module_access": {},
            "surfaces": [],
            "capabilities": [],
            "capability_denied": [],
            "persona_presence": {},
            "authority_template": None,
            "role_definition": None,
            "role_axis": "org",
            "permissions": [],
            "template": "organization",
            "dashboards": [],
            "navigation": [],
            "route_modules": dict(ROUTE_MODULES),
        }
    ctx: AuthContext = principal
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
            "route_modules": dict(ROUTE_MODULES),
            "organization": None,
            "active_institution_id": None,
            "active_unit_type": None,
            "accessible_institutions": [],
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
                    "logo_url": inst.logo_url,
                    "banner_url": inst.banner_url,
                    "watermark_url": inst.watermark_url,
                    "motto": inst.motto,
                    "managing_trust_name": inst.managing_trust_name,
                    "established_year": inst.established_year,
                    "website_url": inst.website_url,
                    "district": inst.district,
                    "admissions_phone": inst.admissions_phone,
                    "whatsapp_number": inst.whatsapp_number,
                    "official_codes": inst.official_codes or {},
                    "branding": {
                        "primary_color": inst.primary_color,
                        "watermark_mode": inst.watermark_mode,
                        "watermark_opacity": inst.watermark_opacity,
                        "watermark_placement": inst.watermark_placement,
                        "watermark_apply_to": inst.watermark_apply_to or {},
                    },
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
            from app.core.tenancy.capabilities import PERMISSION_TO_CAPABILITIES
            derived_caps: set[str] = set()
            for perm_code in ctx.permissions:
                derived_caps.update(PERMISSION_TO_CAPABILITIES.get(perm_code, []))
            capabilities = set(structure.get(persona, frozenset())) | derived_caps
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
    organization, active_institution_id, active_unit_type, accessible_institutions = (
        await _org_context_payload(ctx)
    )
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
        "navigation": [n for n in NAVIGATION if _nav_permitted(
            n, modules=module_codes, permissions=set(ctx.permissions),
            capability_denied=set(capability_denied),
            axis=(role_definition or {}).get("axis") or "academic",
        )],
        "organization": organization,
        "active_institution_id": active_institution_id,
        "active_unit_type": active_unit_type,
        "first_login_completed": getattr(ctx, "first_login_completed", True),
        "must_change_password": getattr(ctx, "must_change_password", False),
        "accessible_institutions": accessible_institutions,
        "route_modules": dict(ROUTE_MODULES),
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
