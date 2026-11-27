"""Identity-card admin API. Capability-gated; tenant scoped from AuthContext."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.authorization import AuthContext
from app.core.database import get_session
from app.core.tenancy.capabilities import Capability
from app.core.tenancy.capability_guard import require_capability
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
        png = render_card_png(card, branding_name=config.branding_name)
        return Response(content=png, media_type="image/png")
    except IdCardError as exc:
        raise _domain_error(exc) from exc


@router.post("/cards/{card_id}/reissue", response_model=CardOut)
async def reissue_card(
    card_id: int,
    payload: LifecycleAction,
    ctx: AuthContext = Depends(require_capability(Capability.IDCARD_MANAGE)),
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
