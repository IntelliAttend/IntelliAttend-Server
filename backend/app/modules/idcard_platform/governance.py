"""Stage 3 platform governance: features, QR standards and workflow presets.

Platform-only functions read platform tables (no institution_id). Published QR
configurations and workflow presets are immutable; editing a published row
creates a new DRAFT version. RFID and QR are independent features.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.authorization import AuthContext
from app.core.tenancy.context import platform_level
from app.models.idcard_platform import (
    IdcardFeatureCatalog,
    IdcardInstitutionFeature,
    IdcardQrConfiguration,
    IdcardWorkflowPreset,
)
from app.models.institution import Institution
from app.modules.idcard_platform import service as audit_service


async def _require_institution(session: AsyncSession, institution_id: str) -> Institution:
    """Fail closed on an unknown institution id instead of inventing defaults.

    Without this, typing any random string returns every feature as Enabled
    (the no-override default below) for an institution that does not exist.
    """
    institution = await session.get(Institution, institution_id)
    if institution is None:
        raise HTTPException(
            status_code=404, detail={"error_code": "INSTITUTION_NOT_FOUND"}
        )
    return institution


@platform_level
async def list_features(session: AsyncSession) -> list[dict[str, Any]]:
    rows = (
        await session.execute(select(IdcardFeatureCatalog).order_by(IdcardFeatureCatalog.feature_code))
    ).scalars().all()
    return [
        {
            "code": row.feature_code,
            "name": row.name,
            "category": row.category,
            "description": row.description,
            "enabled": row.enabled,
            "configurable": row.configurable,
        }
        for row in rows
    ]


@platform_level
async def set_platform_feature(
    session: AsyncSession, *, ctx: AuthContext, feature_code: str, enabled: bool, reason: str = ""
) -> dict[str, Any]:
    row = (
        await session.execute(
            select(IdcardFeatureCatalog).where(IdcardFeatureCatalog.feature_code == feature_code)
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail={"error_code": "FEATURE_NOT_FOUND"})
    row.enabled = enabled
    row.updated_at = datetime.now(UTC)
    await audit_service.record_audit(
        session,
        ctx=ctx,
        action="ID_CARD_FEATURE_PLATFORM_SET",
        target_type="idcard_feature",
        target_id=feature_code,
        detail={"enabled": enabled, "reason": reason},
    )
    await session.flush()
    return {"code": feature_code, "enabled": row.enabled}


@platform_level
async def list_institution_features(session: AsyncSession, institution_id: str) -> list[dict[str, Any]]:
    # A real institution with no override inherits platform defaults (Enabled);
    # an unknown id is an error, never a page of invented Enabled switches.
    await _require_institution(session, institution_id)
    catalog = (
        await session.execute(select(IdcardFeatureCatalog).order_by(IdcardFeatureCatalog.feature_code))
    ).scalars().all()
    overrides = {
        row.feature_code: row.enabled
        for row in (
            await session.execute(
                select(IdcardInstitutionFeature).where(
                    IdcardInstitutionFeature.institution_id == institution_id
                )
            )
        ).scalars().all()
    }
    return [
        {
            "code": row.feature_code,
            "enabled": bool(overrides.get(row.feature_code, True)),
            "platform_enabled": row.enabled,
            "configurable": row.configurable,
        }
        for row in catalog
    ]


@platform_level
async def set_institution_feature(
    session: AsyncSession,
    *,
    ctx: AuthContext,
    institution_id: str,
    feature_code: str,
    enabled: bool,
    reason: str = "",
) -> dict[str, Any]:
    await _require_institution(session, institution_id)
    feature = (
        await session.execute(
            select(IdcardFeatureCatalog).where(IdcardFeatureCatalog.feature_code == feature_code)
        )
    ).scalar_one_or_none()
    if feature is None or not feature.configurable:
        raise HTTPException(status_code=404, detail={"error_code": "FEATURE_NOT_AVAILABLE"})
    row = (
        await session.execute(
            select(IdcardInstitutionFeature).where(
                IdcardInstitutionFeature.institution_id == institution_id,
                IdcardInstitutionFeature.feature_code == feature_code,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = IdcardInstitutionFeature(
            institution_id=institution_id,
            feature_code=feature_code,
            enabled=enabled,
            configured_by=ctx.user_id,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        session.add(row)
    else:
        row.enabled = enabled
        row.configured_by = ctx.user_id
        row.updated_at = datetime.now(UTC)
    await audit_service.record_audit(
        session,
        ctx=ctx,
        action="ID_CARD_FEATURE_INSTITUTION_SET",
        target_type="institution_feature",
        target_id=f"{institution_id}:{feature_code}",
        detail={"enabled": enabled, "reason": reason},
    )
    await session.flush()
    return {"institution_id": institution_id, "code": feature_code, "enabled": row.enabled}


def _qr_view(row: IdcardQrConfiguration) -> dict[str, Any]:
    return {
        "id": row.id,
        "config_key": row.config_key,
        "version": row.version,
        "config": row.config or {},
        "status": row.status,
        "published_at": row.published_at,
        "published_by": row.published_by,
        "created_at": row.created_at,
    }


@platform_level
async def list_qr_configs(session: AsyncSession) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(IdcardQrConfiguration).order_by(IdcardQrConfiguration.config_key, IdcardQrConfiguration.version.desc())
        )
    ).scalars().all()
    return [_qr_view(row) for row in rows]


@platform_level
async def active_qr_config(session: AsyncSession) -> dict[str, Any]:
    row = (
        await session.execute(
            select(IdcardQrConfiguration)
            .where(
                IdcardQrConfiguration.config_key == "DEFAULT",
                IdcardQrConfiguration.status == "PUBLISHED",
            )
            .order_by(IdcardQrConfiguration.version.desc())
        )
    ).scalars().first()
    if row is None:
        raise HTTPException(status_code=404, detail={"error_code": "QR_CONFIG_UNAVAILABLE"})
    return {"config": row.config or {}, "version": row.version}


@platform_level
async def unarchive_qr_config(
    session: AsyncSession, *, ctx: AuthContext, config_id: str, reason: str = ""
) -> dict[str, Any]:
    """Restore an archived QR config so it can be edited/published again.

    A published DEFAULT config cannot be archived, so an archived DEFAULT was a
    draft; published non-default configs return to PUBLISHED, drafts to DRAFT.
    """
    row = await session.get(IdcardQrConfiguration, config_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"error_code": "QR_CONFIG_NOT_FOUND"})
    if row.status != "ARCHIVED":
        raise HTTPException(status_code=409, detail={"error_code": "QR_CONFIG_NOT_ARCHIVED"})
    row.status = "PUBLISHED" if row.published_at is not None else "DRAFT"
    row.updated_at = datetime.now(UTC)
    await audit_service.record_audit(
        session, ctx=ctx, action="ID_CARD_QR_CONFIG_UNARCHIVED",
        target_type="idcard_qr_configuration", target_id=row.id,
        detail={"restored_status": row.status, "reason": reason},
    )
    await session.flush()
    return _qr_view(row)


@platform_level
async def create_qr_config(
    session: AsyncSession, *, ctx: AuthContext, payload: Any
) -> dict[str, Any]:
    latest = await session.scalar(
        select(func.max(IdcardQrConfiguration.version)).where(
            IdcardQrConfiguration.config_key == payload.config_key
        )
    )
    config = {
        "expiry_seconds": payload.expiry_seconds,
        "payload_type": payload.payload_type,
        "exposed_fields": payload.exposed_fields,
        "verification_url": payload.verification_url,
    }
    row = IdcardQrConfiguration(
        id=f"qrc_{uuid.uuid4().hex[:24]}",
        config_key=payload.config_key,
        version=int(latest or 0) + 1,
        config=config,
        status="DRAFT",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    session.add(row)
    await audit_service.record_audit(
        session, ctx=ctx, action="ID_CARD_QR_CONFIG_CREATED",
        target_type="idcard_qr_configuration", target_id=row.id, detail={"version": row.version, "reason": getattr(payload, "reason", "")},
    )
    await session.flush()
    return _qr_view(row)


@platform_level
async def publish_qr_config(
    session: AsyncSession, *, ctx: AuthContext, config_id: str, reason: str = ""
) -> dict[str, Any]:
    row = await session.get(IdcardQrConfiguration, config_id)
    if row is None or row.status != "DRAFT":
        raise HTTPException(status_code=409, detail={"error_code": "QR_CONFIG_NOT_DRAFT"})
    row.status = "PUBLISHED"
    row.published_at = datetime.now(UTC)
    row.published_by = ctx.user_id
    row.updated_at = datetime.now(UTC)
    await audit_service.record_audit(
        session, ctx=ctx, action="ID_CARD_QR_CONFIG_PUBLISHED",
        target_type="idcard_qr_configuration", target_id=row.id, detail={"version": row.version, "reason": reason},
    )
    await session.flush()
    return _qr_view(row)


@platform_level
async def archive_qr_config(
    session: AsyncSession, *, ctx: AuthContext, config_id: str, reason: str = ""
) -> dict[str, Any]:
    row = await session.get(IdcardQrConfiguration, config_id)
    if row is None or row.status == "ARCHIVED":
        raise HTTPException(status_code=404, detail={"error_code": "QR_CONFIG_NOT_FOUND"})
    if row.status == "PUBLISHED" and row.config_key == "DEFAULT":
        raise HTTPException(status_code=409, detail={"error_code": "ACTIVE_QR_CONFIG_CANNOT_ARCHIVE"})
    row.status = "ARCHIVED"
    row.updated_at = datetime.now(UTC)
    await audit_service.record_audit(
        session, ctx=ctx, action="ID_CARD_QR_CONFIG_ARCHIVED",
        target_type="idcard_qr_configuration", target_id=row.id,
    )
    await session.flush()
    return _qr_view(row)


def _preset_view(row: IdcardWorkflowPreset) -> dict[str, Any]:
    return {
        "id": row.id,
        "code": row.code,
        "name": row.name,
        "description": row.description,
        "version": row.version,
        "config": row.config or {},
        "status": row.status,
        "published_at": row.published_at,
        "published_by": row.published_by,
        "created_at": row.created_at,
    }


@platform_level
async def list_presets(session: AsyncSession) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(IdcardWorkflowPreset).order_by(IdcardWorkflowPreset.code, IdcardWorkflowPreset.version.desc())
        )
    ).scalars().all()
    return [_preset_view(row) for row in rows]


@platform_level
async def published_presets(session: AsyncSession) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            select(IdcardWorkflowPreset)
            .where(IdcardWorkflowPreset.status == "PUBLISHED")
            .order_by(IdcardWorkflowPreset.code, IdcardWorkflowPreset.version.desc())
        )
    ).scalars().all()
    return [_preset_view(row) for row in rows]


@platform_level
async def create_preset(
    session: AsyncSession, *, ctx: AuthContext, payload: Any
) -> dict[str, Any]:
    existing = await session.scalar(
        select(IdcardWorkflowPreset).where(IdcardWorkflowPreset.code == payload.code)
    )
    if existing is not None:
        raise HTTPException(status_code=409, detail={"error_code": "PRESET_CODE_EXISTS"})
    config = {
        "approval_required": payload.approval_required,
        "generate_before_issue": payload.generate_before_issue,
        # No approver identities or local policies: presets are optional starting points.
        "allowed_transitions": payload.allowed_transitions,
    }
    row = IdcardWorkflowPreset(
        id=f"wfp_{uuid.uuid4().hex[:24]}",
        code=payload.code,
        name=payload.name,
        description=payload.description,
        version=1,
        config=config,
        status="DRAFT",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    session.add(row)
    await audit_service.record_audit(
        session, ctx=ctx, action="ID_CARD_WORKFLOW_PRESET_CREATED",
        target_type="idcard_workflow_preset", target_id=row.id,
    )
    await session.flush()
    return _preset_view(row)


@platform_level
async def publish_preset(
    session: AsyncSession, *, ctx: AuthContext, preset_id: str, reason: str = ""
) -> dict[str, Any]:
    row = await session.get(IdcardWorkflowPreset, preset_id)
    if row is None or row.status != "DRAFT":
        raise HTTPException(status_code=409, detail={"error_code": "PRESET_NOT_DRAFT"})
    row.status = "PUBLISHED"
    row.published_at = datetime.now(UTC)
    row.published_by = ctx.user_id
    row.updated_at = datetime.now(UTC)
    await audit_service.record_audit(
        session, ctx=ctx, action="ID_CARD_WORKFLOW_PRESET_PUBLISHED",
        target_type="idcard_workflow_preset", target_id=row.id, detail={"version": row.version, "reason": reason},
    )
    await session.flush()
    return _preset_view(row)


@platform_level
async def archive_preset(
    session: AsyncSession, *, ctx: AuthContext, preset_id: str, reason: str = ""
) -> dict[str, Any]:
    row = await session.get(IdcardWorkflowPreset, preset_id)
    if row is None or row.status == "ARCHIVED":
        raise HTTPException(status_code=404, detail={"error_code": "PRESET_NOT_FOUND"})
    row.status = "ARCHIVED"
    row.updated_at = datetime.now(UTC)
    await audit_service.record_audit(
        session, ctx=ctx, action="ID_CARD_WORKFLOW_PRESET_ARCHIVED",
        target_type="idcard_workflow_preset", target_id=row.id,
    )
    await session.flush()
    return _preset_view(row)


@platform_level
async def unarchive_preset(
    session: AsyncSession, *, ctx: AuthContext, preset_id: str, reason: str = ""
) -> dict[str, Any]:
    """Restore an archived workflow preset.

    Previously published presets return to PUBLISHED (institutions can adopt
    them again); unpublished presets return to DRAFT.
    """
    row = await session.get(IdcardWorkflowPreset, preset_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"error_code": "PRESET_NOT_FOUND"})
    if row.status != "ARCHIVED":
        raise HTTPException(status_code=409, detail={"error_code": "PRESET_NOT_ARCHIVED"})
    row.status = "PUBLISHED" if row.published_at is not None else "DRAFT"
    row.updated_at = datetime.now(UTC)
    await audit_service.record_audit(
        session, ctx=ctx, action="ID_CARD_WORKFLOW_PRESET_UNARCHIVED",
        target_type="idcard_workflow_preset", target_id=row.id,
        detail={"restored_status": row.status, "reason": reason},
    )
    await session.flush()
    return _preset_view(row)


__all__ = [
    "active_qr_config", "archive_preset", "archive_qr_config", "create_preset",
    "create_qr_config", "list_features", "list_institution_features", "list_presets",
    "list_qr_configs", "publish_preset", "publish_qr_config", "published_presets",
    "set_institution_feature", "set_platform_feature", "unarchive_preset",
    "unarchive_qr_config",
]
