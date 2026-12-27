"""Platform service — super-admin operations across every tenant.

Every function here is @platform_level: it runs with NO TenantContext and
must never call scope_select/stamp_instance (those require one). Cross-tenant
access is the point; the ledger is the control. Every mutation writes a
PlatformAuditEvent row before returning — see record_audit().
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from fastapi import HTTPException
from sqlalchemy import func, select

from app.core.tenancy.capabilities import TEMPLATES
from app.core.tenancy.context import platform_level
from app.core.tenancy.entitlements import (
    CATALOG,
    PLAN_MODULES,
    Module,
    ModuleStatus,
    Plan,
    activate_plan,
    effective_modules,
    parse_module,
    parse_plan,
    validate_activation,
)
from app.core.tenancy.host import tenant_hostname
from app.models.board_heartbeat import BoardHeartbeat
from app.models.board_profile import BoardProfile
from app.models.institution import Institution
from app.models.institution_domain import InstitutionDomain
from app.models.institution_module import InstitutionModule
from app.models.platform_audit import PlatformAuditEvent

logger = logging.getLogger(__name__)


# ── Client surfaces: which apps exist per tenant, in which order ─────────────
# Code, name, implied_by_module (None = always available), default priority.
CLIENT_SURFACES: tuple[dict[str, Any], ...] = (
    {"code": "admin_web", "name": "Admin Web Console", "implies": "admin_console", "priority": 1},
    {"code": "faculty_mobile", "name": "Faculty Mobile App", "implies": "attendance_core", "priority": 2},
    {"code": "student_mobile", "name": "Student Mobile App", "implies": "student_app", "priority": 3},
    {"code": "parent_mobile", "name": "Parent Mobile App", "implies": "notifications", "priority": 3},
    {"code": "smartboard", "name": "SmartBoard (classroom display)", "implies": "smartboard", "priority": 2},
    {"code": "bus_unit", "name": "Bus Unit (fleet device)", "implies": "transport", "priority": 4},
    {"code": "watchman_mobile", "name": "Watchman Mobile App", "implies": "campus_perimeter", "priority": 4},
    {"code": "public_web", "name": "Public Web (promos, info)", "implies": None, "priority": 5},
)

# Functions inside each surface. Every function is backed by exactly one
# module; reserved/unshipped modules are hidden (never rendered at all).
SURFACE_FUNCTIONS: dict[str, tuple[dict[str, str], ...]] = {
    "admin_web": (
        {"code": "dashboard", "label": "Dashboard & reports", "module": "attendance_core"},
        {"code": "people", "label": "Students & faculty", "module": "admin_console"},
        {"code": "timetable", "label": "Timetable & sessions", "module": "attendance_core"},
        {"code": "settings", "label": "Settings", "module": "admin_console"},
        {"code": "leaves", "label": "Leave approvals", "module": "leaves"},
    ),
    "faculty_mobile": (
        {"code": "schedule", "label": "My schedule", "module": "attendance_core"},
        {"code": "mark", "label": "Mark attendance", "module": "attendance_core"},
        {"code": "leaves", "label": "Apply leave", "module": "leaves"},
        {"code": "notify", "label": "Notifications", "module": "notifications"},
        {"code": "resources", "label": "Resources", "module": "resources"},
        {"code": "curriculum", "label": "Curriculum & topics", "module": "syllabus"},
    ),
    "student_mobile": (
        {"code": "dashboard", "label": "Dashboard", "module": "attendance_core"},
        {"code": "attendance", "label": "My attendance", "module": "attendance_core"},
        {"code": "timetable", "label": "Timetable", "module": "attendance_core"},
        {"code": "leave", "label": "Apply leave", "module": "leaves"},
        {"code": "resources", "label": "Resources", "module": "resources"},
        {"code": "fees", "label": "Fees & receipts", "module": "fees"},
    ),
    "parent_mobile": (
        {"code": "child", "label": "Child status & schedule", "module": "notifications"},
        {"code": "attendance", "label": "Attendance view", "module": "notifications"},
        {"code": "notify", "label": "Notifications", "module": "notifications"},
    ),
    "smartboard": (
        {"code": "live", "label": "Live period & roster", "module": "smartboard"},
        {"code": "media", "label": "Media push & promo poster", "module": "media_push"},
        {"code": "notify", "label": "Board notifications", "module": "notifications"},
    ),
    "bus_unit": (
        {"code": "pair", "label": "Pairing", "module": "transport"},
        {"code": "trips", "label": "Trips & taps", "module": "transport"},
        {"code": "position", "label": "Position reporting", "module": "transport"},
    ),
    "public_web": (
        {"code": "promo", "label": "Promo posters", "module": "media_push"},
    ),
}


async def record_audit(
    session: Any,
    *,
    actor_id: str,
    actor_email: str | None,
    institution_id: str | None,
    action: str,
    detail: dict[str, Any] | None = None,
    reason: str | None = None,
) -> PlatformAuditEvent:
    """Append one ledger row. Called by every platform mutation."""
    payload = detail or {}
    row = PlatformAuditEvent(
        id=f"pa_{uuid.uuid4().hex[:24]}",
        actor_id=actor_id,
        actor_email=actor_email,
        institution_id=institution_id,
        action=action,
        reason=reason or payload.get("reason"),
        detail=payload,
        created_at=datetime.now(UTC),
    )
    session.add(row)
    # The before_commit guard accepts either a pending row or this marker;
    # the marker survives SQLAlchemy autoflush during the same transaction.
    session.info.setdefault("platform_audit_event_ids", []).append(row.id)
    await session.flush()
    return row


def require_super_admin(ctx: Any) -> None:
    """Guard: only the platform operator. School admins get 403 (I5)."""
    # The platform branch of authorize() resolves a platform_admins row and
    # carries no institution. A school user with a stray `super_admin` role
    # must never inherit the console.
    if getattr(ctx, "role", "") != "super_admin" or getattr(ctx, "institution_id", None) is not None:
        raise HTTPException(status_code=403, detail={"error_code": "PLATFORM_REQUIRED"})


@platform_level
async def dashboard(session: Any) -> dict[str, Any]:
    """Platform-only KPIs. Never derived from tenant operational records.

    Super Admin sees tenant identity/status, entitlement metadata and the
    audit ledger — never student/staff/ID card/RFID/attendance data.
    """
    live = int(await session.scalar(select(func.count(Institution.id)).where(Institution.status == "active")) or 0)
    suspended = int(await session.scalar(select(func.count(Institution.id)).where(Institution.status == "suspended")) or 0)
    archived = int(await session.scalar(select(func.count(Institution.id)).where(Institution.status == "archived")) or 0)
    shipping = sum(1 for s in CATALOG.values() if s.status is ModuleStatus.SHIPPING)

    recent = (await session.execute(select(PlatformAuditEvent).order_by(PlatformAuditEvent.created_at.desc()).limit(10))).scalars().all()

    # Entitlement expiry is platform metadata, not tenant operational data.
    expiring: list[dict[str, Any]] = []
    soon = datetime.now(UTC) + timedelta(days=30)
    for row in (
        await session.execute(
            select(InstitutionModule.institution_id, InstitutionModule.module_code, InstitutionModule.expires_at).where(
                InstitutionModule.expires_at.is_not(None), InstitutionModule.expires_at <= soon, InstitutionModule.enabled.is_(True)
            )
        )
    ).all():
        expiring.append(
            {"tenant": row[0], "module": row[1], "expires_at": row[2].isoformat() if row[2] else None}
        )

    # Attention items are derived only from institution status and entitlement
    # metadata — never from tenant people or activity records.
    attention: list[dict[str, Any]] = []
    for inst in (await session.execute(select(Institution).order_by(Institution.name))).scalars().all():
        if inst.status != "active":
            attention.append({"tenant": inst.id, "kind": "status", "text": f"{inst.name} is {inst.status} — review before reactivation"})

    return {
        "live_tenants": live,
        "suspended": suspended,
        "archived": archived,
        "modules_shipping": shipping,
        "expiring": expiring,
        "attention": attention,
        "recent_activity": [
            {
                "id": r.id,
                "actor": r.actor_email or r.actor_id,
                "action": r.action,
                "tenant": r.institution_id,
                "at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in recent
        ],
    }


@platform_level
async def list_institutions(session: Any, q: str = "", status: str = "") -> list[dict[str, Any]]:
    """One row per tenant with plan, module and user counts."""
    stmt = select(Institution).order_by(Institution.name)
    if status:
        stmt = stmt.where(Institution.status == status)
    rows = (await session.execute(stmt)).scalars().all()
    out = []
    for inst in rows:
        if q and q.lower() not in f"{inst.name} {inst.slug} {inst.id}".lower():
            continue
        mod_count = int(
            await session.scalar(
                select(func.count(InstitutionModule.institution_id)).where(
                    InstitutionModule.institution_id == inst.id, InstitutionModule.enabled.is_(True)
                )
            )
            or 0
        )
        from app.models.board_profile import BoardProfile
        from app.models.user import User

        user_count = int(await session.scalar(select(func.count(User.id)).where(User.institution_id == inst.id)) or 0)
        board_count = int(
            await session.scalar(
                select(func.count(BoardProfile.id)).where(BoardProfile.institution_id == inst.id)
            )
            or 0
        )
        # Only activations that actually carry a plan code define the tenant plan.
        # Ordering by date alone can pick a later module row with plan_code NULL.
        plan_row = (
            await session.execute(
                select(InstitutionModule.plan_code)
                .where(
                    InstitutionModule.institution_id == inst.id,
                    InstitutionModule.plan_code.is_not(None),
                )
                .order_by(InstitutionModule.activated_at.desc())
                .limit(1)
            )
        ).first()
        plan = plan_row[0] if plan_row else None
        out.append(
            {
                "id": inst.id,
                "slug": inst.slug,
                "name": inst.name,
                "timezone": inst.timezone,
                "status": inst.status,
                "organization_id": str(inst.organization_id) if inst.organization_id else None,
                "unit_type": getattr(inst, "unit_type", None) or "academic",
                "plan_code": plan,
                "module_count": mod_count,
                "user_count": user_count,
                "board_count": board_count,
                "address": tenant_hostname(inst.slug),
            }
        )
    return out


@platform_level
async def get_institution(session: Any, institution_id: str) -> dict[str, Any]:
    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    summary = (await list_institutions(session))
    row = next((r for r in summary if r["id"] == institution_id), None) or {
        "id": inst.id, "slug": inst.slug, "name": inst.name, "timezone": inst.timezone,
        "status": inst.status, "plan_code": None, "module_count": 0, "user_count": 0,
        "board_count": 0, "address": tenant_hostname(inst.slug),
    }
    mods = (await session.execute(select(InstitutionModule).where(InstitutionModule.institution_id == institution_id))).scalars().all()
    domains = (await session.execute(select(InstitutionDomain.domain).where(InstitutionDomain.institution_id == institution_id))).scalars().all()

    # Platform-owned metadata only: identity, entitlement rows and domains.
    detail = dict(row)
    detail.update(
        {
            # Round-trip the editable identity so the console can show real
            # values instead of 13 blank boxes.
            **{field: getattr(inst, field, None) for field in PROFILE_FIELDS},
            "isolation_mode": inst.isolation_mode,
            "created_at": inst.created_at,
            "domains": list(domains),
            "modules": [
                {
                    "module_code": m.module_code,
                    "enabled": bool(m.enabled),
                    "plan_code": m.plan_code,
                    "expires_at": m.expires_at.isoformat() if m.expires_at else None,
                }
                for m in mods
            ],
        }
    )
    return detail


@platform_level
async def catalog(session: Any) -> list[dict[str, Any]]:
    """Module registry with tenant census."""
    out = []
    for code, spec_ in CATALOG.items():
        tenants = int(
            await session.scalar(
                select(func.count(InstitutionModule.institution_id)).where(
                    InstitutionModule.module_code == code.value, InstitutionModule.enabled.is_(True)
                )
            )
            or 0
        )
        out.append(
            {
                "module_code": code.value,
                "status": spec_.status.value,
                "requires": sorted(m.value for m in spec_.requires),
                "clients": list(spec_.clients),
                "summary": spec_.summary,
                "tenants_live": tenants,
            }
        )
    return out


@platform_level
async def create_institution(
    session: Any, *, name: str, slug: str, timezone: str, plan: str | None = None,
    modules: list[str] | None = None,
    organization_id: str | None = None, unit_type: str = "academic",
    actor_id: str, actor_email: str | None, reason: str | None = None,
) -> dict[str, Any]:
    """Onboard one tenant: identity + default domain + explicitly granted modules.

    Zero-optional-by-default: without an explicit plan or module list, only
    admin_console is enabled so the institution admin can sign in and configure
    setup. Feature switches are Super Admin decisions, never implicit defaults.

    The tenant is created in `provisioning`, **not** `active`.

    A tenant that is `active` before it has a department, a term, a
    timetable or a single person is a tenant the school can sign in to and
    find broken. The lifecycle gate (`app/core/tenant_lifecycle.py`) makes
    that state explicit: the tenant is created, the operator configures it,
    the readiness gate says whether it is ready, and only then does it go
    live. See `docs/architecture/INSTITUTION_MODEL.md` §10.
    """
    if await session.get(Institution, slug) is not None:
        raise HTTPException(status_code=409, detail={"error_code": "SLUG_TAKEN"})
    if modules is not None:
        from app.core.tenancy.entitlements import Module, parse_module, validate_activation

        requested = {parse_module(code) for code in modules} | {Module.ADMIN_CONSOLE}
        validate_activation(requested)
        granted = sorted(code.value for code in requested)
        plan_code = None
    elif plan:
        plan_enum = parse_plan(plan)
        activation = activate_plan(plan_enum)
        granted = sorted(code.value for code in activation.granted)
        plan_code = plan_enum.value
    else:
        granted = ["admin_console"]
        plan_code = None
    now = datetime.now(UTC)
    if organization_id is None:
        # Standalone institutions still belong to a 1:1 Organization.
        from app.models.organization import Organization

        organization_id = f"org_{uuid.uuid4().hex[:40]}"
        session.add(
            Organization(
                id=organization_id,
                name=name,
                slug=f"org-{slug}"[:100],
                status="active",
                created_at=now,
                updated_at=now,
            )
        )
    inst = Institution(
        id=slug, slug=slug, name=name, timezone=timezone, status="provisioning",
        organization_id=organization_id, unit_type=unit_type,
    )
    session.add(inst)
    # Persist the institution first: financial_years has a FK to institutions.
    await session.flush()
    # Every new unit starts with an active Indian FY so Accounts/Fees voucher
    # numbering works on a fresh production DB without manual master seeding.
    from datetime import date

    from app.models.accounts import FinancialYear

    today = now.date()
    fy_start = date(today.year if today.month >= 4 else today.year - 1, 4, 1)
    fy_end = date(fy_start.year + 1, 3, 31)
    fy_code = f"FY{fy_start.year % 100:02d}-{fy_end.year % 100:02d}"
    session.add(
        FinancialYear(
            id=f"fy_{uuid.uuid4().hex[:24]}",
            institution_id=slug,
            code=fy_code,
            name=f"Financial Year {fy_code}",
            starts_on=fy_start,
            ends_on=fy_end,
            is_active=True,
            created_at=now,
        )
    )
    # financial_years has FORCE RLS with no platform bypass (G-19): bind the
    # GUC to the new tenant for this transaction so the FY insert is permitted.
    if getattr(session.bind, "dialect", None) and session.bind.dialect.name == "postgresql":
        with session.no_autoflush:
            await session.execute(
                sa.text("SELECT set_config('app.current_institution_id', :tid, true)"), {"tid": slug}
            )
        await session.flush()
        with session.no_autoflush:
            await session.execute(
                sa.text("SELECT set_config('app.current_institution_id', '', true)")
            )
    session.add(
        InstitutionDomain(
            id=f"dom_{uuid.uuid4().hex[:24]}",
            institution_id=slug,
            domain=tenant_hostname(slug),
            is_primary=True,
            tls_status="issued",
            verified_at=now,
            created_at=now,
        )
    )
    for code in granted:
        session.add(
            InstitutionModule(
                institution_id=slug,
                module_code=code,
                enabled=True,
                access_mode="active",
                plan_code=plan_code,
                activated_at=now,
            )
        )

    # The campus's roles. A new institution starts with the platform's
    # catalogue - principal, admin, HOD, faculty and the rest - and from
    # that moment it owns them: it can rename them, change what they
    # grant, add its own, and decide who holds them.
    from app.core.rbac.system_roles import seed_institution_roles

    role_count = await seed_institution_roles(
        session, slug, preset_key="departmental", actor=actor_id
    )

    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email, institution_id=slug,
        action="TENANT_CREATED",
        reason=reason,
        detail={
            "name": name,
            "plan": plan_code,
            "granted": granted,
            "roles": role_count,
            "lifecycle_state": "provisioning",
            "reason": reason,
        },
    )
    await session.commit()
    return {
        "id": slug,
        "slug": slug,
        "name": name,
        "address": tenant_hostname(slug),
        "state": "provisioning",
        "next_actions": ["begin_configuration", "cancel"],
    }


@platform_level
async def set_module(session: Any, *, institution_id: str, module_code: str, enabled: bool, access_mode: str | None = None, plan_code: str | None = None, with_dependencies: bool = False, actor_id: str, actor_email: str | None) -> dict[str, Any]:
    """Set module access mode. Enabling validates `requires`; disabling never deletes rows.

    `enabled` is retained for legacy callers and kept strictly in sync as
    `enabled = (access_mode == 'active')`, so an unmigrated gate fails closed
    on writes during `grace_read_only`.
    """
    from app.core.tenancy.errors import TenancyError
    from app.core.tenancy.versioning import bump_entitlement_version

    if access_mode is not None and access_mode not in ("active", "grace_read_only", "disabled"):
        raise HTTPException(status_code=400, detail={"error_code": "INVALID_ACCESS_MODE"})
    effective_mode = access_mode or ("active" if enabled else "disabled")
    effective_enabled = effective_mode == "active"

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    parse_module(module_code)
    if effective_enabled:
        current = {
            m for (m,) in (await session.execute(select(InstitutionModule.module_code).where(InstitutionModule.institution_id == institution_id, InstitutionModule.enabled.is_(True)))).all()
            if m
        }
        # Only THIS module's dependency closure is validated. Pre-existing
        # inconsistencies in other rows (e.g. syllabus on while admin is off)
        # are pruned at read time by effective_modules — they must not block
        # unrelated changes.
        closure: set[str] = set()
        pending = [module_code]
        while pending:
            code = pending.pop()
            if code in closure:
                continue
            closure.add(code)
            for dep in list(CATALOG[parse_module(code)].requires):
                if dep.value not in closure:
                    pending.append(dep.value)
        chain: list[str] = sorted(closure - {module_code} - set(current)) if with_dependencies else []
        wanted = set(current) | {module_code} | set(chain)
        missing = sorted(closure - wanted)
        if missing:
            raise HTTPException(
                status_code=400,
                detail={"error_code": "MODULE_DEPENDENCY", "message": f"module {module_code} requires {missing[0]}"},
            ) from None
        try:
            validate_activation({parse_module(c) for c in closure})
        except TenancyError as exc:
            raise HTTPException(status_code=400, detail={"error_code": exc.code, "message": str(exc)}) from None
        now = datetime.now(UTC)
        for code in [module_code, *chain]:
            existing = await session.get(InstitutionModule, (institution_id, code))
            if existing is None:
                session.add(
                    InstitutionModule(
                        institution_id=institution_id, module_code=code, enabled=True,
                        access_mode="active", plan_code=plan_code, activated_at=now,
                    )
                )
            else:
                existing.enabled = True
                existing.access_mode = "active"
                existing.disabled_at = None
                if plan_code:
                    existing.plan_code = plan_code
        await record_audit(
            session, actor_id=actor_id, actor_email=actor_email, institution_id=institution_id,
            action="MODULE_ACTIVATED", detail={"module": module_code, "with_dependencies": chain, "access_mode": effective_mode},
        )
        version = await bump_entitlement_version(session, institution_id)
        await session.commit()
        return {"institution_id": institution_id, "module_code": module_code, "enabled": True, "access_mode": effective_mode, "entitlement_version": version, "activated_chain": chain}
    row = await session.get(InstitutionModule, (institution_id, module_code))
    now = datetime.now(UTC)
    if row is None:
        row = InstitutionModule(
            institution_id=institution_id, module_code=module_code,
            enabled=effective_enabled, access_mode=effective_mode,
            plan_code=plan_code, activated_at=now,
        )
        session.add(row)
    else:
        row.enabled = effective_enabled
        row.access_mode = effective_mode
        row.disabled_at = None if effective_enabled else now
        if plan_code:
            row.plan_code = plan_code
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email, institution_id=institution_id,
        action="MODULE_ACCESS_CHANGED",
        detail={"module": module_code, "access_mode": effective_mode},
    )
    version = await bump_entitlement_version(session, institution_id)
    await session.commit()
    return {
        "institution_id": institution_id,
        "module_code": module_code,
        "enabled": effective_enabled,
        "access_mode": effective_mode,
        "entitlement_version": version,
    }


@platform_level
async def set_status(session: Any, *, institution_id: str, status: str, actor_id: str, actor_email: str | None) -> dict[str, Any]:
    """Move a tenant between lifecycle states — through the guarded machine.

    This used to be a bare column write: `inst.status = status`, with no
    check on where the tenant was or where it was going. That is how an
    archived tenant came back to life without a single onboarding step
    being performed.

    It is now a thin adapter over the lifecycle machine, so it can only
    perform a move the machine declares. The moves that need a gate or a
    reason are refused here with a pointer to the transition route, which
    is where those moves belong.

    Prefer `POST /api/v1/platform/institutions/{id}/lifecycle/transition`.
    """
    from app.core.tenant_lifecycle import actions_from
    from app.services.tenant_lifecycle_service import (
        LifecycleServiceError,
        transition,
    )

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})

    current = str(inst.status)
    legal = sorted(actions_from(current))

    # The target status tells us which move the caller means. Only the
    # single-step moves are reachable from here.
    ACTION_FOR_STATUS = {
        "suspended": "suspend",
        "active": "resume",
    }
    action = ACTION_FOR_STATUS.get(status)
    if action is None:
        raise HTTPException(
            status_code=409,
            detail={
                "error_code": "USE_LIFECYCLE_TRANSITION",
                "message": (
                    f"{status!r} is not reachable in one step from {current!r}. "
                    f"Legal moves here: {', '.join(legal)}. "
                    "Use POST /api/v1/platform/institutions/{id}/lifecycle/transition."
                ),
            },
        )
    if action not in legal:
        raise HTTPException(
            status_code=409,
            detail={
                "error_code": "ILLEGAL_TRANSITION",
                "message": (
                    f"The {action!r} move is not legal from {current!r}. "
                    f"Legal moves here: {', '.join(legal)}."
                ),
            },
        )
    if action in ("suspend", "begin_exit"):
        # These need a reason, and the reason is the whole point.
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "REASON_REQUIRED",
                "message": (
                    f"The {action!r} move needs a reason. "
                    "Use POST /api/v1/platform/institutions/{id}/lifecycle/transition."
                ),
            },
        )

    try:
        out = await transition(
            session,
            institution_id=institution_id,
            action=action,
            actor_id=actor_id,
            actor_email=actor_email,
        )
    except LifecycleServiceError as exc:
        raise HTTPException(status_code=409, detail={"error_code": "TRANSITION_REFUSED", "message": str(exc)}) from exc
    await session.commit()
    return {"id": institution_id, "status": out["to_state"], "from_status": current}


@platform_level
async def list_audit(session: Any, *, institution_id: str = "", limit: int = 50) -> list[dict[str, Any]]:
    stmt = select(PlatformAuditEvent).order_by(PlatformAuditEvent.created_at.desc()).limit(limit)
    if institution_id:
        stmt = stmt.where(PlatformAuditEvent.institution_id == institution_id)
    rows = (await session.execute(stmt)).scalars().all()
    return [
        {
            "id": r.id, "actor": r.actor_email or r.actor_id, "tenant": r.institution_id,
            "action": r.action, "reason": r.reason, "detail": r.detail,
            "at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


@platform_level
async def list_support(session: Any, *, limit: int = 20) -> list[dict[str, Any]]:
    """Recent support open/close events from the ledger."""
    rows = (
        await session.execute(
            select(PlatformAuditEvent)
            .where(PlatformAuditEvent.action.in_(("SUPPORT_OPENED", "SUPPORT_CLOSED")))
            .order_by(PlatformAuditEvent.created_at.desc())
            .limit(limit)
        )
    ).scalars().all()
    return [
        {"id": r.id, "actor": r.actor_email or r.actor_id, "tenant": r.institution_id, "action": r.action, "reason": r.reason, "detail": r.detail, "at": r.created_at.isoformat() if r.created_at else None}
        for r in rows
    ]


@platform_level
async def list_clients(session: Any, *, institution_id: str) -> list[dict[str, Any]]:
    """Every surface with its resolved enabled state + priority.

    Resolution: explicit row wins; otherwise implied_by_module (module on ->
    surface on) or always-on for the public web. Priority 1 runs first.
    """
    from app.core.tenancy.entitlements import effective_modules
    from app.models.institution_client import InstitutionClient

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    rows = (await session.execute(select(InstitutionModule.module_code, InstitutionModule.enabled, InstitutionModule.expires_at).where(InstitutionModule.institution_id == institution_id))).all()
    modules = effective_modules([(c, bool(e), x) for c, e, x in rows], now=datetime.now(UTC))
    stored = {
        r.client_code: r
        for r in (await session.execute(select(InstitutionClient).where(InstitutionClient.institution_id == institution_id))).scalars().all()
    }
    out = []
    for spec in CLIENT_SURFACES:
        row = stored.get(spec["code"])
        if row is not None:
            enabled, priority = bool(row.enabled), int(row.priority)
        else:
            implies = spec["implies"]
            enabled = implies is None or implies in {str(m) for m in modules}
            priority = int(spec["priority"])
        out.append(
            {
                "code": spec["code"],
                "name": spec["name"],
                "implies": spec["implies"],
                "enabled": enabled,
                "priority": priority,
                "status": row.status if row is not None else "ACTIVE",
                "scopes": list(row.scopes or []) if row is not None else [],
                "has_credential": bool(row is not None and row.secret_hash),
                "modules_serving": sorted(s.code.value for s in CATALOG.values() if spec["name"].split()[0] in s.clients),
            }
        )
    return sorted(out, key=lambda s: (s["priority"], s["code"]))


@platform_level
async def list_functions(session: Any, *, institution_id: str, client_code: str) -> list[dict[str, Any]]:
    """Functions inside one surface — only shipping-backed ones are shown.

    A reserved or unknown module never renders: the function simply does not
    exist yet for this tenant (e.g. Student → Fees, until the fees module ships).
    """
    from app.core.tenancy.entitlements import effective_modules

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    if client_code not in SURFACE_FUNCTIONS:
        raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_CLIENT"})
    from app.models.institution_function_override import InstitutionFunctionOverride

    rows = (await session.execute(select(InstitutionModule.module_code, InstitutionModule.enabled, InstitutionModule.expires_at).where(InstitutionModule.institution_id == institution_id))).all()
    enabled = effective_modules([(c, bool(e), x) for c, e, x in rows], now=datetime.now(UTC))
    override_map = {
        r.function_code: bool(r.enabled)
        for r in (
            await session.execute(
                select(InstitutionFunctionOverride).where(
                    InstitutionFunctionOverride.institution_id == institution_id,
                    InstitutionFunctionOverride.client_code == client_code,
                )
            )
        ).scalars().all()
    }
    out = []
    for fn in SURFACE_FUNCTIONS[client_code]:
        try:
            spec_ = CATALOG[parse_module(fn["module"])]
        except Exception:
            continue  # module unknown (e.g. fees predating the catalog) — hide
        if spec_.status is not ModuleStatus.SHIPPING:
            continue  # reserved — not built yet, never rendered
        out.append(
            {
                "code": fn["code"],
                "label": fn["label"],
                "module": fn["module"],
                "enabled": override_map.get(fn["code"], parse_module(fn["module"]) in enabled),
            }
        )
    return out


@platform_level
async def set_function(
    session: Any,
    *,
    institution_id: str,
    client_code: str,
    function_code: str,
    enabled: bool,
    actor_id: str,
    actor_email: str | None,
) -> dict[str, Any]:
    from app.models.institution_function_override import InstitutionFunctionOverride

    if client_code not in SURFACE_FUNCTIONS:
        raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_CLIENT"})
    if not any(f["code"] == function_code for f in SURFACE_FUNCTIONS[client_code]):
        raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_FUNCTION"})
    row = (
        await session.execute(
            select(InstitutionFunctionOverride).where(
                InstitutionFunctionOverride.institution_id == institution_id,
                InstitutionFunctionOverride.client_code == client_code,
                InstitutionFunctionOverride.function_code == function_code,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = InstitutionFunctionOverride(
            institution_id=institution_id, client_code=client_code, function_code=function_code
        )
        session.add(row)
    row.enabled = enabled
    row.updated_by = actor_id
    await record_audit(
        session,
        actor_id=actor_id,
        actor_email=actor_email,
        institution_id=institution_id,
        action="FUNCTION_SET",
        detail={"client": client_code, "function": function_code, "enabled": enabled},
    )
    await session.commit()
    return {"client_code": client_code, "function_code": function_code, "enabled": enabled}


@platform_level
async def set_client(
    session: Any, *, institution_id: str, client_code: str, enabled: bool | None,
    priority: int | None, reason: str, actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """One switch (or priority) on one surface. Audited."""
    from app.models.institution_client import InstitutionClient

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    spec = next((s for s in CLIENT_SURFACES if s["code"] == client_code), None)
    if spec is None:
        raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_CLIENT"})
    row = await session.get(InstitutionClient, (institution_id, client_code))
    now = datetime.now(UTC)
    if row is None:
        row = InstitutionClient(
            institution_id=institution_id,
            client_code=client_code,
            enabled=True if enabled is None else enabled,
            priority=int(spec["priority"]) if priority is None else priority,
            updated_by=actor_id,
            updated_at=now,
        )
        session.add(row)
    else:
        if enabled is not None:
            row.enabled = enabled
        if priority is not None:
            row.priority = priority
        row.updated_by = actor_id
        row.updated_at = now
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email, institution_id=institution_id,
        action="CLIENT_SET", detail={"client": client_code, "enabled": row.enabled, "priority": row.priority, "reason": reason},
    )
    await session.commit()
    return {
        "institution_id": institution_id,
        "client_code": client_code,
        "enabled": bool(row.enabled),
        "priority": int(row.priority),
    }


@platform_level
async def list_users(
    session: Any, *, institution_id: str, limit: int = 100, role: str = "",
    actor_id: str = "", actor_email: str | None = None,
) -> list[dict[str, Any]]:
    """Read-only roster of ONE tenant, for the operator. Never a workflow UI.

    This is a deliberate, super-admin-gated cross-tenant read (the platform
    operator supports one tenant at a time). Because it exposes tenant PII,
    every access is written to the platform audit ledger — the gate keeps
    the surface narrow, the ledger keeps it accountable.
    """
    from app.models.user import User

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    stmt = (
        select(User.id, User.email, User.name, User.role, User.auth_status)
        .where(User.institution_id == institution_id)
        .order_by(User.role, User.email)
        .limit(limit)
    )
    if role:
        stmt = stmt.where(User.role == role)
    rows = (await session.execute(stmt)).all()
    await record_audit(
        session,
        actor_id=actor_id or "platform",
        actor_email=actor_email,
        institution_id=institution_id,
        action="TENANT_ROSTER_VIEWED",
        reason="operator support",
        detail={"limit": limit, "role": role, "count": len(rows)},
    )
    return [{"id": r.id, "email": r.email, "name": r.name, "role": r.role, "status": r.auth_status} for r in rows]


async def _get_client(session: Any, institution_id: str, client_code: str):
    from app.models.institution_client import InstitutionClient

    row = await session.get(InstitutionClient, (institution_id, client_code))
    if row is None:
        raise HTTPException(status_code=404, detail={"error_code": "CLIENT_NOT_FOUND"})
    return row


@platform_level
async def rotate_client_secret(
    session: Any, *, institution_id: str, client_code: str,
    reason: str, actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Issue a new credential; plaintext is returned exactly once."""
    row = await _get_client(session, institution_id, client_code)
    secret = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    row.secret_hash = hashlib.sha256(secret.encode("utf-8")).hexdigest()
    row.status = "ACTIVE"
    row.rotated_at = now
    row.revoked_at = None
    row.updated_by = actor_id
    row.updated_at = now
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email, institution_id=institution_id,
        action="CLIENT_SECRET_ROTATED",
        detail={"client": client_code, "reason": reason},
    )
    await session.commit()
    return {"institution_id": institution_id, "client_code": client_code, "secret": secret}


@platform_level
async def set_client_scopes(
    session: Any, *, institution_id: str, client_code: str,
    scopes: list[str], reason: str, actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Limit a client to a subset of its permitted functions."""
    row = await _get_client(session, institution_id, client_code)
    allowed = {fn["code"] for fn in SURFACE_FUNCTIONS.get(client_code, ())}
    requested = set(scopes)
    unknown = requested - allowed
    if unknown:
        raise HTTPException(
            status_code=400,
            detail={"error_code": "UNKNOWN_FUNCTION", "message": ", ".join(sorted(unknown))},
        )
    row.scopes = sorted(requested)
    row.updated_by = actor_id
    row.updated_at = datetime.now(UTC)
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email, institution_id=institution_id,
        action="CLIENT_SCOPES_SET",
        detail={"client": client_code, "scopes": row.scopes, "reason": reason},
    )
    await session.commit()
    return {"institution_id": institution_id, "client_code": client_code, "scopes": row.scopes}


@platform_level
async def revoke_client(
    session: Any, *, institution_id: str, client_code: str,
    reason: str, actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Permanently revoke a client credential (the row stays for audit)."""
    row = await _get_client(session, institution_id, client_code)
    now = datetime.now(UTC)
    row.status = "REVOKED"
    row.secret_hash = None
    row.revoked_at = now
    row.updated_by = actor_id
    row.updated_at = now
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email, institution_id=institution_id,
        action="CLIENT_REVOKED",
        detail={"client": client_code, "reason": reason},
    )
    await session.commit()
    return {"institution_id": institution_id, "client_code": client_code, "status": "REVOKED"}


PROFILE_FIELDS = (
    "name",
    "timezone",
    "legal_name",
    "display_name",
    "institution_type",
    "affiliation_board",
    "affiliation_code",
    "address_line1",
    "address_line2",
    "city",
    "state",
    "postal_code",
    "country",
    "contact_email",
    "contact_phone",
    "fiscal_year_start_month",
    "progression_rule",
)


@platform_level
async def update_profile(session: Any, *, institution_id: str, fields: dict[str, Any], actor_id: str, actor_email: str | None) -> dict[str, Any]:
    """Edit tenant identity metadata. Whitelisted fields only; fully audited."""
    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    if "institution_type" in fields and fields["institution_type"] is not None:
        from app.core.institution_identity import (
            IdentityMismatchError,
            assert_identity_agreement,
        )

        try:
            await assert_identity_agreement(
                session, institution_id, institution_type=str(fields["institution_type"])
            )
        except IdentityMismatchError as exc:
            raise HTTPException(
                status_code=400,
                detail={"error_code": "IDENTITY_MISMATCH", "message": str(exc)},
            ) from exc
    changed: dict[str, Any] = {}
    for field in PROFILE_FIELDS:
        if field in fields and fields[field] is not None:
            setattr(inst, field, fields[field])
            changed[field] = fields[field]
    inst.updated_at = datetime.now(UTC)
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email, institution_id=institution_id,
        action="TENANT_PROFILE", detail={**changed},
    )
    await session.commit()
    return {"id": institution_id, "changed": sorted(changed)}


@platform_level
async def get_matrix(session: Any, *, institution_id: str, template: str | None = None) -> dict[str, Any]:
    """Persona × capability matrix, resolved from the module ceiling + overrides."""
    from app.core.tenancy.capabilities import PERSONAS, effective_template, persona_matrix
    from app.core.tenancy.entitlements import effective_modules
    from app.models.role_capability import RoleCapability

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    rows = (await session.execute(select(InstitutionModule.module_code, InstitutionModule.enabled, InstitutionModule.expires_at).where(InstitutionModule.institution_id == institution_id))).all()
    modules = effective_modules([(c, bool(e), x) for c, e, x in rows], now=datetime.now(UTC))
    template = template or await effective_template(session, institution_id)
    overrides: dict[tuple[str, str], bool] = {
        (r.persona, r.capability): bool(r.allowed)
        for r in (await session.execute(select(RoleCapability).where(RoleCapability.institution_id == institution_id))).scalars().all()
    }
    return {
        "institution_id": institution_id,
        "template": template,
        "personas": sorted(PERSONAS),
        "matrix": persona_matrix(template=template, modules=modules, overrides=overrides),
    }


@platform_level
async def set_capability(
    session: Any, *, institution_id: str, persona: str, capability: str, allowed: bool,
    reason: str, actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """One switch in the matrix. Audited; never deletes other rows."""
    from app.core.tenancy.capabilities import PERSONAS, Capability
    from app.models.role_capability import RoleCapability

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    if persona not in PERSONAS:
        raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_PERSONA"})
    try:
        cap = Capability(capability)
    except ValueError:
        raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_CAPABILITY"}) from None
    row = await session.get(RoleCapability, (institution_id, persona, cap.value))
    now = datetime.now(UTC)
    if row is None:
        row = RoleCapability(
            institution_id=institution_id, persona=persona, capability=cap.value,
            allowed=allowed, updated_by=actor_id, updated_at=now,
        )
        session.add(row)
    else:
        row.allowed = allowed
        row.updated_by = actor_id
        row.updated_at = now
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email, institution_id=institution_id,
        action="CAPABILITY_SET", detail={"persona": persona, "capability": cap.value, "allowed": allowed, "reason": reason},
    )
    await session.commit()
    return {"institution_id": institution_id, "persona": persona, "capability": cap.value, "allowed": allowed}


@platform_level
async def get_persona_structure(
    session: Any, *, institution_id: str
) -> dict[str, Any]:
    """The institution's authority topology and effective rights per persona.

    Presence defaults to True for every persona, so an institution that has
    never configured a structure keeps today's behaviour. A persona marked
    absent shows zero rights of its own; its rights are reported under
    `inherited_by` so the operator can see exactly where authority moved.
    """
    from app.core.settings import get_setting
    from app.core.tenancy.capabilities import (
        PERSONA_ORDER,
        PERSONA_PARENT,
        TOP_PERSONA,
        Capability,
        resolve_structure,
        rollup_target,
    )
    from app.models.institution_persona import InstitutionPersona
    from app.models.role_capability import RoleCapability

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})

    from app.core.tenancy.entitlements import effective_modules as _effective_modules

    module_rows = (
        await session.execute(
            select(
                InstitutionModule.module_code,
                InstitutionModule.enabled,
                InstitutionModule.expires_at,
            ).where(InstitutionModule.institution_id == institution_id)
        )
    ).all()
    modules = _effective_modules(
        [(c, bool(e), x) for c, e, x in module_rows], now=datetime.now(UTC)
    )
    from app.core.tenancy.capabilities import effective_template

    template = await effective_template(session, institution_id)

    stored_presence = {
        r.persona: bool(r.present)
        for r in (
            await session.execute(
                select(InstitutionPersona).where(
                    InstitutionPersona.institution_id == institution_id
                )
            )
        ).scalars().all()
    }
    presence = {p: stored_presence.get(p, True) for p in PERSONA_ORDER}

    overrides = {
        (r.persona, r.capability): bool(r.allowed)
        for r in (
            await session.execute(
                select(RoleCapability).where(RoleCapability.institution_id == institution_id)
            )
        ).scalars().all()
    } if await _table_exists(session, "role_capabilities") else {}

    effective = resolve_structure(
        template=template, modules=modules, presence=presence, overrides=overrides
    )

    personas = []
    inherited_by: dict[str, list[str]] = {p: [] for p in PERSONA_ORDER}
    for persona in reversed(PERSONA_ORDER):
        if persona == TOP_PERSONA or presence[persona]:
            continue
        target = rollup_target(persona, presence)
        inherited_by[target].append(persona)

    for persona in PERSONA_ORDER:
        personas.append(
            {
                "persona": persona,
                "present": presence[persona],
                "parent": PERSONA_PARENT.get(persona),
                "locked": persona == TOP_PERSONA,
                "inherited_from": inherited_by[persona],
                "rights": sorted(c.value for c in effective[persona]),
                "right_count": len(effective[persona]),
            }
        )

    return {
        "institution_id": institution_id,
        "template": template,
        "personas": personas,
        "matrix": {
            persona: {c.value: c in effective[persona] for c in Capability}
            for persona in PERSONA_ORDER
        },
        "capabilities": sorted(c.value for c in Capability),
    }


async def _table_exists(session: Any, name: str) -> bool:
    """SECURITY-012: never interpolate an identifier into SQL.

    Check the name against known ORM tables first, then query
    information_schema with a bound parameter.
    """
    from sqlalchemy import text

    from app.models.base import Base

    if name not in Base.metadata.tables:
        return False
    try:
        row = (
            await session.execute(
                text(
                    "SELECT 1 FROM information_schema.tables "
                    "WHERE table_schema = current_schema() AND table_name = :name"
                ),
                {"name": name},
            )
        ).first()
        return row is not None
    except Exception:
        return False


@platform_level
async def set_persona_presence(
    session: Any,
    *,
    institution_id: str,
    persona: str,
    present: bool,
    actor_id: str,
    actor_email: str | None,
) -> dict[str, Any]:
    """Mark one authority persona present or absent in this institution."""
    from app.core.tenancy.capabilities import PERSONA_ORDER, TOP_PERSONA
    from app.models.institution_persona import InstitutionPersona

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    if persona not in PERSONA_ORDER:
        raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_PERSONA"})
    if persona == TOP_PERSONA and not present:
        raise HTTPException(status_code=400, detail={"error_code": "TOP_AUTHORITY_REQUIRED"})

    row = await session.get(InstitutionPersona, (institution_id, persona))
    now = datetime.now(UTC)
    if row is None:
        row = InstitutionPersona(
            institution_id=institution_id,
            persona=persona,
            present=present,
            updated_by=actor_id,
            updated_at=now,
        )
        session.add(row)
    else:
        row.present = present
        row.updated_by = actor_id
        row.updated_at = now
    await record_audit(
        session,
        actor_id=actor_id,
        actor_email=actor_email,
        institution_id=institution_id,
        action="PERSONA_PRESENCE",
        detail={"persona": persona, "present": present},
    )
    await session.commit()
    return {"institution_id": institution_id, "persona": persona, "present": present}


@platform_level
async def set_capability_template(
    session: Any, *, institution_id: str, template: str, actor_id: str, actor_email: str | None
) -> dict[str, Any]:
    """Choose the institution's authority preset (solo / departmental / committee)."""
    from app.core.settings import set_setting
    from app.core.tenancy.capabilities import TEMPLATES
    from app.core.tenancy.context import tenant_scope

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    if template not in TEMPLATES:
        raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_TEMPLATE"})
    with tenant_scope(institution_id, role="super_admin", status="platform"):
        await set_setting(
            "capability_template", template, scope_type="institution", actor_id=actor_id, session=session
        )
    await record_audit(
        session,
        actor_id=actor_id,
        actor_email=actor_email,
        institution_id=institution_id,
        action="CAPABILITY_TEMPLATE",
        detail={"template": template},
    )
    await session.commit()
    return {"institution_id": institution_id, "template": template}


@platform_level
async def get_org_structure(session: Any, *, institution_id: str) -> dict[str, Any]:
    """The institution's tree, composable bundles and scoped assignments."""
    import json

    from app.models.org_structure import RoleBundle, ScopeAssignment, ScopeNode

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})

    units = (
        (await session.execute(select(ScopeNode).where(ScopeNode.institution_id == institution_id)))
        .scalars().all()
    )
    bundles = (
        (await session.execute(select(RoleBundle).where(RoleBundle.institution_id == institution_id)))
        .scalars().all()
    )
    assignments = (
        (await session.execute(select(ScopeAssignment).where(ScopeAssignment.institution_id == institution_id)))
        .scalars().all()
    )
    return {
        "institution_id": institution_id,
        "units": [
            {
                "id": u.id, "code": u.code, "name": u.name,
                "kind": u.kind, "parent_id": u.parent_id,
                "campus_id": u.campus_id, "department_id": u.department_id,
                "program_id": u.program_id, "section_id": u.section_id,
            }
            for u in units
        ],
        "bundles": [
            {
                "id": b.id, "code": b.code, "name": b.name,
                "capabilities": json.loads(b.capabilities_json),
                "is_system": b.is_system,
            }
            for b in bundles
        ],
        "assignments": [
            {
                "id": a.id, "user_id": a.user_id,
                "scope_node_id": a.scope_node_id, "bundle_id": a.bundle_id,
                "inherit": a.inherit,
            }
            for a in assignments
        ],
    }


@platform_level
async def apply_scope_preset(
    session: Any, *, institution_id: str, preset: str,
    root_admin_user_id: str, actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Seed a starter tree + bundles + root binding, idempotently."""
    from app.services.scope_preset_service import apply_preset as _apply

    try:
        out = await _apply(
            session, institution_id=institution_id,
            preset=preset, root_admin_user_id=root_admin_user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_PRESET", "message": str(exc)})
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=institution_id, action="SCOPE_PRESET_APPLIED",
        detail={"preset": preset, "root_admin_user_id": root_admin_user_id},
    )
    await session.commit()
    return out


@platform_level
async def assign_org_bundle(
    session: Any, *, institution_id: str, user_id: str, scope_node_id: str,
    bundle_id: str, inherit: bool, actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Bind a composable bundle to a person at one tree node."""
    import uuid

    from app.models.org_structure import RoleBundle, ScopeAssignment, ScopeNode

    for model, ident in (
        (ScopeNode, scope_node_id), (RoleBundle, bundle_id),
    ):
        if await session.get(model, ident) is None:
            raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    existing = (
        await session.execute(
            select(ScopeAssignment).where(
                ScopeAssignment.institution_id == institution_id,
                ScopeAssignment.user_id == user_id,
                ScopeAssignment.scope_node_id == scope_node_id,
                ScopeAssignment.bundle_id == bundle_id,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        existing = ScopeAssignment(
            id=f"oa_{uuid.uuid4().hex[:20]}",
            institution_id=institution_id, user_id=user_id,
            scope_node_id=scope_node_id, bundle_id=bundle_id, inherit=inherit,
        )
        session.add(existing)
    else:
        existing.inherit = inherit
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=institution_id, action="ORG_ASSIGNMENT_SET",
        detail={"user_id": user_id, "scope_node_id": scope_node_id, "bundle_id": bundle_id},
    )
    await session.commit()
    return {"id": existing.id, "user_id": user_id, "scope_node_id": scope_node_id, "bundle_id": bundle_id}


@platform_level
async def upsert_role_bundle(
    session: Any, *, institution_id: str, code: str, name: str,
    capabilities: list[str], actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Create or edit a composable bundle from the atomic capability catalog."""
    import json
    import uuid

    from app.core.tenancy.capabilities import Capability
    from app.models.org_structure import RoleBundle

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    valid = {c.value for c in Capability}
    unknown = [c for c in capabilities if c not in valid]
    if unknown:
        raise HTTPException(
            status_code=400,
            detail={"error_code": "UNKNOWN_CAPABILITY", "capabilities": unknown},
        )
    row = (
        await session.execute(
            select(RoleBundle).where(
                RoleBundle.institution_id == institution_id, RoleBundle.code == code
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = RoleBundle(
            id=f"rb_{uuid.uuid4().hex[:20]}",
            institution_id=institution_id, code=code, name=name,
            capabilities_json="[]", is_system=False,
        )
        session.add(row)
    else:
        row.name = name
    row.capabilities_json = json.dumps(sorted(set(capabilities)))
    row.updated_at = datetime.now(UTC)
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=institution_id, action="ROLE_BUNDLE_SAVED",
        detail={"code": code, "capabilities": sorted(set(capabilities))},
    )
    await session.commit()
    return {
        "id": row.id, "code": code, "name": name,
        "capabilities": sorted(set(capabilities)),
    }


@platform_level
async def set_module_seat(
    session: Any, *, institution_id: str, user_id: str,
    module_code: str, enabled: bool, actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Assign or remove one person's licence for a high-value module."""
    from app.core.tenancy.entitlements import parse_module
    from app.models.module_seat import ModuleSeat

    code = parse_module(module_code).value
    row = (
        await session.execute(
            select(ModuleSeat).where(
                ModuleSeat.institution_id == institution_id,
                ModuleSeat.user_id == user_id,
                ModuleSeat.module_code == code,
            )
        )
    ).scalar_one_or_none()
    if enabled and row is None:
        row = ModuleSeat(
            institution_id=institution_id, user_id=user_id,
            module_code=code, assigned_by=actor_id,
        )
        session.add(row)
    elif not enabled and row is not None:
        await session.delete(row)
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=institution_id, action="MODULE_SEAT_SET",
        detail={"user_id": user_id, "module": code, "enabled": enabled},
    )
    await session.commit()
    return {"user_id": user_id, "module": code, "enabled": enabled}


@platform_level
async def transfer_org_assignment(
    session: Any, *, institution_id: str, user_id: str,
    from_unit_id: str, to_unit_id: str, bundle_id: str,
    reason: str, actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Move a person between org nodes (mid-term transfer).

    The old binding is removed and the user's permission epoch is stamped, so
    the very next request on their current token is denied. Historical audit
    rows are untouched — they still show who acted at the time.
    """
    import uuid

    from app.models.org_structure import RoleBundle, ScopeAssignment, ScopeNode
    from app.models.user import User

    for unit_id in (from_unit_id, to_unit_id):
        if await session.get(ScopeNode, unit_id) is None:
            raise HTTPException(status_code=404, detail={"error_code": "UNKNOWN_SCOPE_NODE"})
    if await session.get(RoleBundle, bundle_id) is None:
        raise HTTPException(status_code=404, detail={"error_code": "UNKNOWN_BUNDLE"})

    old = (
        await session.execute(
            select(ScopeAssignment).where(
                ScopeAssignment.institution_id == institution_id,
                ScopeAssignment.user_id == user_id,
                ScopeAssignment.scope_node_id == from_unit_id,
                ScopeAssignment.bundle_id == bundle_id,
            )
        )
    ).scalar_one_or_none()
    if old is None:
        raise HTTPException(status_code=404, detail={"error_code": "ASSIGNMENT_NOT_FOUND"})

    await session.delete(old)
    new_assignment = ScopeAssignment(
        id=f"oa_{uuid.uuid4().hex[:20]}",
        institution_id=institution_id, user_id=user_id,
        scope_node_id=to_unit_id, bundle_id=bundle_id, inherit=True,
    )
    session.add(new_assignment)

    user = await session.get(User, user_id)
    if user is not None:
        user.permission_revoked_at = datetime.now(UTC)

    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=institution_id, action="SCOPE_ASSIGNMENT_TRANSFERRED",
        detail={
            "user_id": user_id, "from_unit_id": from_unit_id,
            "to_unit_id": to_unit_id, "bundle_id": bundle_id, "reason": reason,
        },
    )
    await session.commit()
    return {
        "assignment_id": new_assignment.id,
        "user_id": user_id,
        "from_unit_id": from_unit_id,
        "to_unit_id": to_unit_id,
    }


@platform_level
async def link_scope_node_resource(
    session: Any, *, institution_id: str, unit_id: str,
    resource_type: str, resource_id: str,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Bind a scope node to a real entity for row-level scope.

    ``resource_type`` names one of the typed FK columns; no untyped copy of
    the link is kept. An unknown type or an id from another tenant is refused.
    """
    from app.models.org_structure import ScopeNode

    columns = {
        "campus": "campus_id",
        "department": "department_id",
        "program": "program_id",
        "section": "section_id",
    }
    if resource_type not in columns:
        raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_RESOURCE_TYPE"})
    column = columns[resource_type]

    unit = await session.get(ScopeNode, unit_id)
    if unit is None or unit.institution_id != institution_id:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    if unit.kind == "root":
        raise HTTPException(status_code=409, detail={"error_code": "ROOT_NODE_IMMUTABLE"})

    # Clear the previous link, then set the typed one. The FK enforces that
    # the target exists; tenant ownership is checked below.
    for name in columns.values():
        setattr(unit, name, None)
    setattr(unit, column, resource_id)

    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=institution_id, action="SCOPE_NODE_RESOURCE_LINKED",
        detail={"scope_node_id": unit_id, "resource_type": resource_type, "resource_id": resource_id},
    )
    await session.commit()
    return {"scope_node_id": unit_id, "resource_type": resource_type, "resource_id": resource_id}


@platform_level
async def delete_scope_node(
    session: Any, *, institution_id: str, unit_id: str,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Archive-safe deletion: refuse while children or live bindings exist.

    Permissions must never dangle on a node that no longer exists.
    """
    from app.models.org_structure import ScopeAssignment, ScopeNode

    unit = await session.get(ScopeNode, unit_id)
    if unit is None or unit.institution_id != institution_id:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    if unit.kind == "root":
        raise HTTPException(status_code=409, detail={"error_code": "ROOT_NODE_IMMUTABLE"})
    children = (
        await session.execute(
            select(func.count()).select_from(ScopeNode).where(ScopeNode.parent_id == unit_id)
        )
    ).scalar_one()
    bindings = (
        await session.execute(
            select(func.count()).select_from(ScopeAssignment).where(
                ScopeAssignment.scope_node_id == unit_id
            )
        )
    ).scalar_one()
    if children or bindings:
        raise HTTPException(
            status_code=409,
            detail={
                "error_code": "SCOPE_NODE_NOT_EMPTY",
                "children": children,
                "bindings": bindings,
                "message": "Reassign or revoke child units and bindings before deleting this node.",
            },
        )
    await session.delete(unit)
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=institution_id, action="SCOPE_NODE_DELETED",
        detail={"scope_node_id": unit_id, "code": unit.code},
    )
    await session.commit()
    return {"scope_node_id": unit_id, "deleted": True}


@platform_level
async def revoke_org_assignment(
    session: Any, *, institution_id: str, assignment_id: str,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Revoke a scoped binding and invalidate every token minted before now.

    Guardrail: the last active root binding cannot be revoked — that would
    lock the institution out of its own control plane. Only an operator with
    another root binding may transfer root ownership first.
    """
    from app.models.org_structure import RoleBundle, ScopeAssignment, ScopeNode
    from app.models.user import User

    assignment = await session.get(ScopeAssignment, assignment_id)
    if assignment is None or assignment.institution_id != institution_id:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})

    unit = await session.get(ScopeNode, assignment.scope_node_id)
    bundle = await session.get(RoleBundle, assignment.bundle_id)
    if unit is not None and unit.kind == "root" and bundle is not None and bundle.code == "root_administrator":
        remaining = (
            await session.execute(
                select(func.count())
                .select_from(ScopeAssignment)
                .join(RoleBundle, RoleBundle.id == ScopeAssignment.bundle_id)
                .join(ScopeNode, ScopeNode.id == ScopeAssignment.scope_node_id)
                .where(
                    ScopeAssignment.institution_id == institution_id,
                    ScopeNode.kind == "root",
                    RoleBundle.code == "root_administrator",
                )
            )
        ).scalar_one()
        if remaining <= 1:
            raise HTTPException(
                status_code=409, detail={"error_code": "LAST_ROOT_ADMIN_LOCKOUT"}
            )

    user = await session.get(User, assignment.user_id)
    now = datetime.now(UTC)
    if user is not None:
        user.permission_revoked_at = now
        user.updated_at = now
    await session.delete(assignment)
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=institution_id, action="ORG_ASSIGNMENT_REVOKED",
        detail={
            "assignment_id": assignment_id,
            "user_id": assignment.user_id,
            "scope_node_id": assignment.scope_node_id,
            "bundle_id": assignment.bundle_id,
        },
    )
    await session.commit()
    return {"assignment_id": assignment_id, "revoked_at": now.isoformat()}


@platform_level
async def open_support(session: Any, *, institution_id: str, reason: str, actor_id: str, actor_email: str | None) -> dict[str, Any]:
    """Request a support session. It stays PENDING until the tenant approves it."""
    from app.models.support_session import PlatformSupportSession

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    now = datetime.now(UTC)
    row = PlatformSupportSession(
        id=f"sup_{uuid.uuid4().hex[:24]}",
        institution_id=institution_id,
        requested_by=actor_id,
        requested_by_email=actor_email,
        reason=reason,
        status="PENDING",
        scope={"diagnostics": ["entitlements", "features"]},
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email, institution_id=institution_id,
        action="SUPPORT_REQUESTED", detail={"reason": reason, "session_id": row.id},
    )
    await session.commit()
    return {
        "session_id": row.id, "institution_id": institution_id,
        "status": row.status, "expires_at": None, "read_only": True,
    }


async def list_tenant_sessions(session: Any, *, institution_id: str) -> list[dict[str, Any]]:
    """Institution Admin view of support requests for their own tenant only."""
    from app.models.support_session import PlatformSupportSession

    rows = (
        await session.execute(
            select(PlatformSupportSession)
            .where(PlatformSupportSession.institution_id == institution_id)
            .order_by(PlatformSupportSession.created_at.desc())
            .limit(50)
        )
    ).scalars().all()
    return [
        {
            "id": r.id, "status": r.status, "reason": r.reason,
            "requested_by": r.requested_by, "requested_by_email": r.requested_by_email,
            "expires_at": r.expires_at.isoformat() if r.expires_at else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


async def approve_support(
    session: Any, *, session_id: str, institution_id: str, approved_by: str, minutes: int = 30
) -> dict[str, Any]:
    """Institution Admin approves a request; access is time-boxed and metadata-only."""
    from app.models.support_session import PlatformSupportSession

    row = await session.get(PlatformSupportSession, session_id)
    if row is None or row.status != "PENDING":
        raise HTTPException(status_code=409, detail={"error_code": "SUPPORT_NOT_PENDING"})
    if str(row.institution_id) != str(institution_id):
        raise HTTPException(status_code=404, detail={"error_code": "SUPPORT_NOT_FOUND"})
    now = datetime.now(UTC)
    row.status = "ACTIVE"
    row.approved_by = approved_by
    row.expires_at = now + timedelta(minutes=max(1, min(minutes, 120)))
    row.updated_at = now
    await record_audit(
        session, actor_id=approved_by, actor_email=None, institution_id=row.institution_id,
        action="SUPPORT_APPROVED",
        detail={"session_id": row.id, "expires_at": row.expires_at.isoformat(), "approved_by": approved_by},
    )
    await session.commit()
    return {"session_id": row.id, "status": row.status, "expires_at": row.expires_at.isoformat()}


async def deny_support(
    session: Any, *, session_id: str, institution_id: str, approved_by: str, reason: str
) -> dict[str, Any]:
    from app.models.support_session import PlatformSupportSession

    row = await session.get(PlatformSupportSession, session_id)
    if row is None or row.status != "PENDING":
        raise HTTPException(status_code=409, detail={"error_code": "SUPPORT_NOT_PENDING"})
    if str(row.institution_id) != str(institution_id):
        raise HTTPException(status_code=404, detail={"error_code": "SUPPORT_NOT_FOUND"})
    row.status = "DENIED"
    row.approved_by = approved_by
    row.updated_at = datetime.now(UTC)
    await record_audit(
        session, actor_id=approved_by, actor_email=None, institution_id=row.institution_id,
        action="SUPPORT_DENIED", detail={"session_id": row.id, "reason": reason},
    )
    await session.commit()
    return {"session_id": row.id, "status": row.status}


@platform_level
async def close_support(
    session: Any, *, session_id: str, reason: str = "", actor_id: str, actor_email: str | None
) -> dict[str, Any]:
    """Close a support session, keeping its tenant on the ledger.

    The row carries the tenant, so the close event (and the exit gate that
    reads it) always names the same institution as the opening request.
    """
    from app.models.support_session import PlatformSupportSession

    row = await session.get(PlatformSupportSession, session_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"error_code": "SUPPORT_NOT_FOUND"})
    row.status = "CLOSED"
    row.closed_at = datetime.now(UTC)
    row.updated_at = row.closed_at
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email, institution_id=row.institution_id,
        action="SUPPORT_CLOSED", detail={"session_id": row.id, "reason": reason},
    )
    await session.commit()
    return {"session_id": session_id, "institution_id": row.institution_id, "closed": True}


@platform_level
async def list_sessions(session: Any, *, limit: int = 20) -> list[dict[str, Any]]:
    from app.models.support_session import PlatformSupportSession

    rows = (
        await session.execute(
            select(PlatformSupportSession)
            .order_by(PlatformSupportSession.created_at.desc())
            .limit(min(max(limit, 1), 100))
        )
    ).scalars().all()
    return [
        {
            "id": r.id, "institution_id": r.institution_id, "status": r.status,
            "reason": r.reason, "requested_by": r.requested_by,
            "approved_by": r.approved_by, "expires_at": r.expires_at.isoformat() if r.expires_at else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


@platform_level
async def support_diagnostics(session: Any, *, session_id: str, actor_id: str) -> dict[str, Any]:
    """Platform-owned diagnostic metadata — never tenant operational records."""
    from app.models.idcard_platform import IdcardInstitutionFeature
    from app.models.support_session import PlatformSupportSession

    row = await session.get(PlatformSupportSession, session_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"error_code": "SUPPORT_NOT_FOUND"})
    now = datetime.now(UTC)
    expires = row.expires_at
    if expires is not None and expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    if row.status != "ACTIVE" or expires is None or expires <= now:
        raise HTTPException(status_code=403, detail={"error_code": "SUPPORT_SESSION_INACTIVE"})
    inst = await session.get(Institution, row.institution_id)
    modules = (
        await session.execute(
            select(InstitutionModule.module_code, InstitutionModule.enabled)
            .where(InstitutionModule.institution_id == row.institution_id)
        )
    ).all()
    features = (
        await session.execute(
            select(IdcardInstitutionFeature.feature_code, IdcardInstitutionFeature.enabled)
            .where(IdcardInstitutionFeature.institution_id == row.institution_id)
        )
    ).all()
    return {
        "session_id": row.id,
        "institution": {
            "id": inst.id if inst else row.institution_id,
            "name": inst.name if inst else row.institution_id,
            "status": inst.status if inst else "unknown",
        },
        "entitlements": [{"module": code, "enabled": bool(enabled)} for code, enabled in modules],
        "features": [{"code": code, "enabled": bool(enabled)} for code, enabled in features],
        "scope": row.scope,
        "expires_at": expires.isoformat() if expires else None,
        "contains_tenant_records": False,
    }


def list_templates() -> dict[str, Any]:
    return {name: {persona: sorted(caps) for persona, caps in personas.items()} for name, personas in TEMPLATES.items()}


@platform_level
async def list_plans(session: Any) -> list[dict[str, Any]]:
    """Editable plan catalog: modules, quotas and feature flags per plan."""
    from app.core.tenancy.plan_catalog import all_effective_plans

    plans = await all_effective_plans(session)
    for plan in plans:
        plan["shipping"] = sorted(
            m for m in plan["modules"]
            if m in CATALOG and CATALOG[Module(m)].status is ModuleStatus.SHIPPING
        )
    return plans


@platform_level
async def save_plan(
    session: Any, *, code: str, name: str, description: str | None,
    modules: list[str], quotas: dict[str, Any], feature_flags: dict[str, bool],
    is_active: bool, actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Operator edits one plan definition. Effective immediately, no migration."""
    import json
    import uuid

    from app.core.tenancy.entitlements import parse_module
    from app.core.tenancy.plan_catalog import DEFAULT_FEATURE_FLAGS
    from app.models.plan_definition import PlanDefinition

    try:
        Plan(code)
    except ValueError:
        raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_PLAN"})
    try:
        module_codes = [parse_module(m).value for m in modules]
    except Exception as exc:
        raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_MODULE", "message": str(exc)})

    row = await session.get(PlanDefinition, code)
    now = datetime.now(UTC)
    if row is None:
        row = PlanDefinition(code=code, name=name, updated_by=actor_id, updated_at=now)
        session.add(row)
    row.name = name
    row.description = description
    row.modules_json = json.dumps(sorted(set(module_codes)))
    row.quotas_json = json.dumps(quotas)
    row.feature_flags_json = json.dumps({**DEFAULT_FEATURE_FLAGS, **feature_flags})
    row.is_active = is_active
    row.updated_by = actor_id
    row.updated_at = now
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=None, action="PLAN_DEFINITION_SAVED",
        detail={
            "code": code, "modules": sorted(set(module_codes)),
            "quotas": quotas, "feature_flags": row.feature_flags_json,
        },
    )
    await session.commit()
    return {
        "code": code, "name": name, "modules": sorted(set(module_codes)),
        "quotas": quotas, "feature_flags": json.loads(row.feature_flags_json),
        "is_active": is_active,
    }


@platform_level
async def subscription(session: Any, *, institution_id: str) -> dict[str, Any]:
    """One tenant's commercial state: plan code + effective module set."""
    rows = (
        await session.execute(
            select(InstitutionModule.module_code, InstitutionModule.enabled, InstitutionModule.expires_at, InstitutionModule.plan_code)
            .where(InstitutionModule.institution_id == institution_id)
        )
    ).all()
    plan_code = next((r[3] for r in rows if r[3]), None)
    modules = effective_modules([(r[0], bool(r[1]), r[2]) for r in rows], now=datetime.now(UTC))
    return {
        "institution_id": institution_id,
        "plan_code": plan_code,
        "modules": [
            {
                "code": m.value,
                "name": m.value.replace("_", " ").title(),
                "label": CATALOG[m].summary,
                "status": CATALOG[m].status.value,
                "requires": sorted(r.value for r in CATALOG[m].requires),
                "enabled": m in modules,
            }
            for m in sorted(
                (k for k in CATALOG if CATALOG[k].status is ModuleStatus.SHIPPING),
                key=lambda x: x.value,
            )
        ],
        "reserved": [
            m.value for m in CATALOG if CATALOG[m].status is ModuleStatus.RESERVED
        ],
    }


@platform_level
async def list_domains(session: Any, *, institution_id: str) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(InstitutionDomain).where(InstitutionDomain.institution_id == institution_id).order_by(InstitutionDomain.domain)
        )
    ).scalars().all()
    return [
        {
            "id": r.id,
            "domain": r.domain,
            "is_primary": bool(r.is_primary),
            "tls_status": r.tls_status,
            "verified_at": r.verified_at.isoformat() if r.verified_at else None,
        }
        for r in rows
    ]


@platform_level
async def set_domain(
    session: Any,
    *,
    institution_id: str,
    domain: str,
    is_primary: bool,
    actor_id: str,
    actor_email: str | None,
) -> dict[str, Any]:
    import re

    # Validate label-by-label: a single regex with nested quantifiers over a
    # user-supplied domain backtracks quadratically (CodeQL ReDoS alert).
    labels = domain.lower().split(".")
    if len(labels) < 2 or not all(
        re.fullmatch(r"[a-z0-9-]+", label) for label in labels
    ):
        raise HTTPException(status_code=400, detail="INVALID_DOMAIN")
    existing = (
        await session.execute(select(InstitutionDomain).where(InstitutionDomain.domain == domain.lower()))
    ).scalar_one_or_none()
    if existing is not None and existing.institution_id != institution_id:
        raise HTTPException(status_code=409, detail="DOMAIN_IN_USE")
    if is_primary:
        for row in (
            await session.execute(
                select(InstitutionDomain).where(
                    InstitutionDomain.institution_id == institution_id,
                    InstitutionDomain.is_primary.is_(True),
                )
            )
        ).scalars().all():
            row.is_primary = False
    row = existing or InstitutionDomain(
        id=f"dom_{uuid.uuid4().hex[:16]}", institution_id=institution_id, domain=domain.lower()
    )
    row.is_primary = is_primary
    if existing is None:
        session.add(row)
    await record_audit(
        session,
        actor_id=actor_id,
        actor_email=actor_email,
        institution_id=institution_id,
        action="DOMAIN_SET",
        detail={"domain": row.domain, "is_primary": is_primary},
    )
    await session.commit()
    return {"domain": row.domain, "is_primary": row.is_primary, "tls_status": row.tls_status}


@platform_level
async def fleet(session: Any) -> list[dict[str, Any]]:
    """Board fleet with last heartbeat and an explicit online calculation."""
    from app.models.department import Room

    boards = (await session.execute(select(BoardProfile).order_by(BoardProfile.device_name))).scalars().all()
    latest: dict[str, datetime] = {}
    for board_id, seen in (
        await session.execute(
            select(BoardHeartbeat.board_id, func.max(BoardHeartbeat.last_heartbeat_at)).group_by(BoardHeartbeat.board_id)
        )
    ).all():
        latest[board_id] = seen
    room_ids = {b.room_id for b in boards if b.room_id}
    rooms_by_id: dict[str, Room] = {}
    if room_ids:
        rooms_by_id = {
            r.id: r
            for r in (await session.execute(
                select(Room).where(Room.id.in_(room_ids))
            )).scalars().all()
        }
    now = datetime.now(UTC)
    out = []
    for b in boards:
        room = rooms_by_id.get(b.room_id) if b.room_id else None
        out.append({
            "id": b.id,
            "board_id": b.user_id,
            "name": b.device_name or b.user_id,
            "device_name": b.device_name,
            "serial": b.motherboard_serial or b.hardware_fingerprint or b.user_id,
            "institution_id": b.institution_id,
            "room_id": b.room_id,
            "room_label": (
                f"{room.building} · Room {room.room_number}" if room
                else ("Unassigned" if not b.room_id else "Unknown room")
            ),
            "status": b.status,
            "app_version": b.app_version,
            "last_heartbeat_at": latest.get(b.user_id).isoformat() if latest.get(b.user_id) else None,
            "online": bool(latest.get(b.user_id) and (now - latest[b.user_id]) < timedelta(minutes=5)),
        })
    return out


@platform_level
async def list_tenant_rooms(session: Any, *, institution_id: str) -> list[dict[str, Any]]:
    """Active rooms of one tenant, for the fleet assign-room picker."""
    from app.models.department import Room

    rows = (await session.execute(
        select(Room)
        .where(Room.institution_id == institution_id, Room.status == "active")
        .order_by(Room.building, Room.room_number)
    )).scalars().all()
    return [
        {
            "id": r.id,
            "building": r.building,
            "room_number": r.room_number,
            "floor": r.floor,
            "label": f"{r.building} · Room {r.room_number}" if r.building else f"Room {r.room_number}",
        }
        for r in rows
    ]


@platform_level
async def assign_board_room(
    session: Any, *, profile_id: int, room_id: str | None,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Assign (or unassign with null) a board to a room in its own tenant."""
    from app.models.department import Room

    board = await session.get(BoardProfile, profile_id)
    if board is None:
        raise HTTPException(status_code=404, detail={"error_code": "BOARD_NOT_FOUND"})
    if room_id is not None:
        room = await session.get(Room, room_id)
        if room is None:
            raise HTTPException(status_code=404, detail={"error_code": "ROOM_NOT_FOUND"})
        if room.institution_id != board.institution_id:
            raise HTTPException(status_code=400, detail={"error_code": "ROOM_TENANT_MISMATCH"})
        if room.status != "active":
            raise HTTPException(status_code=400, detail={"error_code": "ROOM_NOT_ACTIVE"})
    board.room_id = room_id
    board.updated_at = datetime.now(UTC)
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=board.institution_id, action="BOARD_ROOM_ASSIGNED",
        detail={"board_profile_id": profile_id, "board_id": board.user_id, "room_id": room_id},
    )
    return {"id": board.id, "board_id": board.user_id, "room_id": board.room_id}


@platform_level
async def set_board_status(
    session: Any, *, profile_id: int, status: str,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Activate/deactivate a board (soft state; profile rows are kept)."""
    if status not in ("active", "deactivated"):
        raise HTTPException(status_code=400, detail={"error_code": "BOARD_STATUS_INVALID"})
    board = await session.get(BoardProfile, profile_id)
    if board is None:
        raise HTTPException(status_code=404, detail={"error_code": "BOARD_NOT_FOUND"})
    board.status = status
    board.updated_at = datetime.now(UTC)
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=board.institution_id, action="BOARD_STATUS_CHANGED",
        detail={"board_profile_id": profile_id, "board_id": board.user_id, "status": status},
    )
    return {"id": board.id, "board_id": board.user_id, "status": board.status}


BOARD_COMMANDS = ("restart", "shutdown", "cancel_shutdown")


def _command_dict(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "board_profile_id": row.board_profile_id,
        "board_id": row.board_id,
        "institution_id": row.institution_id,
        "command": row.command,
        "delay_seconds": row.delay_seconds,
        "reason": row.reason,
        "status": row.status,
        "issued_by": row.issued_by,
        "delivered_at": row.delivered_at.isoformat() if row.delivered_at else None,
        "ack_at": row.ack_at.isoformat() if row.ack_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


async def _board_reachable(board_id: str) -> bool:
    """Local WS subscribers, or a Redis presence key from another instance."""
    try:
        from app.services.system.websocket_manager import manager

        if manager.get_board_subscriber_count(board_id) > 0:
            return True
    except Exception:
        pass
    try:
        from app.core.redis import redis_client

        if redis_client:
            return await redis_client.get(f"presence:board:{board_id}") is not None
    except Exception:
        pass
    return False


@platform_level
async def issue_board_command(
    session: Any, *, profile_id: int, command: str, delay_seconds: int = 60,
    reason: str = "", actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Persist a device command and attempt immediate WS delivery.

    The command row is the record of truth: `pending` until the board is
    reachable (now, or when it next fetches pending commands on reconnect),
    then `delivered`, then `acknowledged`/`failed` from the device.
    """
    from app.models.board_command import BoardCommand
    from app.services.system.broadcast_helper import build_system_command_payload

    if command not in BOARD_COMMANDS:
        raise HTTPException(
            status_code=400,
            detail={"error_code": "BOARD_COMMAND_INVALID", "message": f"Unsupported command {command!r}"},
        )
    board = await session.get(BoardProfile, profile_id)
    if board is None:
        raise HTTPException(status_code=404, detail={"error_code": "BOARD_NOT_FOUND"})
    if board.status != "active":
        raise HTTPException(status_code=409, detail={"error_code": "BOARD_DEACTIVATED"})

    delay = max(5, min(600, int(delay_seconds or 60)))
    now = datetime.now(UTC)
    row = BoardCommand(
        id=str(uuid.uuid4()),
        institution_id=board.institution_id,
        board_profile_id=board.id,
        board_id=board.user_id,
        command=command,
        delay_seconds=delay,
        reason=reason or "",
        status="pending",
        issued_by=actor_email or actor_id,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    await session.flush()

    ws_delivered = False
    try:
        from app.services.system.websocket_manager import manager

        payload = build_system_command_payload(
            command_id=row.id, command=command, delay_seconds=delay, reason=row.reason,
        )
        result = await manager.broadcast_to_board(board.user_id, payload)
        ws_delivered = bool(result.get("subscriber_count", 0) > 0) or await _board_reachable(board.user_id)
    except Exception:
        ws_delivered = False
    if ws_delivered:
        row.status = "delivered"
        row.delivered_at = now
        row.updated_at = now

    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=board.institution_id, action="BOARD_COMMAND_ISSUED",
        detail={
            "command_id": row.id, "board_profile_id": board.id,
            "board_id": board.user_id, "command": command,
            "delay_seconds": delay, "ws_delivered": ws_delivered,
        },
    )
    await session.flush()
    return {**_command_dict(row), "ws_delivered": ws_delivered}


@platform_level
async def list_board_commands(session: Any, *, profile_id: int, limit: int = 20) -> list[dict[str, Any]]:
    from app.models.board_command import BoardCommand

    rows = (await session.execute(
        select(BoardCommand)
        .where(BoardCommand.board_profile_id == profile_id)
        .order_by(BoardCommand.created_at.desc())
        .limit(max(1, min(int(limit or 20), 100)))
    )).scalars().all()
    return [_command_dict(r) for r in rows]


async def fetch_pending_board_commands(
    session: Any, *, board_id: str, institution_id: str,
) -> list[dict[str, Any]]:
    """Board-side: pending commands for this board; fetching marks delivery."""
    from app.models.board_command import BoardCommand
    from app.services.system.broadcast_helper import build_system_command_payload

    rows = (await session.execute(
        select(BoardCommand).where(
            BoardCommand.board_id == board_id,
            BoardCommand.institution_id == institution_id,
            BoardCommand.status == "pending",
        ).order_by(BoardCommand.created_at)
    )).scalars().all()
    now = datetime.now(UTC)
    payloads: list[dict[str, Any]] = []
    for row in rows:
        row.status = "delivered"
        row.delivered_at = now
        row.updated_at = now
        payloads.append(build_system_command_payload(
            command_id=row.id, command=row.command,
            delay_seconds=row.delay_seconds, reason=row.reason,
        ))
    if rows:
        await session.flush()
    return payloads


async def ack_board_command(
    session: Any, *, board_id: str, institution_id: str,
    command_id: str, status: str,
) -> dict[str, Any]:
    from app.models.board_command import BoardCommand

    if status not in ("acknowledged", "failed"):
        raise HTTPException(status_code=400, detail={"error_code": "BOARD_COMMAND_ACK_INVALID"})
    row = await session.get(BoardCommand, command_id)
    if row is None or row.board_id != board_id or row.institution_id != institution_id:
        raise HTTPException(status_code=404, detail={"error_code": "BOARD_COMMAND_NOT_FOUND"})
    row.status = status
    row.ack_at = datetime.now(UTC)
    row.updated_at = row.ack_at
    await session.flush()
    return _command_dict(row)


# ── Firmware rollout control ─────────────────────────────────────────────


def _release_dict(row: Any) -> dict[str, Any]:
    return {
        "id": row.id,
        "version": row.version,
        "flutter_version": row.flutter_version,
        "filename": row.filename,
        "sha256": row.sha256,
        "release_notes": row.release_notes,
        "force": row.force,
        "rollout_percentage": row.rollout_percentage,
        "status": row.status,
        "created_by": row.created_by,
        "activated_at": row.activated_at.isoformat() if row.activated_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _manifest_for(row: Any, rollout_percentage: int) -> dict[str, Any]:
    import os as _os

    from app.services.board.board_update_service import BoardUpdateService

    base_url = _os.environ.get("SERVER_PUBLIC_URL", "http://localhost:8000")
    return {
        "minimum_version": BoardUpdateService._to_flutter_version(row.version, row.flutter_version),
        "download_url": f"{base_url}/api/v1/board/download/latest",
        "sha256": row.sha256,
        "commit_hash": "",
        "force": row.force,
        "rollout_percentage": rollout_percentage,
        "release_notes": row.release_notes,
        "published_at": (row.activated_at or row.created_at).isoformat(),
    }


@platform_level
async def list_firmware_releases(session: Any) -> list[dict[str, Any]]:
    from app.models.firmware_release import FirmwareRelease

    rows = (await session.execute(
        select(FirmwareRelease).order_by(FirmwareRelease.created_at.desc()).limit(50)
    )).scalars().all()
    return [_release_dict(r) for r in rows]


@platform_level
async def create_firmware_release(
    session: Any, *, version: str, flutter_version: str = "", release_notes: str = "",
    force: bool = True, rollout_percentage: int = 0, content: bytes,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Stage a release: store the installer, record it, apply nothing."""
    import hashlib

    from app.models.firmware_release import FirmwareRelease
    from app.services.board.board_update_service import BoardUpdateService

    if not (0 <= int(rollout_percentage) <= 100):
        raise HTTPException(status_code=400, detail={"error_code": "ROLLOUT_INVALID"})
    existing = (await session.execute(
        select(FirmwareRelease).where(FirmwareRelease.version == version)
    )).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(status_code=409, detail={"error_code": "FIRMWARE_VERSION_EXISTS"})

    filename = BoardUpdateService.store_installer(version, content)
    now = datetime.now(UTC)
    row = FirmwareRelease(
        id=str(uuid.uuid4()),
        version=version,
        flutter_version=flutter_version or "",
        filename=filename,
        sha256=hashlib.sha256(content).hexdigest(),
        release_notes=release_notes or "",
        force=bool(force),
        rollout_percentage=int(rollout_percentage),
        status="staged",
        created_by=actor_email or actor_id,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    await session.flush()
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=None, action="FIRMWARE_RELEASE_STAGED",
        detail={"release_id": row.id, "version": version, "rollout_percentage": row.rollout_percentage},
    )
    return _release_dict(row)


@platform_level
async def _apply_release(session: Any, row: Any, rollout_percentage: int) -> None:
    from app.services.board.board_update_service import BoardUpdateService

    now = datetime.now(UTC)
    row.activated_at = row.activated_at or now
    row.updated_at = now
    row.rollout_percentage = rollout_percentage
    # apply_manifest commits through its own session; propagate this
    # transaction's audit marker so the platform-audit guard accepts it.
    # Callers must record_audit BEFORE applying for the marker to exist.
    markers = list(session.info.get("platform_audit_event_ids", []))
    await BoardUpdateService.apply_manifest(
        _manifest_for(row, rollout_percentage),
        audit_event_ids=markers or None,
    )


@platform_level
async def activate_firmware_release(
    session: Any, *, release_id: str, rollout_percentage: int | None = None,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    from app.models.firmware_release import FirmwareRelease

    row = await session.get(FirmwareRelease, release_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"error_code": "FIRMWARE_RELEASE_NOT_FOUND"})
    if row.status == "active":
        raise HTTPException(status_code=409, detail={"error_code": "FIRMWARE_ALREADY_ACTIVE"})
    target = row.rollout_percentage if rollout_percentage is None else int(rollout_percentage)
    if not (0 <= target <= 100):
        raise HTTPException(status_code=400, detail={"error_code": "ROLLOUT_INVALID"})

    previous = (await session.execute(
        select(FirmwareRelease).where(FirmwareRelease.status == "active")
    )).scalars().all()
    for old in previous:
        old.status = "superseded"
        old.updated_at = datetime.now(UTC)

    row.status = "active"
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=None, action="FIRMWARE_RELEASE_ACTIVATED",
        detail={"release_id": row.id, "version": row.version, "rollout_percentage": target},
    )
    await _apply_release(session, row, target)
    await session.flush()
    return _release_dict(row)


@platform_level
async def set_firmware_rollout(
    session: Any, *, release_id: str, rollout_percentage: int,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    from app.models.firmware_release import FirmwareRelease

    if not (0 <= int(rollout_percentage) <= 100):
        raise HTTPException(status_code=400, detail={"error_code": "ROLLOUT_INVALID"})
    row = await session.get(FirmwareRelease, release_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"error_code": "FIRMWARE_RELEASE_NOT_FOUND"})
    if row.status != "active":
        raise HTTPException(status_code=409, detail={"error_code": "FIRMWARE_NOT_ACTIVE"})
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=None, action="FIRMWARE_ROLLOUT_CHANGED",
        detail={"release_id": row.id, "version": row.version, "rollout_percentage": int(rollout_percentage)},
    )
    await _apply_release(session, row, int(rollout_percentage))
    await session.flush()
    return _release_dict(row)


@platform_level
async def rollback_firmware(
    session: Any, *, release_id: str,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Roll the active release back to the previous superseded one (or halt)."""
    from app.models.firmware_release import FirmwareRelease
    from app.services.board.board_update_service import BoardUpdateService

    row = await session.get(FirmwareRelease, release_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"error_code": "FIRMWARE_RELEASE_NOT_FOUND"})
    if row.status != "active":
        raise HTTPException(status_code=409, detail={"error_code": "FIRMWARE_NOT_ACTIVE"})

    previous = (await session.execute(
        select(FirmwareRelease).where(FirmwareRelease.status == "superseded")
        .order_by(FirmwareRelease.activated_at.desc()).limit(1)
    )).scalar_one_or_none()

    row.status = "rolled_back"
    row.updated_at = datetime.now(UTC)
    restored = previous.version if previous is not None else None
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=None, action="FIRMWARE_ROLLED_BACK",
        detail={"release_id": row.id, "version": row.version, "restored_version": restored},
    )
    if previous is not None:
        previous.status = "active"
        await _apply_release(session, previous, previous.rollout_percentage or 100)
    else:
        # Nothing to roll back to: halt the rollout at 0% on this release.
        row.rollout_percentage = 0
        markers = list(session.info.get("platform_audit_event_ids", []))
        await BoardUpdateService.apply_manifest(
            _manifest_for(row, 0), audit_event_ids=markers or None,
        )
    await session.flush()
    return {**_release_dict(row), "restored_version": restored}


# ── Automations hub (per-tenant rule visibility + control) ───────────────


def _calendar_when(row: Any) -> str:
    if row.trigger_type == "time":
        return f"Once on {row.trigger_date} at {row.trigger_time}"
    if row.trigger_type == "calendar_event":
        return f"When calendar event '{row.source_code}' occurs"
    return f"Threshold evaluated by {row.module_code}"


def _calendar_next_run(row: Any, now: datetime) -> datetime | None:
    if not row.enabled or row.status != "published" or row.trigger_type != "time":
        return None
    if row.trigger_date is None or row.trigger_time is None:
        return None
    when = datetime.combine(row.trigger_date, row.trigger_time, tzinfo=UTC)
    if row.last_dispatched_on == row.trigger_date:
        return None
    return when


@platform_level
async def tenant_automations(session: Any, *, institution_id: str) -> list[dict[str, Any]]:
    """Unified rule cards for one tenant: calendar actions + media pushes."""
    from app.models.calendar_action import CalendarAction
    from app.models.media_push import MediaPushSession

    now = datetime.now(UTC)
    items: list[dict[str, Any]] = []

    cal_rows = (await session.execute(
        select(CalendarAction)
        .where(CalendarAction.institution_id == institution_id)
        .order_by(CalendarAction.trigger_date, CalendarAction.id)
    )).scalars().all()
    for row in cal_rows:
        nxt = _calendar_next_run(row, now)
        items.append({
            "kind": "calendar_action",
            "id": str(row.id),
            "name": row.name,
            "when_text": _calendar_when(row),
            "do_text": row.action_type.replace("_", " ").replace(".", " · "),
            "audience_text": (
                f"{row.scope_type}" + (f" {row.scope_id}" if row.scope_id else "")
            ),
            "enabled": bool(row.enabled),
            "status": row.status,
            "next_run_at": nxt.isoformat() if nxt else None,
            "last_run_at": (
                f"{row.last_dispatched_on} (×{row.dispatch_count})" if row.last_dispatched_on else None
            ),
            "meta": {
                "module_code": row.module_code,
                "trigger_type": row.trigger_type,
                "dispatch_count": row.dispatch_count,
            },
        })

    media_rows = (await session.execute(
        select(MediaPushSession)
        .where(
            MediaPushSession.institution_id == institution_id,
            MediaPushSession.status.in_(["scheduled", "active"]),
        )
        .order_by(MediaPushSession.next_fire_at)
    )).scalars().all()
    for row in media_rows:
        cfg = row.schedule_config or {}
        recurrence = cfg.get("recurrence") or "once"
        window = (
            f"{cfg.get('start_time', '')}-{cfg.get('end_time', '')}".strip("-")
        )
        when_text = (
            f"{recurrence} {window}".strip() if cfg else "Immediate / manual"
        )
        target = row.target_config or {}
        if target.get("board_ids"):
            audience = f"{len(target['board_ids'])} board(s)"
        elif target.get("building"):
            audience = f"Building {target['building']}"
        elif target.get("department"):
            audience = f"Department {target['department']}"
        else:
            audience = "All boards"
        items.append({
            "kind": "media_push",
            "id": row.id,
            "name": row.title,
            "when_text": when_text,
            "do_text": f"Push {row.media_type} to boards",
            "audience_text": audience,
            "enabled": row.status == "active",
            "status": row.status,
            "next_run_at": row.next_fire_at.isoformat() if row.next_fire_at else None,
            "last_run_at": row.last_fired_at.isoformat() if row.last_fired_at else None,
            "meta": {"media_type": row.media_type, "recurrence": recurrence},
        })

    items.sort(key=lambda i: (i["next_run_at"] is None, i["next_run_at"] or ""))
    return items


@platform_level
async def set_calendar_action_enabled(
    session: Any, *, institution_id: str, action_id: int, enabled: bool,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    from app.models.calendar_action import CalendarAction

    row = await session.get(CalendarAction, action_id)
    if row is None or row.institution_id != institution_id:
        raise HTTPException(status_code=404, detail={"error_code": "AUTOMATION_NOT_FOUND"})
    row.enabled = bool(enabled)
    row.updated_at = datetime.now(UTC)
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=institution_id,
        action="AUTOMATION_RESUMED" if enabled else "AUTOMATION_PAUSED",
        detail={"kind": "calendar_action", "automation_id": row.id, "name": row.name},
    )
    await session.flush()
    return {"id": str(row.id), "enabled": row.enabled}


@platform_level
async def cancel_media_push(
    session: Any, *, institution_id: str, session_id: str,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    from app.models.media_push import MediaPushSession

    row = await session.get(MediaPushSession, session_id)
    if row is None or row.institution_id != institution_id:
        raise HTTPException(status_code=404, detail={"error_code": "AUTOMATION_NOT_FOUND"})
    if row.status not in ("scheduled", "active"):
        raise HTTPException(status_code=409, detail={"error_code": "AUTOMATION_NOT_CANCELLABLE"})
    row.status = "cancelled"
    row.updated_at = datetime.now(UTC)
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=institution_id, action="AUTOMATION_CANCELLED",
        detail={"kind": "media_push", "automation_id": row.id, "name": row.title},
    )
    await session.flush()
    return {"id": row.id, "status": row.status}


@platform_level
async def test_automation(
    session: Any, *, institution_id: str, kind: str, item_id: str,
) -> dict[str, Any]:
    """Dry-run: would this rule fire if evaluated right now? (No side effects.)"""
    now = datetime.now(UTC)
    if kind == "calendar_action":
        from app.models.calendar_action import CalendarAction

        row = await session.get(CalendarAction, int(item_id))
        if row is None or row.institution_id != institution_id:
            raise HTTPException(status_code=404, detail={"error_code": "AUTOMATION_NOT_FOUND"})
        if not row.enabled or row.status != "published":
            reason = "Rule is disabled (paused)." if not row.enabled else f"Rule status is '{row.status}', not published."
            return {"would_fire": False, "reason": reason}
        if row.trigger_type == "time":
            when = _calendar_next_run(row, now)
            if when is not None and when <= now:
                return {"would_fire": True, "reason": f"Due since {when.isoformat()} and not yet dispatched for {row.trigger_date}."}
            return {"would_fire": False, "reason": f"Scheduled for {row.trigger_date} at {row.trigger_time}."}
        if row.trigger_type == "calendar_event":
            return {
                "would_fire": False,
                "reason": f"Needs calendar event '{row.source_code}' today — evaluate from the tenant Calendar day view.",
            }
        return {
            "would_fire": False,
            "reason": f"Threshold rules are evaluated continuously by {row.module_code}, not on a schedule.",
        }

    if kind == "media_push":
        from app.models.media_push import MediaPushSession

        row = await session.get(MediaPushSession, item_id)
        if row is None or row.institution_id != institution_id:
            raise HTTPException(status_code=404, detail={"error_code": "AUTOMATION_NOT_FOUND"})
        if row.status == "scheduled" and row.next_fire_at and row.next_fire_at <= now:
            return {"would_fire": True, "reason": "Next fire time reached — the scheduler will push it within a minute."}
        if row.status == "active":
            return {"would_fire": True, "reason": "Push is live on its targeted boards."}
        return {
            "would_fire": False,
            "reason": f"Next fire at {row.next_fire_at.isoformat() if row.next_fire_at else '—'} (status {row.status}).",
        }

    raise HTTPException(status_code=400, detail={"error_code": "AUTOMATION_KIND_INVALID"})


@platform_level
async def seed_starter_kit(
    session: Any, *, institution_id: str,
    actor_id: str, actor_email: str | None,
) -> dict[str, Any]:
    """Seed the minimal academic skeleton a new tenant needs to go live.

    Idempotent: creates only what is missing — one starter Department,
    Program, Section, AcademicTerm (draft, clearly labelled for review), a
    starter Course and one template TimetableSlot (only when a staff user
    exists to hold it). People are never fabricated: the readiness smoke
    step (real faculty + student profiles) stays the school's own task.
    Everything seeded is editable/deletable by the tenant afterwards.
    """
    from app.core.time import utc_now
    from app.models.academic_term import AcademicTerm
    from app.models.department import Course, Department, Program, Section
    from app.models.enrollment import TimetableSlot
    from app.models.institution_setting import InstitutionSetting
    from app.models.user import User

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})

    today = utc_now().date()
    year_start = today.year if today.month >= 4 else today.year - 1
    academic_year = f"{year_start}-{(year_start + 1) % 100:02d}"
    semester = "Semester 1"
    created: dict[str, Any] = {}

    # Department (first existing wins; starter kit only fills gaps).
    dept = (await session.execute(
        select(Department).where(Department.institution_id == institution_id)
        .order_by(Department.created_at).limit(1)
    )).scalar_one_or_none()
    if dept is None:
        dept = Department(
            id=f"dept_{uuid.uuid4().hex[:12]}",
            institution_id=institution_id, name="General Department", code="GEN",
        )
        session.add(dept)
        await session.flush()
        created["department_id"] = dept.id

    # Program under that department.
    program = (await session.execute(
        select(Program).where(Program.institution_id == institution_id)
        .order_by(Program.created_at).limit(1)
    )).scalar_one_or_none()
    if program is None:
        archetype = (await session.execute(
            select(InstitutionSetting.value).where(
                InstitutionSetting.institution_id == institution_id,
                InstitutionSetting.key == "tenant_archetype",
                InstitutionSetting.scope_type == "institution",
            )
        )).scalar_one_or_none()
        duration = 1 if str(archetype or "") in ("k12_school", "coaching_center") else 4
        program = Program(
            id=f"prog_{uuid.uuid4().hex[:12]}",
            institution_id=institution_id, department_id=dept.id,
            name="General Program", code="GEN1", duration_years=duration,
        )
        session.add(program)
        await session.flush()
        created["program_id"] = program.id

    # Academic term for this year/semester.
    term = (await session.execute(
        select(AcademicTerm).where(
            AcademicTerm.institution_id == institution_id,
            AcademicTerm.academic_year == academic_year,
            AcademicTerm.semester == semester,
        )
    )).scalar_one_or_none()
    if term is None:
        term = AcademicTerm(
            id=f"term_{uuid.uuid4().hex[:20]}",
            institution_id=institution_id,
            code=f"starter-{year_start}",
            name=f"Starter Term {academic_year} — review before use",
            academic_year=academic_year, semester=semester,
            term_scheme="semester", status="draft", source="convention",
        )
        session.add(term)
        await session.flush()
        created["term_id"] = term.id

    # Section under the program for this term.
    section = (await session.execute(
        select(Section).where(
            Section.institution_id == institution_id,
            Section.deleted_at.is_(None),
        ).order_by(Section.created_at).limit(1)
    )).scalar_one_or_none()
    if section is None:
        section = Section(
            id=f"sec_{uuid.uuid4().hex[:16]}",
            institution_id=institution_id, program_id=program.id,
            name="Section A — starter (rename for your intake)",
            academic_year=academic_year, semester=semester, term_id=term.id,
        )
        session.add(section)
        await session.flush()
        created["section_id"] = section.id

    # Starter course (codes.code is a global PK; prefix with the tenant slug).
    base_code = f"{institution_id.upper()[:12]}-STRT"[:20]
    course = await session.get(Course, base_code)
    if course is not None and course.institution_id != institution_id:
        suffix = 2
        while course is not None and course.institution_id != institution_id:
            candidate = f"{base_code[:17]}-{suffix}"[:20]
            course = await session.get(Course, candidate)
            suffix += 1
        base_code = candidate
    if course is None:
        course = Course(
            code=base_code, institution_id=institution_id,
            name="Starter Course — replace with your first course",
            department_id=dept.id,
        )
        session.add(course)
        await session.flush()
        created["course_code"] = course.code

    # One template slot, held by the earliest active staff account. Skipped
    # (reported, not faked) when the tenant has no staff user yet.
    slot = (await session.execute(
        select(TimetableSlot).where(TimetableSlot.institution_id == institution_id).limit(1)
    )).scalar_one_or_none()
    if slot is None:
        holder = (await session.execute(
            select(User).where(
                User.institution_id == institution_id,
                User.is_active.is_(True),
                User.role != "student",
            ).order_by(User.created_at).limit(1)
        )).scalar_one_or_none()
        if holder is None:
            created["slot_skipped"] = "no_staff_user"
        else:
            from datetime import time as _time

            slot = TimetableSlot(
                institution_id=institution_id, course_code=course.code,
                faculty_id=holder.id, section_id=section.id,
                slot_type="regular", day_of_week=1,
                start_time=_time(9, 0), end_time=_time(10, 0),
            )
            session.add(slot)
            await session.flush()
            created["slot_id"] = slot.id

    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email,
        institution_id=institution_id, action="STARTER_KIT_SEEDED",
        detail={"created": created},
    )
    return {"institution_id": institution_id, "created": created}


@platform_level
async def audit_rows(session: Any, *, institution_id: str = "", limit: int = 100) -> list[dict[str, Any]]:
    stmt = select(PlatformAuditEvent).order_by(PlatformAuditEvent.created_at.desc()).limit(min(limit, 500))
    if institution_id:
        stmt = stmt.where(PlatformAuditEvent.institution_id == institution_id)
    rows = (await session.execute(stmt)).scalars().all()
    return [
        {
            "id": r.id,
            "action": r.action,
            "institution_id": r.institution_id,
            "actor": r.actor_email or r.actor_id,
            "detail": r.detail,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


@platform_level
async def export_audit_csv(session: Any, *, institution_id: str = "") -> str:
    """Full audit export as CSV text (no 500-row UI cap).

    The rows endpoint stays capped for screen rendering; exports must carry
    the complete trail or they silently drop evidence.
    """
    stmt = (
        select(PlatformAuditEvent)
        .order_by(PlatformAuditEvent.created_at.desc())
        .limit(100_000)
    )
    if institution_id:
        stmt = stmt.where(PlatformAuditEvent.institution_id == institution_id)
    rows = (await session.execute(stmt)).scalars().all()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["id", "created_at", "action", "actor", "institution_id", "detail"])
    for r in rows:
        writer.writerow([
            r.id,
            r.created_at.isoformat() if r.created_at else "",
            r.action,
            r.actor_email or r.actor_id,
            r.institution_id or "",
            json.dumps(r.detail or {}, default=str),
        ])
    return buf.getvalue()


@platform_level
async def usage(session: Any, *, institution_id: str) -> dict[str, Any]:
    async def count(model, extra=None):
        stmt = select(func.count()).select_from(model)
        if hasattr(model, "institution_id"):
            stmt = stmt.where(model.institution_id == institution_id)
        if extra is not None:
            stmt = stmt.where(extra)
        return (await session.execute(stmt)).scalar_one()

    from app.models.attendance_session import AttendanceSession
    from app.models.user import User

    return {
        "institution_id": institution_id,
        "users": await count(User),
        "students": await count(User, User.role == "student"),
        "faculty": await count(User, User.role == "faculty"),
        "boards": await count(BoardProfile),
        "sessions": await count(AttendanceSession),
    }


__all__ = [
    "audit_rows",
    "catalog",
    "close_support",
    "create_institution",
    "dashboard",
    "fleet",
    "get_institution",
    "approve_support",
    "deny_support",
    "list_audit",
    "list_domains",
    "list_institutions",
    "list_sessions",
    "list_templates",
    "list_plans",
    "list_users",
    "open_support",
    "support_diagnostics",
    "record_audit",
    "require_super_admin",
    "revoke_client",
    "rotate_client_secret",
    "set_client_scopes",
    "set_domain",
    "set_function",
    "set_module",
    "set_status",
    "subscription",
    "update_profile",
    "usage",
]
