"""Platform feature availability enforcement.

A platform-disabled feature is rejected by the backend, not merely hidden in
the UI. Reads are never gated here: endpoints use this dependency only on
write operations so existing records remain readable when a feature is off.

RFID and QR are independent features — no dependency is declared between them.
"""

from __future__ import annotations
from app.core.tenancy.repository import guard_fetch_or_none, scope_select

from fastapi import Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session
from app.models.idcard_platform import (
    IdcardFeatureCatalog,
    IdcardInstitutionFeature,
    IdcardRfidSettings,
)


async def feature_enabled(
    session: AsyncSession, institution_id: str, feature_code: str
) -> bool:
    catalog = (
        await session.execute(
            select(IdcardFeatureCatalog).where(
                IdcardFeatureCatalog.feature_code == feature_code
            )
        )
    ).scalar_one_or_none()
    if catalog is None:
        return True  # pre-governance deployments keep working
    if not catalog.enabled:
        return False
    override = (
        await session.execute(
            select(IdcardInstitutionFeature).where(
                IdcardInstitutionFeature.institution_id == institution_id,
                IdcardInstitutionFeature.feature_code == feature_code,
            )
        )
    ).scalar_one_or_none()
    available = bool(override.enabled) if override is not None else True
    if feature_code == "rfid" and available:
        # Institution-level RFID switch is independent of QR and of other zones.
        local = await guard_fetch_or_none(session.get(IdcardRfidSettings, institution_id))
        available = bool(local.rfid_enabled) if local is not None else True
    return available


async def platform_feature_available(
    session: AsyncSession, institution_id: str, feature_code: str
) -> bool:
    """Platform/institution feature availability without the local RFID switch."""
    catalog = (
        await session.execute(
            select(IdcardFeatureCatalog).where(IdcardFeatureCatalog.feature_code == feature_code)
        )
    ).scalar_one_or_none()
    if catalog is None:
        return True
    if not catalog.enabled:
        return False
    override = (
        await session.execute(
            select(IdcardInstitutionFeature).where(
                IdcardInstitutionFeature.institution_id == institution_id,
                IdcardInstitutionFeature.feature_code == feature_code,
            )
        )
    ).scalar_one_or_none()
    return bool(override.enabled) if override is not None else True


async def ensure_feature(
    session: AsyncSession, institution_id: str, feature_code: str
) -> None:
    if not institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    if not await feature_enabled(session, institution_id, feature_code):
        raise HTTPException(
            status_code=403,
            detail={"error_code": "FEATURE_DISABLED", "feature": feature_code},
        )


def require_feature(feature_code: str):
    """Dependency for write endpoints belonging to one platform feature."""

    async def _guard(
        ctx: AuthContext = Depends(authorize()),
        session: AsyncSession = Depends(get_session),
    ) -> AuthContext:
        await ensure_feature(session, ctx.institution_id or "", feature_code)
        return ctx

    return _guard


async def tenant_feature_states(
    session: AsyncSession, institution_id: str
) -> list[dict[str, object]]:
    catalog_rows = (
        await session.execute(
            select(IdcardFeatureCatalog).order_by(IdcardFeatureCatalog.feature_code)
        )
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
            "name": row.name,
            "category": row.category,
            "enabled": bool(overrides.get(row.feature_code, True)) and row.enabled,
            "platform_enabled": row.enabled,
            "configurable": row.configurable,
        }
        for row in catalog_rows
    ]


__all__ = [
    "ensure_feature",
    "platform_feature_available",
    "feature_enabled",
    "require_feature",
    "tenant_feature_states",
]
