"""Platform ID Card governance API.

Routes are mounted without a tenant module gate: platform admins have no
institution context and must never read tenant card/RFID records here.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session
from app.modules.idcard_platform import governance, service
from app.modules.idcard_platform.schemas import (
    BlueprintCreate,
    BootstrapRequest,
    FeatureUpdate,
    GrantAdminRequest,
    InstitutionFeatureUpdate,
    QrConfigCreate,
    WorkflowPresetCreate,
    capability_catalog,
)

router = APIRouter(prefix="/api/v1/platform/id-cards", tags=["Platform: ID Cards"])


async def _guard(
    ctx: AuthContext = Depends(authorize()),
    session: AsyncSession = Depends(get_session),
) -> tuple[AuthContext, AsyncSession]:
    await service.require_idcard_platform_admin(session, ctx)
    return ctx, session


@router.post("/bootstrap")
async def bootstrap(
    payload: BootstrapRequest,
    ctx: AuthContext = Depends(authorize()),
    session: AsyncSession = Depends(get_session),
):
    """One-time bootstrap of the dedicated ID Card platform authority."""
    service.require_super_admin(ctx)
    return await service.bootstrap_platform_admin(
        session, ctx=ctx, reason=payload.reason
    )


@router.get("/dashboard")
async def dashboard(guard: tuple[AuthContext, AsyncSession] = Depends(_guard)):
    _ctx, session = guard
    return await service.dashboard(session)


@router.get("/capabilities")
async def capabilities(_: tuple[AuthContext, AsyncSession] = Depends(_guard)):
    """Read-only capability catalog for later governance stages."""
    return capability_catalog()


@router.get("/admins")
async def admins(guard: tuple[AuthContext, AsyncSession] = Depends(_guard)):
    _ctx, session = guard
    return await service.list_admin_roles(session)


@router.post("/admins", status_code=201)
async def grant_admin(
    payload: GrantAdminRequest,
    guard: tuple[AuthContext, AsyncSession] = Depends(_guard),
):
    ctx, session = guard
    try:
        result = await service.grant_admin_role(
            session, ctx=ctx, platform_admin_id=payload.platform_admin_id
        )
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


@router.post("/admins/{role_id}/revoke")
async def revoke_admin(
    role_id: str,
    guard: tuple[AuthContext, AsyncSession] = Depends(_guard),
):
    ctx, session = guard
    try:
        result = await service.revoke_admin_role(session, ctx=ctx, role_id=role_id)
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


@router.get("/audit")
async def audit(
    limit: int = 50,
    guard: tuple[AuthContext, AsyncSession] = Depends(_guard),
):
    _ctx, session = guard
    return await service.list_audit(session, limit=limit)


# ------------------------------------------------- platform template governance
@router.get("/templates")
async def list_blueprints(guard: tuple[AuthContext, AsyncSession] = Depends(_guard)):
    _ctx, session = guard
    return await service.list_blueprints(session)


@router.post("/templates", status_code=201)
async def create_blueprint(
    payload: BlueprintCreate,
    guard: tuple[AuthContext, AsyncSession] = Depends(_guard),
):
    ctx, session = guard
    try:
        result = await service.create_blueprint(session, ctx=ctx, payload=payload)
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


@router.get("/templates/{blueprint_id}")
async def get_blueprint(
    blueprint_id: str,
    guard: tuple[AuthContext, AsyncSession] = Depends(_guard),
):
    _ctx, session = guard
    return await service.get_blueprint(session, blueprint_id)


@router.put("/templates/{blueprint_id}")
async def update_blueprint(
    blueprint_id: str,
    payload: BlueprintCreate,
    guard: tuple[AuthContext, AsyncSession] = Depends(_guard),
):
    ctx, session = guard
    try:
        result = await service.update_blueprint(
            session, ctx=ctx, blueprint_id=blueprint_id, payload=payload
        )
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


@router.post("/templates/{blueprint_id}/publish")
async def publish_blueprint(
    blueprint_id: str,
    guard: tuple[AuthContext, AsyncSession] = Depends(_guard),
):
    ctx, session = guard
    try:
        result = await service.publish_version(session, ctx=ctx, blueprint_id=blueprint_id)
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


@router.post("/templates/{blueprint_id}/archive")
async def archive_blueprint(
    blueprint_id: str,
    guard: tuple[AuthContext, AsyncSession] = Depends(_guard),
):
    ctx, session = guard
    try:
        result = await service.archive_blueprint(session, ctx=ctx, blueprint_id=blueprint_id)
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


@router.post("/templates/{blueprint_id}/unarchive")
async def unarchive_blueprint(
    blueprint_id: str,
    guard: tuple[AuthContext, AsyncSession] = Depends(_guard),
):
    ctx, session = guard
    try:
        result = await service.unarchive_blueprint(
            session, ctx=ctx, blueprint_id=blueprint_id
        )
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


# ------------------------------------------------ Stage 3: feature governance
@router.get("/features")
async def list_features(guard: tuple[AuthContext, AsyncSession] = Depends(_guard)):
    _ctx, session = guard
    return await governance.list_features(session)


@router.put("/features/{feature_code}")
async def set_feature(
    feature_code: str,
    payload: FeatureUpdate,
    guard: tuple[AuthContext, AsyncSession] = Depends(_guard),
):
    ctx, session = guard
    try:
        result = await governance.set_platform_feature(
            session, ctx=ctx, feature_code=feature_code, enabled=payload.enabled,
            reason=payload.reason,
        )
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


@router.get("/features/institutions/{institution_id}")
async def institution_features(
    institution_id: str,
    guard: tuple[AuthContext, AsyncSession] = Depends(_guard),
):
    _ctx, session = guard
    return await governance.list_institution_features(session, institution_id)


@router.put("/features/institutions/{institution_id}/{feature_code}")
async def set_institution_feature(
    institution_id: str,
    feature_code: str,
    payload: InstitutionFeatureUpdate,
    guard: tuple[AuthContext, AsyncSession] = Depends(_guard),
):
    ctx, session = guard
    try:
        result = await governance.set_institution_feature(
            session, ctx=ctx, institution_id=institution_id,
            feature_code=feature_code, enabled=payload.enabled, reason=payload.reason,
        )
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


# --------------------------------------------------- Stage 3: QR governance
@router.get("/qr-configs")
async def list_qr_configs(guard: tuple[AuthContext, AsyncSession] = Depends(_guard)):
    _ctx, session = guard
    return await governance.list_qr_configs(session)


@router.post("/qr-configs", status_code=201)
async def create_qr_config(
    payload: QrConfigCreate,
    guard: tuple[AuthContext, AsyncSession] = Depends(_guard),
):
    ctx, session = guard
    try:
        result = await governance.create_qr_config(session, ctx=ctx, payload=payload)
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


@router.post("/qr-configs/{config_id}/publish")
async def publish_qr_config(
    config_id: str,
    reason: str = "",
    guard: tuple[AuthContext, AsyncSession] = Depends(_guard),
):
    ctx, session = guard
    try:
        result = await governance.publish_qr_config(session, ctx=ctx, config_id=config_id, reason=reason)
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


@router.post("/qr-configs/{config_id}/archive")
async def archive_qr_config(
    config_id: str,
    reason: str = "",
    guard: tuple[AuthContext, AsyncSession] = Depends(_guard),
):
    ctx, session = guard
    try:
        result = await governance.archive_qr_config(session, ctx=ctx, config_id=config_id, reason=reason)
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


@router.post("/qr-configs/{config_id}/unarchive")
async def unarchive_qr_config(
    config_id: str,
    reason: str = "",
    guard: tuple[AuthContext, AsyncSession] = Depends(_guard),
):
    ctx, session = guard
    try:
        result = await governance.unarchive_qr_config(session, ctx=ctx, config_id=config_id, reason=reason)
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


# ------------------------------------------- Stage 3: workflow presets
@router.get("/workflow-presets")
async def list_presets(guard: tuple[AuthContext, AsyncSession] = Depends(_guard)):
    _ctx, session = guard
    return await governance.list_presets(session)


@router.post("/workflow-presets", status_code=201)
async def create_preset(
    payload: WorkflowPresetCreate,
    guard: tuple[AuthContext, AsyncSession] = Depends(_guard),
):
    ctx, session = guard
    try:
        result = await governance.create_preset(session, ctx=ctx, payload=payload)
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


@router.post("/workflow-presets/{preset_id}/publish")
async def publish_preset(
    preset_id: str,
    reason: str = "",
    guard: tuple[AuthContext, AsyncSession] = Depends(_guard),
):
    ctx, session = guard
    try:
        result = await governance.publish_preset(session, ctx=ctx, preset_id=preset_id, reason=reason)
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


@router.post("/workflow-presets/{preset_id}/archive")
async def archive_preset(
    preset_id: str,
    reason: str = "",
    guard: tuple[AuthContext, AsyncSession] = Depends(_guard),
):
    ctx, session = guard
    try:
        result = await governance.archive_preset(session, ctx=ctx, preset_id=preset_id, reason=reason)
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise


@router.post("/workflow-presets/{preset_id}/unarchive")
async def unarchive_preset(
    preset_id: str,
    reason: str = "",
    guard: tuple[AuthContext, AsyncSession] = Depends(_guard),
):
    ctx, session = guard
    try:
        result = await governance.unarchive_preset(session, ctx=ctx, preset_id=preset_id, reason=reason)
        await session.commit()
        return result
    except HTTPException:
        await session.rollback()
        raise
