"""Identity-card admin API. Capability-gated; tenant scoped from AuthContext."""

from __future__ import annotations
from app.core.tenancy.repository import guard_fetch_or_none, scope_select

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.authorization import AuthContext
from app.core.database import get_session
from app.core.tenancy.capabilities import (
    DEFAULT_TEMPLATE,
    PERSONAS,
    Capability,
    persona_matrix,
    template_for_config,
)
from app.core.tenancy.capability_guard import require_capability, resolve_user_capabilities
from app.models.id_card import IdCardDomain, IdCardOrder
from app.modules.id_cards import service as config_service
from app.modules.id_cards.artifact import render_card_png
from app.modules.id_cards.engine import IdentityCardEngine
from app.modules.id_cards.errors import IdCardError
from app.modules.id_cards.schemas import (
    BulkIssueRequest,
    CardOut,
    LifecycleAction,
    OrderCreate,
    OrderOut,
    TemplateCreate,
    TemplateOut,
)
from app.modules.idcard_institution import settings as institution_settings
from app.modules.idcard_institution.schemas import SettingsUpdate, WorkflowUpdate
from app.modules.idcard_platform import qr as qr_service
from app.modules.idcard_platform import service as platform_service
from app.modules.idcard_platform.features import (
    feature_enabled,
    require_feature,
    tenant_feature_states,
)
from app.modules.idcard_platform.governance import published_presets
from app.modules.idcard_platform.schemas import SelectTemplateInput

router = APIRouter(prefix="/api/v1/id-cards", tags=["Identity Cards"])


def _tenant(ctx: AuthContext) -> str:
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    return ctx.institution_id


def _domain_error(exc: IdCardError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.as_detail())


class ConfigUpdate(BaseModel):
    id_code_prefix: str | None = None
    enabled_audiences: tuple[str, ...] | None = None
    allow_student_theme_choice: bool | None = None
    allow_animation_choice: bool | None = None
    require_photo: bool | None = None
    branding_name: str | None = None


# -------------------------------------------------------------- templates
@router.get("/templates", response_model=list[TemplateOut])
async def list_templates(
    audience: str | None = None,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_VIEW)),
    session: AsyncSession = Depends(get_session),
):
    return await IdentityCardEngine.list_templates(session, _tenant(ctx), audience=audience)


@router.post("/templates", response_model=TemplateOut, status_code=status.HTTP_201_CREATED)
async def create_template(
    payload: TemplateCreate,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_MANAGE)),
    session: AsyncSession = Depends(get_session),
):
    try:
        config = await config_service.get_config(session, _tenant(ctx))
        template = await IdentityCardEngine.create_template(session, _tenant(ctx), payload, config)
        await session.commit()
        return template
    except IdCardError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(status_code=400, detail={"error_code": "INVALID_CONFIG", "message": str(exc)}) from exc


# ------------------------------------------- platform template selection (tenant)
@router.get("/templates/published")
async def list_published_templates(
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_VIEW)),
    session: AsyncSession = Depends(get_session),
):
    """Published platform versions an institution may explicitly select."""
    return await platform_service.list_published_versions(session)


@router.post("/templates/select")
async def select_published_template(
    payload: SelectTemplateInput,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_MANAGE)),
    session: AsyncSession = Depends(get_session),
):
    """Select a published version; existing institution pins are never moved."""
    try:
        result = await platform_service.select_published_version(
            session,
            institution_id=_tenant(ctx),
            version_id=payload.version_id,
            actor=ctx.user_id,
        )
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


@router.get("/templates/assignments")
async def list_template_assignments(
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_VIEW)),
    session: AsyncSession = Depends(get_session),
):
    return await platform_service.list_institution_templates(session, _tenant(ctx))


# ------------------------------------------------ Stage 3: tenant feature surface
@router.get("/features")
async def tenant_features(
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_VIEW)),
    session: AsyncSession = Depends(get_session),
):
    return await tenant_feature_states(session, _tenant(ctx))


@router.get("/workflow-presets")
async def tenant_workflow_presets(
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_VIEW)),
    session: AsyncSession = Depends(get_session),
):
    """Optional starting presets only — institutions choose their own workflow."""
    return await published_presets(session)


class QrResolveRequest(BaseModel):
    token: str


@router.get("/cards/{card_id}/qr-token")
async def card_qr_token(
    card_id: int,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_VIEW)),
    _feature: AuthContext = Depends(require_feature("qr")),
    session: AsyncSession = Depends(get_session),
):
    card = await guard_fetch_or_none(session.get(IdCardDomain, card_id))
    if card is None or str(card.institution_id) != str(_tenant(ctx)):
        raise HTTPException(status_code=404, detail={"error_code": "CARD_NOT_FOUND"})
    # Printed cards need a QR that keeps working; the live status fingerprint
    # still invalidates it when the card is blocked or reissued.
    token = await qr_service.issue_token(session, card, persistent=True)
    url = await qr_service.verification_url(session, token)
    # flower_new_one prints a short /v/<token> URL; the long URL above is kept
    # for every other theme and for previously issued cards.
    short_token = await qr_service.issue_short_token(session, card)
    short_url = await qr_service.verification_short_url(session, short_token)
    await session.commit()
    return {
        "token": token,
        "qr_value": url,
        "short_url": short_url,
        "version": card.version,
        "status": card.status,
    }


@router.post("/qr/resolve")
async def resolve_qr(
    payload: QrResolveRequest,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_VIEW)),
    _feature: AuthContext = Depends(require_feature("qr")),
    session: AsyncSession = Depends(get_session),
):
    """Admin-only resolution: exposes only institution name and card status."""
    return await qr_service.resolve_token(session, payload.token)


# ------------------------------------------ Stage 4: institution administration
@router.get("/settings")
async def get_institution_settings(
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_VIEW)),
    session: AsyncSession = Depends(get_session),
):
    return await institution_settings.get_settings(session, _tenant(ctx))


@router.put("/settings")
async def put_institution_settings(
    payload: SettingsUpdate,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_MANAGE)),
    session: AsyncSession = Depends(get_session),
):
    try:
        result = await institution_settings.update_settings(
            session, institution_id=_tenant(ctx), ctx=ctx, payload=payload
        )
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


@router.get("/workflow")
async def get_workflow(
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_VIEW)),
    session: AsyncSession = Depends(get_session),
):
    return await institution_settings.get_workflow(session, _tenant(ctx))


@router.put("/workflow")
async def put_workflow(
    payload: WorkflowUpdate,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_MANAGE)),
    session: AsyncSession = Depends(get_session),
):
    try:
        result = await institution_settings.update_workflow(
            session, institution_id=_tenant(ctx), ctx=ctx, payload=payload
        )
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


@router.post("/workflow/adopt/{preset_id}")
async def adopt_workflow_preset(
    preset_id: str,
    reason: str,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_MANAGE)),
    session: AsyncSession = Depends(get_session),
):
    try:
        result = await institution_settings.adopt_preset(
            session, institution_id=_tenant(ctx), ctx=ctx, preset_id=preset_id, reason=reason
        )
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


@router.get("/audit")
async def institution_audit(
    limit: int = 50,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_VIEW)),
    session: AsyncSession = Depends(get_session),
):
    return await institution_settings.list_audit(session, _tenant(ctx), limit=limit)


# ----------------------------------------------------------------- config
@router.get("/config")
async def get_config(
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_VIEW)),
    session: AsyncSession = Depends(get_session),
):
    return (await config_service.get_config(session, _tenant(ctx))).model_dump()


@router.put("/config")
async def update_config(
    payload: ConfigUpdate,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_MANAGE)),
    session: AsyncSession = Depends(get_session),
):
    overrides = {key: value for key, value in payload.model_dump().items() if value is not None}
    try:
        config = await config_service.set_config(session, _tenant(ctx), overrides)
        await session.commit()
        return config.model_dump()
    except ValueError as exc:
        await session.rollback()
        raise HTTPException(status_code=400, detail={"error_code": "INVALID_CONFIG", "message": str(exc)}) from exc


# ----------------------------------------------------------------- orders
@router.post("/orders", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
async def book_order(
    payload: OrderCreate,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_ISSUE)),
    _feature: AuthContext = Depends(require_feature("booking")),
    session: AsyncSession = Depends(get_session),
):
    try:
        config = await config_service.get_config(session, _tenant(ctx))
        order = await IdentityCardEngine.book_order(session, _tenant(ctx), payload, config)
        await session.commit()
        return order
    except IdCardError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.get("/orders", response_model=list[OrderOut])
async def list_orders(
    limit: int = 100,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_VIEW)),
    session: AsyncSession = Depends(get_session),
):
    stmt = (
        select(IdCardOrder)
        .where(IdCardOrder.institution_id == _tenant(ctx))
        .order_by(IdCardOrder.created_at.desc())
        .limit(min(limit, 500))
    )
    return list((await session.execute(stmt)).scalars().all())


@router.post("/orders/{order_id}/approve", response_model=OrderOut)
async def approve_order(
    order_id: int,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_ISSUE)),
    _feature: AuthContext = Depends(require_feature("approval")),
    session: AsyncSession = Depends(get_session),
):
    try:
        order = await IdentityCardEngine.approve(
            session, _tenant(ctx), order_id, actor=ctx.user_id
        )
        await session.commit()
        return order
    except IdCardError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.post("/orders/{order_id}/generate", response_model=CardOut)
async def generate_card(
    order_id: int,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_ISSUE)),
    _feature: AuthContext = Depends(require_feature("auto_generation")),
    session: AsyncSession = Depends(get_session),
):
    try:
        config = await config_service.get_config(session, _tenant(ctx))
        card = await IdentityCardEngine.generate(
            session, _tenant(ctx), order_id, config=config, actor=ctx.user_id
        )
        await session.commit()
        return card
    except IdCardError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.post("/orders/{order_id}/issue", response_model=CardOut)
async def issue_order(
    order_id: int,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_ISSUE)),
    _feature: AuthContext = Depends(require_feature("auto_generation")),
    session: AsyncSession = Depends(get_session),
):
    try:
        config = await config_service.get_config(session, _tenant(ctx))
        card = await IdentityCardEngine.issue_order(
            session, _tenant(ctx), order_id, config=config, actor=ctx.user_id
        )
        await session.commit()
        return card
    except IdCardError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.post("/cards/{card_id}/issue", response_model=CardOut)
async def issue_card(
    card_id: int,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_ISSUE)),
    _feature: AuthContext = Depends(require_feature("auto_generation")),
    session: AsyncSession = Depends(get_session),
):
    try:
        config = await config_service.get_config(session, _tenant(ctx))
        card = await IdentityCardEngine.issue_card(
            session, _tenant(ctx), card_id, config=config, actor=ctx.user_id
        )
        await session.commit()
        return card
    except IdCardError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.post("/bulk-issue", response_model=list[CardOut])
async def bulk_issue(
    payload: BulkIssueRequest,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_ISSUE)),
    _feature: AuthContext = Depends(require_feature("bulk_issue")),
    session: AsyncSession = Depends(get_session),
):
    try:
        config = await config_service.get_config(session, _tenant(ctx))
        cards = await IdentityCardEngine.bulk_issue(session, _tenant(ctx), payload, config)
        await session.commit()
        return cards
    except IdCardError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


# ------------------------------------------------------------------ cards
@router.get("/cards", response_model=list[CardOut])
async def list_cards(
    limit: int = 100,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_VIEW)),
    session: AsyncSession = Depends(get_session),
):
    stmt = (
        select(IdCardDomain)
        .where(
            IdCardDomain.institution_id == _tenant(ctx),
            IdCardDomain.deleted_at.is_(None),
        )
        .order_by(IdCardDomain.created_at.desc())
        .limit(min(limit, 500))
    )
    return list((await session.execute(stmt)).scalars().all())


@router.get("/cards/{card_id}", response_model=CardOut)
async def get_card(
    card_id: int,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_VIEW)),
    session: AsyncSession = Depends(get_session),
):
    try:
        return await IdentityCardEngine._get_card(session, _tenant(ctx), card_id)
    except IdCardError as exc:
        raise _domain_error(exc) from exc


@router.get("/cards/{card_id}/artifact")
async def card_artifact(
    card_id: int,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_VIEW)),
    session: AsyncSession = Depends(get_session),
):
    """Static printable PNG rendered from the immutable issue-time snapshot."""
    try:
        card = await IdentityCardEngine._get_card(session, _tenant(ctx), card_id)
        config = await config_service.get_config(session, _tenant(ctx))
        qr_value = None
        if await feature_enabled(session, _tenant(ctx), "qr"):
            try:
                # Printed cards need a scannable URL and a token that stays valid
                # until the card's status/version changes (not a 5-minute token).
                token = await qr_service.issue_token(session, card, persistent=True)
                qr_value = await qr_service.verification_url(session, token)
            except HTTPException:
                qr_value = None  # keep legacy artwork when QR is unavailable
        png = render_card_png(card, branding_name=config.branding_name, qr_value=qr_value)
        return Response(content=png, media_type="image/png")
    except IdCardError as exc:
        raise _domain_error(exc) from exc


@router.post("/cards/{card_id}/reissue", response_model=CardOut)
async def reissue_card(
    card_id: int,
    payload: LifecycleAction,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_MANAGE)),
    _feature: AuthContext = Depends(require_feature("replacement")),
    session: AsyncSession = Depends(get_session),
):
    try:
        config = await config_service.get_config(session, _tenant(ctx))
        card = await IdentityCardEngine.reissue(
            session, _tenant(ctx), card_id, config=config,
            reason=payload.reason, actor=ctx.user_id,
        )
        await session.commit()
        return card
    except IdCardError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


@router.post("/cards/{card_id}/revoke", response_model=CardOut)
async def revoke_card(
    card_id: int,
    payload: LifecycleAction,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_MANAGE)),
    _feature: AuthContext = Depends(require_feature("block_suspend")),
    session: AsyncSession = Depends(get_session),
):
    try:
        card = await IdentityCardEngine.revoke(
            session, _tenant(ctx), card_id,
            reason=payload.reason, actor=ctx.user_id,
        )
        await session.commit()
        return card
    except IdCardError as exc:
        await session.rollback()
        raise _domain_error(exc) from exc


# ------------------------------------------------------- delegation (Stage 5)
class CapabilityToggle(BaseModel):
    persona: str
    capability: str
    allowed: bool
    reason: str = ""


async def _tenant_matrix(session: AsyncSession, institution_id: str) -> dict:
    """Institution-scoped capability matrix for the delegation screen."""
    from app.core.tenancy.entitlements import effective_modules
    from app.models.institution_module import InstitutionModule
    from app.models.role_capability import RoleCapability

    rows = (
        await session.execute(
            select(
                InstitutionModule.module_code,
                InstitutionModule.enabled,
                InstitutionModule.expires_at,
                InstitutionModule.config,
            ).where(InstitutionModule.institution_id == institution_id)
        )
    ).all()
    modules = effective_modules(
        [(code, bool(enabled), expires) for code, enabled, expires, _ in rows],
        now=datetime.now(UTC),
    )
    template = DEFAULT_TEMPLATE
    for _code, _enabled, _expires, config in rows:
        if str(_code) not in {str(m) for m in modules}:
            continue
        candidate = template_for_config(config)
        if candidate != DEFAULT_TEMPLATE:
            template = candidate
            break
    overrides = {
        (row.persona, row.capability): bool(row.allowed)
        for row in (
            await session.execute(
                select(RoleCapability).where(RoleCapability.institution_id == institution_id)
            )
        ).scalars().all()
    }
    return {
        "institution_id": institution_id,
        "template": template,
        "personas": sorted(PERSONAS),
        "matrix": persona_matrix(template=template, modules=modules, overrides=overrides),
    }


@router.get("/access/matrix")
async def get_access_matrix(
    ctx: AuthContext = Depends(require_capability(Capability.USER_MANAGE)),
    session: AsyncSession = Depends(get_session),
):
    """Role/persona capability matrix for this institution (no platform data)."""
    return await _tenant_matrix(session, _tenant(ctx))


@router.put("/access/capability")
async def set_access_capability(
    payload: CapabilityToggle,
    ctx: AuthContext = Depends(require_capability(Capability.USER_MANAGE)),
    session: AsyncSession = Depends(get_session),
):
    """Grant or revoke one capability for one persona, scoped to this tenant."""
    from app.models.role_capability import RoleCapability

    institution_id = _tenant(ctx)
    if payload.persona not in PERSONAS:
        raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_PERSONA"})
    try:
        capability = Capability(payload.capability)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_CAPABILITY"}) from exc

    # An admin may only delegate capabilities they personally possess.
    possessed = await resolve_user_capabilities(session, institution_id, ctx.user_id, ctx.role)
    if capability not in possessed:
        raise HTTPException(
            status_code=403, detail={"error_code": "CANNOT_DELEGATE_UNHELD_CAPABILITY"}
        )

    row = await guard_fetch_or_none(session.get(RoleCapability, (institution_id, payload.persona, capability.value)))
    if row is None:
        row = RoleCapability(
            institution_id=institution_id,
            persona=payload.persona,
            capability=capability.value,
            allowed=payload.allowed,
            updated_by=ctx.user_id,
            updated_at=datetime.now(UTC),
        )
        session.add(row)
    else:
        row.allowed = payload.allowed
        row.updated_by = ctx.user_id
        row.updated_at = datetime.now(UTC)

    await institution_settings.record_audit(
        session,
        institution_id=institution_id,
        ctx=ctx,
        action="CAPABILITY_SET",
        reason=payload.reason or f"{payload.persona}: {capability.value} = {payload.allowed}",
        detail={
            "persona": payload.persona,
            "capability": capability.value,
            "allowed": payload.allowed,
        },
    )
    await session.commit()
    return {
        "persona": payload.persona,
        "capability": capability.value,
        "allowed": payload.allowed,
    }
