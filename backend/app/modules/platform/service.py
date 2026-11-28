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
    Module,
    ModuleStatus,
    Plan,
    activate_plan,
    parse_module,
    parse_plan,
    validate_activation,
)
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
    await session.flush()
    return row


def require_super_admin(ctx: Any) -> None:
    """Guard: only the platform operator. School admins get 403 (I5)."""
    if getattr(ctx, "role", "") != "super_admin":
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
        # First row wins: one plan_code per tenant, stored on the newest activation.
        plan_row = (
            await session.execute(
                select(InstitutionModule.plan_code)
                .where(InstitutionModule.institution_id == inst.id)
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
                "address": f"{inst.slug}.intelliattend.app",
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
        "status": inst.status, "plan_code": None, "module_count": 0,
        "address": f"{inst.slug}.intelliattend.app",
    }
    mods = (await session.execute(select(InstitutionModule).where(InstitutionModule.institution_id == institution_id))).scalars().all()
    domains = (await session.execute(select(InstitutionDomain.domain).where(InstitutionDomain.institution_id == institution_id))).scalars().all()

    # Platform-owned metadata only: identity, entitlement rows and domains.
    detail = dict(row)
    detail.update(
        {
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
async def create_institution(session: Any, *, name: str, slug: str, timezone: str, plan: str, reason: str, actor_id: str, actor_email: str | None) -> dict[str, Any]:
    """Onboard one tenant: identity + default domain + seed modules from a plan."""
    if await session.get(Institution, slug) is not None:
        raise HTTPException(status_code=409, detail={"error_code": "SLUG_TAKEN"})
    plan_enum = parse_plan(plan)
    activation = activate_plan(plan_enum)
    now = datetime.now(UTC)
    inst = Institution(id=slug, slug=slug, name=name, timezone=timezone, status="active")
    session.add(inst)
    session.add(
        InstitutionDomain(
            id=f"dom_{uuid.uuid4().hex[:24]}",
            institution_id=slug,
            domain=f"{slug}.intelliattend.app",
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
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email, institution_id=slug,
        action="TENANT_CREATED", detail={"name": name, "plan": plan_enum.value, "granted": sorted(c.value for c in activation.granted), "reason": reason},
    )
    await session.commit()
    return {"id": slug, "slug": slug, "name": name, "address": f"{slug}.intelliattend.app"}


@platform_level
async def set_module(session: Any, *, institution_id: str, module_code: str, enabled: bool, plan_code: str | None = None, with_dependencies: bool = False, reason: str, actor_id: str, actor_email: str | None) -> dict[str, Any]:
    """Activate/deactivate. Enabling validates `requires`; disabling never deletes rows.

    with_dependencies: when a module is enabled, also enable its full
    `requires` chain in the same write (the "add all prerequisites" button).
    """
    from app.core.tenancy.errors import TenancyError

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    parse_module(module_code)
    if enabled:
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
                        plan_code=plan_code, activated_at=now,
                    )
                )
            else:
                existing.enabled = True
                existing.disabled_at = None
                if plan_code:
                    existing.plan_code = plan_code
        await record_audit(
            session, actor_id=actor_id, actor_email=actor_email, institution_id=institution_id,
            action="MODULE_ACTIVATED", detail={"module": module_code, "with_dependencies": chain, "reason": reason},
        )
        await session.commit()
        return {"institution_id": institution_id, "module_code": module_code, "enabled": True, "activated_chain": chain}
    row = await session.get(InstitutionModule, (institution_id, module_code))
    now = datetime.now(UTC)
    if row is None:
        row = InstitutionModule(institution_id=institution_id, module_code=module_code, enabled=enabled, plan_code=plan_code, activated_at=now)
        session.add(row)
    else:
        row.enabled = enabled
        row.disabled_at = None if enabled else now
        if plan_code:
            row.plan_code = plan_code
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email, institution_id=institution_id,
        action="MODULE_ACTIVATED" if enabled else "MODULE_DEACTIVATED", detail={"module": module_code, "reason": reason},
    )
    await session.commit()
    return {"institution_id": institution_id, "module_code": module_code, "enabled": enabled}


@platform_level
async def set_status(session: Any, *, institution_id: str, status: str, reason: str, actor_id: str, actor_email: str | None) -> dict[str, Any]:
    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    inst.status = status
    inst.updated_at = datetime.now(UTC)
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email, institution_id=institution_id,
        action="TENANT_STATUS", detail={"status": status, "reason": reason},
    )
    await session.commit()
    return {"id": institution_id, "status": status}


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
    rows = (await session.execute(select(InstitutionModule.module_code, InstitutionModule.enabled, InstitutionModule.expires_at).where(InstitutionModule.institution_id == institution_id))).all()
    enabled = effective_modules([(c, bool(e), x) for c, e, x in rows], now=datetime.now(UTC))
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
                "enabled": parse_module(fn["module"]) in enabled,
            }
        )
    return out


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


@platform_level
async def update_profile(session: Any, *, institution_id: str, name: str | None, timezone: str | None, reason: str, actor_id: str, actor_email: str | None) -> dict[str, Any]:
    """Edit tenant identity fields (name, timezone). Audited."""
    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    changed: dict[str, Any] = {}
    if name is not None:
        inst.name = name
        changed["name"] = name
    if timezone is not None:
        inst.timezone = timezone
        changed["timezone"] = timezone
    inst.updated_at = datetime.now(UTC)
    await record_audit(
        session, actor_id=actor_id, actor_email=actor_email, institution_id=institution_id,
        action="TENANT_PROFILE", detail={**changed, "reason": reason},
    )
    await session.commit()
    return {"id": institution_id, "name": inst.name, "timezone": inst.timezone}


@platform_level
async def get_matrix(session: Any, *, institution_id: str, template: str = "departmental") -> dict[str, Any]:
    """Persona × capability matrix, resolved from the module ceiling + overrides."""
    from app.core.tenancy.capabilities import PERSONAS, persona_matrix
    from app.core.tenancy.entitlements import effective_modules
    from app.models.role_capability import RoleCapability

    inst = await session.get(Institution, institution_id)
    if inst is None:
        raise HTTPException(status_code=404, detail={"error_code": "NOT_FOUND"})
    rows = (await session.execute(select(InstitutionModule.module_code, InstitutionModule.enabled, InstitutionModule.expires_at).where(InstitutionModule.institution_id == institution_id))).all()
    modules = effective_modules([(c, bool(e), x) for c, e, x in rows], now=datetime.now(UTC))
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
async def close_support(session: Any, *, session_id: str, reason: str, actor_id: str, actor_email: str | None) -> dict[str, Any]:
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
    return {"session_id": session_id, "closed": True}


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
    from app.models.support_session import PlatformSupportSession
    from app.models.idcard_platform import IdcardInstitutionFeature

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


__all__ = [
    "catalog",
    "close_support",
    "create_institution",
    "dashboard",
    "get_institution",
    "approve_support",
    "deny_support",
    "list_audit",
    "list_institutions",
    "list_sessions",
    "list_templates",
    "open_support",
    "support_diagnostics",
    "record_audit",
    "require_super_admin",
    "revoke_client",
    "rotate_client_secret",
    "set_client_scopes",
    "set_module",
    "set_status",
]
