"""Platform service — super-admin operations across every tenant.

Every function here is @platform_level: it runs with NO TenantContext and
must never call scope_select/stamp_instance (those require one). Cross-tenant
access is the point; the ledger is the control. Every mutation writes a
PlatformAuditEvent row before returning — see record_audit().
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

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
async def create_institution(session: Any, *, name: str, slug: str, timezone: str, plan: str, actor_id: str, actor_email: str | None) -> dict[str, Any]:
    """Onboard one tenant: identity + default domain + seed modules from a plan.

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
    plan_enum = parse_plan(plan)
    activation = activate_plan(plan_enum)
    now = datetime.now(UTC)
    inst = Institution(
        id=slug, slug=slug, name=name, timezone=timezone, status="provisioning"
    )
    session.add(inst)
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
    for code in activation.granted:
        session.add(
            InstitutionModule(
                institution_id=slug,
                module_code=code.value,
                enabled=True,
                plan_code=plan_enum.value,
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
        detail={
            "name": name,
            "plan": plan_enum.value,
            "granted": sorted(c.value for c in activation.granted),
            "roles": role_count,
            "lifecycle_state": "provisioning",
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
async def list_users(session: Any, *, institution_id: str, limit: int = 100, role: str = "") -> list[dict[str, Any]]:
    """Read-only roster of ONE tenant, for the operator. Never a workflow UI."""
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
    } if _table_exists(session, "role_capabilities") else {}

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


def _table_exists(session: Any, name: str) -> bool:
    from sqlalchemy import text

    try:
        session.execute(text(f"SELECT 1 FROM {name} LIMIT 1"))
        return True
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
    boards = (await session.execute(select(BoardProfile).order_by(BoardProfile.device_name))).scalars().all()
    latest: dict[str, datetime] = {}
    for board_id, seen in (
        await session.execute(
            select(BoardHeartbeat.board_id, func.max(BoardHeartbeat.last_heartbeat_at)).group_by(BoardHeartbeat.board_id)
        )
    ).all():
        latest[board_id] = seen
    now = datetime.now(UTC)
    return [
        {
            "id": b.id,
            "board_id": b.user_id,
            "name": b.device_name or b.user_id,
            "institution_id": b.institution_id,
            "status": b.status,
            "app_version": b.app_version,
            "last_heartbeat_at": latest.get(b.user_id).isoformat() if latest.get(b.user_id) else None,
            "online": bool(latest.get(b.user_id) and (now - latest[b.user_id]) < timedelta(minutes=5)),
        }
        for b in boards
    ]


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
