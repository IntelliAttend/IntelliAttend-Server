"""RFID admin API + device-facing tap resolver.

Admin routes are capability-gated and tenant scoped. Device routes live on a
separate router with reader device credentials only — never a user login.
"""

from __future__ import annotations

import hashlib
import hmac
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.authorization import AuthContext, authorize
from app.core.database import bind_session_tenant, get_session
from app.core.limiter import get_reader_key, limiter
from app.core.tenancy.capabilities import Capability
from app.core.tenancy.capability_guard import ensure_capability, require_capability
from app.core.tenancy.entitlements import Module as TenantModule
from app.core.tenancy.entitlements import effective_modules
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.core.time import now
from app.models.rfid import RfidAccessPolicy, RfidReader
from app.modules.idcard_institution import settings as institution_settings
from app.modules.idcard_institution.schemas import PolicyUpdate, RfidSettingsUpdate, ZoneUpdate
from app.modules.idcard_platform.features import ensure_feature, require_feature
from app.modules.rfid.access import RfidAccessResolver
from app.modules.rfid.errors import CrossTenantError, ReaderAuthError, RfidError
from app.modules.rfid.registry import RfidRegistryService, normalize_uid
from app.modules.rfid.schemas import (
    AssignmentOut,
    AssignRequest,
    DecisionOut,
    ImportRequest,
    LifecycleAction,
    PhysicalCardCreate,
    PhysicalCardOut,
    PolicyCreate,
    PolicyOut,
    ReaderCreate,
    ReaderOut,
    ReaderScanIn,
    ReaderSecretOut,
    SimulateRequest,
    TapRequest,
    ZoneCreate,
    ZoneOut,
)

router = APIRouter(prefix="/api/v1/rfid", tags=["RFID Credentials"])
# Device routes are deliberately mounted WITHOUT the user-token module gate.
device_router = APIRouter(prefix="/api/v1/rfid", tags=["RFID Devices"])


def _tenant(ctx: AuthContext) -> str:
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    return ctx.institution_id


def _domain_error(exc: RfidError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.as_detail())


# --------------------------------------------------------------- inventory
@router.post("/cards", response_model=PhysicalCardOut, status_code=status.HTTP_201_CREATED)
async def register_card(
    payload: PhysicalCardCreate,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_INVENTORY)),
    _feature: AuthContext = Depends(require_feature("rfid")),
    session: AsyncSession = Depends(get_session),
):
    try:
        card = await RfidRegistryService.register_card(session, _tenant(ctx), payload)
        await session.commit()
        return card
    except RfidError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.get("/cards", response_model=list[PhysicalCardOut])
async def list_cards(
    state: str | None = None,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_INVENTORY)),
    _feature: AuthContext = Depends(require_feature("rfid")),
    session: AsyncSession = Depends(get_session),
):
    return await RfidRegistryService.list_cards(session, _tenant(ctx), state=state)


@router.post("/import")
async def import_cards(
    payload: ImportRequest,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_INVENTORY)),
    _feature: AuthContext = Depends(require_feature("rfid")),
    session: AsyncSession = Depends(get_session),
):
    result = await RfidRegistryService.import_cards(session, _tenant(ctx), payload)
    await session.commit()
    return result


# -------------------------------------------------------------- assignment
@router.post("/assign", response_model=AssignmentOut, status_code=status.HTTP_201_CREATED)
async def assign(
    payload: AssignRequest,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_ASSIGN)),
    _feature: AuthContext = Depends(require_feature("rfid")),
    session: AsyncSession = Depends(get_session),
):
    try:
        assignment = await RfidRegistryService.assign(
            session,
            _tenant(ctx),
            uid=payload.uid,
            person_id=payload.person_id,
            person_role=payload.person_role,
            card_id=payload.card_id,
            actor=ctx.user_id,
        )
        await session.commit()
        return assignment
    except RfidError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.get("/assignments", response_model=list[AssignmentOut])
async def list_assignments(
    person_id: str | None = None,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_LOOKUP)),
    session: AsyncSession = Depends(get_session),
):
    return await RfidRegistryService.list_assignments(session, _tenant(ctx), person_id=person_id)


@router.post("/assignments/{assignment_id}/release", response_model=AssignmentOut)
async def release_assignment(
    assignment_id: int,
    payload: LifecycleAction,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_ASSIGN)),
    _feature: AuthContext = Depends(require_feature("rfid")),
    session: AsyncSession = Depends(get_session),
):
    try:
        assignment = await RfidRegistryService.release(
            session,
            _tenant(ctx),
            assignment_id=assignment_id,
            reason=payload.reason,
            actor=ctx.user_id,
            target_state=payload.target_state or "RETURNED",
        )
        await session.commit()
        return assignment
    except RfidError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


# Suspend / reissue / retire are separate capabilities: one blanket gate
# cannot express the physical lifecycle correctly.
_LIFECYCLE_CAPABILITY: dict[str, Capability] = {
    "ACTIVE": Capability.RFID_REISSUE,
    "SUSPENDED": Capability.RFID_SUSPEND,
    "LOST": Capability.RFID_SUSPEND,
    "DAMAGED": Capability.RFID_SUSPEND,
    "RETURNED": Capability.RFID_ASSIGN,
    "BLOCKED": Capability.RFID_RETIRE,
    "RETIRED": Capability.RFID_RETIRE,
    "DESTROYED": Capability.RFID_RETIRE,
}


async def lifecycle_ctx(
    request: Request,
    ctx: AuthContext = Depends(authorize()),
    session: AsyncSession = Depends(get_session),
) -> AuthContext:
    """Resolve the capability and platform feature required by the target state."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    target = str(body.get("target_state") or "BLOCKED").upper()
    await ensure_capability(ctx, _LIFECYCLE_CAPABILITY.get(target, Capability.RFID_RETIRE))
    if target in {"SUSPENDED", "LOST", "DAMAGED", "BLOCKED"}:
        await ensure_feature(session, ctx.institution_id or "", "block_suspend")
    return ctx


@router.post("/cards/{uid}/lifecycle", response_model=PhysicalCardOut)
async def lifecycle(
    uid: str,
    payload: LifecycleAction,
    ctx: AuthContext = Depends(lifecycle_ctx),
    session: AsyncSession = Depends(get_session),
):
    try:
        card = await RfidRegistryService.set_state(
            session,
            _tenant(ctx),
            uid=uid,
            target=payload.target_state or "BLOCKED",
            reason=payload.reason,
            actor=ctx.user_id,
            blacklist=payload.blacklist,
        )
        await session.commit()
        return card
    except RfidError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.get("/lookup")
async def lookup(
    uid: str,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_LOOKUP)),
    session: AsyncSession = Depends(get_session),
):
    try:
        return await RfidRegistryService.lookup(session, _tenant(ctx), normalize_uid(uid))
    except RfidError as exc:
        raise _domain_error(exc) from exc


@router.get("/events")
async def card_events(
    limit: int = 100,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_LOOKUP)),
    session: AsyncSession = Depends(get_session),
):
    from app.modules.rfid.schemas import RfidEventOut

    events = await RfidRegistryService.events(session, _tenant(ctx), limit=limit)
    return [RfidEventOut.model_validate(event) for event in events]


# ---------------------------------------------------------- zones/readers
@router.post("/zones", response_model=ZoneOut, status_code=status.HTTP_201_CREATED)
async def create_zone(
    payload: ZoneCreate,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_INVENTORY)),
    _feature: AuthContext = Depends(require_feature("rfid")),
    session: AsyncSession = Depends(get_session),
):
    zone = await RfidAccessResolver.create_zone(session, _tenant(ctx), payload)
    await session.commit()
    return zone


@router.get("/zones", response_model=list[ZoneOut])
async def list_zones(
    ctx: AuthContext = Depends(require_capability(Capability.RFID_LOOKUP)),
    session: AsyncSession = Depends(get_session),
):
    return await RfidAccessResolver.list_zones(session, _tenant(ctx))


@router.post("/readers", response_model=ReaderOut, status_code=status.HTTP_201_CREATED)
async def create_reader(
    payload: ReaderCreate,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_INVENTORY)),
    _feature: AuthContext = Depends(require_feature("rfid")),
    session: AsyncSession = Depends(get_session),
):
    try:
        reader = await RfidAccessResolver.create_reader(session, _tenant(ctx), payload)
        await session.commit()
        return reader
    except RfidError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.get("/readers", response_model=list[ReaderOut])
async def list_readers(
    ctx: AuthContext = Depends(require_capability(Capability.RFID_LOOKUP)),
    session: AsyncSession = Depends(get_session),
):
    return await RfidAccessResolver.list_readers(session, _tenant(ctx))


@router.post("/readers/{reader_id}/status", response_model=ReaderOut)
async def set_reader_status(
    reader_id: int,
    status_value: str,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_INVENTORY)),
    _feature: AuthContext = Depends(require_feature("rfid")),
    session: AsyncSession = Depends(get_session),
):
    try:
        reader = await RfidAccessResolver.set_reader_status(
            session, _tenant(ctx), reader_id, status_value, actor=ctx.user_id
        )
        await session.commit()
        return reader
    except RfidError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.post("/readers/{reader_id}/rotate-secret", response_model=ReaderSecretOut)
async def rotate_reader_secret(
    reader_id: int,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_INVENTORY)),
    _feature: AuthContext = Depends(require_feature("rfid")),
    session: AsyncSession = Depends(get_session),
):
    """Rotate a reader's pairing secret; the plaintext is returned once only."""
    try:
        secret = await RfidAccessResolver.rotate_reader_secret(
            session, _tenant(ctx), reader_id, actor=ctx.user_id
        )
        await session.commit()
        reader = await guard_fetch_or_none(session.get(RfidReader, reader_id))
        return ReaderSecretOut(
            reader_id=reader.id, device_uid=reader.device_uid, pairing_secret=secret
        )
    except RfidError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.get("/settings")
async def get_rfid_settings(
    ctx: AuthContext = Depends(require_capability(Capability.RFID_INVENTORY)),
    session: AsyncSession = Depends(get_session),
):
    return await institution_settings.get_rfid_settings(session, _tenant(ctx))


@router.put("/settings")
async def put_rfid_settings(
    payload: RfidSettingsUpdate,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_INVENTORY)),
    _feature: AuthContext = Depends(require_feature("rfid")),
    session: AsyncSession = Depends(get_session),
):
    try:
        result = await institution_settings.update_rfid_settings(
            session, institution_id=_tenant(ctx), ctx=ctx, payload=payload
        )
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


@router.put("/zones/{zone_id}", response_model=ZoneOut)
async def set_zone_enabled(
    zone_id: int,
    payload: ZoneUpdate,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_INVENTORY)),
    _feature: AuthContext = Depends(require_feature("rfid")),
    session: AsyncSession = Depends(get_session),
):
    try:
        zone = await RfidAccessResolver.set_zone_enabled(
            session, _tenant(ctx), zone_id, enabled=payload.enabled,
            actor=ctx.user_id, reason=payload.reason,
        )
        await institution_settings.record_audit(
            session,
            institution_id=_tenant(ctx),
            ctx=ctx,
            action="RFID_ZONE_UPDATED",
            reason=payload.reason,
            detail={"zone_id": zone.id, "code": zone.code, "enabled": zone.enabled},
        )
        await session.commit()
        return zone
    except RfidError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.put("/policies/{policy_id}", response_model=PolicyOut)
async def update_policy(
    policy_id: int,
    payload: PolicyUpdate,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_INVENTORY)),
    _feature: AuthContext = Depends(require_feature("rfid")),
    session: AsyncSession = Depends(get_session),
):
    try:
        existing = await guard_fetch_or_none(session.get(RfidAccessPolicy, policy_id))
        if existing is None or str(existing.institution_id) != str(_tenant(ctx)):
            raise CrossTenantError()
        replacement = await RfidAccessResolver.update_policy(
            session,
            _tenant(ctx),
            policy_id,
            PolicyCreate(
                zone_id=existing.zone_id,
                allowed_roles=payload.allowed_roles,
                allowed_person_ids=payload.allowed_person_ids,
                days_of_week=payload.days_of_week,
                allowed_from=payload.allowed_from,
                allowed_until=payload.allowed_until,
                require_active_card=payload.require_active_card,
                priority=payload.priority,
                enabled=payload.enabled,
                effective_from=payload.effective_from,
                effective_until=payload.effective_until,
            ),
            actor=ctx.user_id,
        )
        await institution_settings.record_audit(
            session,
            institution_id=_tenant(ctx),
            ctx=ctx,
            action="RFID_POLICY_UPDATED",
            reason=payload.reason,
            detail={"zone_id": replacement.zone_id, "version": replacement.version},
        )
        await session.commit()
        return replacement
    except RfidError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.post("/policies/{policy_id}/disable", response_model=PolicyOut)
async def disable_policy(
    policy_id: int,
    payload: ZoneUpdate,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_INVENTORY)),
    _feature: AuthContext = Depends(require_feature("rfid")),
    session: AsyncSession = Depends(get_session),
):
    try:
        policy = await RfidAccessResolver.disable_policy(
            session, _tenant(ctx), policy_id, actor=ctx.user_id
        )
        await institution_settings.record_audit(
            session,
            institution_id=_tenant(ctx),
            ctx=ctx,
            action="RFID_POLICY_DISABLED",
            reason=payload.reason,
            detail={"zone_id": policy.zone_id, "version": policy.version},
        )
        await session.commit()
        return policy
    except RfidError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.post("/policies", response_model=PolicyOut, status_code=status.HTTP_201_CREATED)
async def create_policy(
    payload: PolicyCreate,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_INVENTORY)),
    _feature: AuthContext = Depends(require_feature("rfid")),
    session: AsyncSession = Depends(get_session),
):
    try:
        policy = await RfidAccessResolver.create_policy(session, _tenant(ctx), payload)
        await session.commit()
        return policy
    except RfidError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.get("/policies", response_model=list[PolicyOut])
async def list_policies(
    zone_id: int | None = None,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_LOOKUP)),
    session: AsyncSession = Depends(get_session),
):
    return await RfidAccessResolver.list_policies(session, _tenant(ctx), zone_id)


@router.get("/tap-events")
async def tap_events(
    limit: int = 100,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_LOOKUP)),
    session: AsyncSession = Depends(get_session),
):
    from app.modules.rfid.schemas import TapEventOut

    events = await RfidAccessResolver.tap_events(session, _tenant(ctx), limit=limit)
    return [TapEventOut.model_validate(event) for event in events]


@router.post("/simulate", response_model=DecisionOut)
async def simulate_scan(
    payload: SimulateRequest,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_SIMULATE)),
    _feature: AuthContext = Depends(require_feature("rfid")),
    session: AsyncSession = Depends(get_session),
):
    """Admin-authorized simulation using the same decision engine as real taps."""
    try:
        decision = await RfidAccessResolver.simulate(
            session,
            _tenant(ctx),
            zone_id=payload.zone_id,
            uid=payload.uid,
            reader_id=payload.reader_id,
            context=payload.context,
            dedupe_key=payload.dedupe_key,
            occurred_at=payload.occurred_at,
            at=payload.at,
        )
        await session.commit()
        return decision
    except RfidError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


# ------------------------------------------------------------ device routes
async def require_reader(
    x_reader_device_uid: str = Header(..., alias="X-Reader-Device-Uid"),
    x_reader_secret: str = Header(..., alias="X-Reader-Secret"),
    session: AsyncSession = Depends(get_session),
) -> tuple[str, str]:
    """Reader device auth: pairing secret hash, constant-time compare (fail closed).

    The authenticated reader's institution is the ONLY tenant used by device
    routes. No user token, no tenant claim from the client is accepted.
    """
    reader = (
        await session.execute(
            scope_select(
                select(RfidReader).where(RfidReader.device_uid == x_reader_device_uid),
                RfidReader,
                allow_no_campus=True,  # reader header auth; tenant derived from row
            )
        )
    ).scalar_one_or_none()
    if reader is None or reader.status != "ACTIVE" or not reader.institution_id:
        raise HTTPException(status_code=401, detail={"error_code": "READER_AUTH_FAILED"})
    digest = hashlib.sha256(x_reader_secret.encode("utf-8")).hexdigest()
    if not hmac.compare_digest(digest, reader.pairing_secret_hash):
        raise HTTPException(status_code=401, detail={"error_code": "READER_AUTH_FAILED"})

    # Device routes have no user token, so enforce the module entitlement here.
    from app.models.institution_module import InstitutionModule

    module_rows = (
        await session.execute(
            select(
                InstitutionModule.module_code,
                InstitutionModule.enabled,
                InstitutionModule.expires_at,
            ).where(InstitutionModule.institution_id == reader.institution_id)
        )
    ).all()
    modules = effective_modules(
        [(code, bool(enabled), expires) for code, enabled, expires in module_rows],
        now=datetime.now(UTC),
    )
    if TenantModule.RFID_ACCESS not in modules:
        raise HTTPException(status_code=403, detail={"error_code": "MODULE_NOT_ENABLED"})

    # Bind the device session to the reader's tenant so any institution-scoped
    # DB policy applies to everything that follows.
    await bind_session_tenant(session, reader.institution_id)
    await ensure_feature(session, reader.institution_id, "rfid")
    reader.last_seen_at = now()
    await session.flush()
    return str(reader.institution_id), reader.device_uid


@device_router.post("/reader-events")
@limiter.limit("60/minute", key_func=get_reader_key)
async def reader_event(
    request: Request,
    payload: ReaderScanIn,
    device: tuple[str, str] = Depends(require_reader),
):
    """A reader (or provisioning-client bridge) reports a scanned UID."""
    from app.modules.rfid.bridge import publish_scan

    institution_id, device_uid = device
    uid = normalize_uid(payload.uid)
    return await publish_scan(institution_id, device_uid, uid)


@router.get("/reader-events/latest")
async def latest_reader_event(
    device_uid: str,
    ctx: AuthContext = Depends(require_capability(Capability.RFID_ASSIGN)),
):
    """Assignment station polls the most recent scan for one reader."""
    from app.modules.rfid.bridge import latest_scan

    scan = await latest_scan(_tenant(ctx), device_uid)
    return {"scan": scan}


@device_router.post("/resolve", response_model=DecisionOut)
@limiter.limit("60/minute", key_func=get_reader_key)
async def resolve_tap(
    request: Request,
    payload: TapRequest,
    device: tuple[str, str] = Depends(require_reader),
    session: AsyncSession = Depends(get_session),
):
    institution_id, device_uid = device
    if str(payload.reader_device_uid).strip().upper() != str(device_uid).strip().upper():
        raise _domain_error(
            ReaderAuthError("READER_DEVICE_MISMATCH", "Payload reader is not the authenticated device")
        )
    try:
        decision = await RfidAccessResolver.resolve(
            session,
            institution_id,
            reader_device_uid=device_uid,
            uid=payload.uid,
            context=payload.context,
            dedupe_key=payload.dedupe_key,
            occurred_at=payload.occurred_at,
        )
        await session.commit()
        return decision
    except RfidError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc
