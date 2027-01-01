"""Permission-aware dashboard BFF — composes only authorized widgets."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy.access import resolve_access


def _widget(wid: str, module: str, zone: str, status: str, scope: str, data: Any) -> dict[str, Any]:
    return {"id": wid, "module": module, "zone": zone, "status": status, "scope": scope, "data": data}


async def build_dashboard_manifest(
    session: AsyncSession, *, user_id: str, role: str, institution_id: str,
    modules: frozenset[str],
) -> dict[str, Any]:
    access = await resolve_access(
        user_id=user_id, role=role, institution_id=institution_id,
        modules=modules, session=session,
    )
    perms = set(access.permissions)
    mods = {str(m) for m in modules}
    scope = "institution"

    alerts: list[dict[str, Any]] = []
    quick_actions: list[dict[str, Any]] = []
    widgets: list[dict[str, Any]] = []

    def _safe(wid: str, module: str, zone: str, fn):
        try:
            data = fn()
        except Exception:
            widgets.append(_widget(wid, module, zone, "error", scope, None))
        else:
            widgets.append(_widget(wid, module, zone, "ok", scope, data))

    # Quick actions derived directly from permissions.
    action_specs = [
        ("admissions.new", "New Admission", "/dashboard/academic/admissions/new", "admission:submit", "admissions"),
        ("admissions.allot", "Section Allotment", "/dashboard/academic/admissions/section-allotment", "admission:submit", "admissions"),
        ("fees.collect", "Collect Fee", "/dashboard/academic/fees/operations", "fee:collect", "fees"),
        ("attendance.mark", "Mark Attendance", "/dashboard/academic/sessions", "session:create", "attendance_core"),
        ("access.manage", "Manage Roles & Access", "/dashboard/access", "role:manage", "admin_console"),
    ]
    for wid, label, route, perm, module in action_specs:
        if perm in perms and module in mods:
            quick_actions.append({"id": wid, "label": label, "route": route, "perm": perm})

    # Setup alerts — each step gated by exact permission + module.
    if ("academic:manage" in perms or "config:update" in perms) and "admin_console" in mods:
        alerts.append({"id": "setup.academic", "severity": "info", "count": 1,
                       "label": "Institution setup: campuses, courses and sections",
                       "route": "/dashboard/academic/structure"})
    if "fees" in mods and ("fee:create" in perms or "fee:manage" in perms or "config:update" in perms):
        alerts.append({"id": "setup.fees", "severity": "info", "count": 1,
                       "label": "Configure fee structures",
                       "route": "/dashboard/academic/fees/structures"})

    # Admissions widgets
    if "admissions" in mods and "admission:view" in perms:
        async def _admissions_summary():
            from app.models.admission import Admission
            total = (await session.execute(
                select(func.count(Admission.id)).where(
                    Admission.institution_id == institution_id, Admission.deleted_at.is_(None)
                )
            )).scalar() or 0
            enrolled = (await session.execute(
                select(func.count(Admission.id)).where(
                    Admission.institution_id == institution_id, Admission.deleted_at.is_(None),
                    Admission.state == "student",
                )
            )).scalar() or 0
            return {"total": total, "enrolled": enrolled, "in_progress": total - enrolled}

        try:
            data = await _admissions_summary()
            widgets.append(_widget("admissions.summary_kpis", "admissions", "kpis", "ok", scope, data))
        except Exception:
            widgets.append(_widget("admissions.summary_kpis", "admissions", "kpis", "error", scope, None))

    # Fees widgets
    if "fees" in mods and ("fee:view" in perms or "fee:collect" in perms):
        async def _fees_summary():
            from app.models.fee import FeeReceipt
            paid = (await session.execute(
                select(func.coalesce(func.sum(FeeReceipt.amount), 0)).where(
                    FeeReceipt.institution_id == institution_id, FeeReceipt.cancelled_at.is_(None)
                )
            )).scalar() or 0
            return {"collected": float(paid)}

        try:
            data = await _fees_summary()
            widgets.append(_widget("fees.collection_snapshot", "fees", "kpis", "ok", scope, data))
        except Exception:
            widgets.append(_widget("fees.collection_snapshot", "fees", "kpis", "error", scope, None))

    # Accounts widgets
    if "accounts" in mods and "accounts:view" in perms:
        widgets.append(_widget("accounts.overview", "accounts", "worklists", "ok", scope, {"available": True}))

    # Attendance / Students / Faculty widgets
    if "attendance_core" in mods and "student:view" in perms:
        async def _students_total():
            from app.models.user import User
            return {"total_students": (await session.execute(
                select(func.count(User.id)).where(User.institution_id == institution_id, User.role == "student", User.is_active.is_(True))
            )).scalar() or 0}
        try:
            widgets.append(_widget("students.total", "attendance_core", "kpis", "ok", scope, await _students_total()))
        except Exception:
            widgets.append(_widget("students.total", "attendance_core", "kpis", "error", scope, None))

    if ("faculty:view" in perms or "employee:view" in perms) and "admin_console" in mods:
        async def _faculty_total():
            from app.models.user import User
            return {"total_faculty": (await session.execute(
                select(func.count(User.id)).where(User.institution_id == institution_id, User.role == "faculty", User.is_active.is_(True))
            )).scalar() or 0}
        try:
            widgets.append(_widget("faculty.total", "admin_console", "kpis", "ok", scope, await _faculty_total()))
        except Exception:
            widgets.append(_widget("faculty.total", "admin_console", "kpis", "error", scope, None))

    if "attendance_core" in mods and ("attendance:view" in perms or "report:view" in perms):
        widgets.append(_widget("attendance.summary", "attendance_core", "kpis", "ok", scope, {"available": True}))

    # Access widget
    if "admin_console" in mods and ("role:manage" in perms or "access:assign" in perms):
        widgets.append(_widget("access.summary", "admin_console", "worklists", "ok", scope, {"available": True}))

    domains = sorted({w["module"] for w in widgets if w["status"] == "ok"} | {a["id"].split(".")[0] for a in alerts})
    return {"domains": domains, "alerts": alerts, "quick_actions": quick_actions, "widgets": widgets}
