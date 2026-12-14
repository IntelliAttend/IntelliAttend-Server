"""Configuration persistence for the identity-card module.

Overrides are stored in ``institution_modules.config`` for the ``id_cards``
module — a typed, tenant-scoped setting with a platform default. No free-form
blob and no per-school code.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy.entitlements import Module
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.models.institution_module import InstitutionModule
from app.modules.id_cards.config import IdCardConfig


async def get_config(session: AsyncSession, institution_id: str) -> IdCardConfig:
    from app.models.idcard_platform import IdcardInstitutionSettings

    institutional = await guard_fetch_or_none(session.get(IdcardInstitutionSettings, institution_id))
    if institutional is not None:
        overrides: dict = {
            "id_code_prefix": institutional.id_code_prefix,
            "enabled_audiences": tuple(institutional.enabled_audiences or ()),
        }
        return IdCardConfig.from_overrides(overrides)
    row = (
        await session.execute(
            select(InstitutionModule).where(
                InstitutionModule.institution_id == institution_id,
                InstitutionModule.module_code == Module.ID_CARDS.value,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return IdCardConfig()
    return IdCardConfig.from_overrides(row.config)


async def set_config(
    session: AsyncSession, institution_id: str, overrides: dict
) -> IdCardConfig:
    """Validate then persist overrides. Validation failure writes nothing."""
    validated = IdCardConfig.from_overrides(overrides)
    row = (
        await session.execute(
            select(InstitutionModule).where(
                InstitutionModule.institution_id == institution_id,
                InstitutionModule.module_code == Module.ID_CARDS.value,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = InstitutionModule(
            institution_id=institution_id,
            module_code=Module.ID_CARDS.value,
            enabled=True,
            config={},
        )
        session.add(row)
    row.config = validated.model_dump(mode="json")

    from app.models.idcard_platform import IdcardInstitutionSettings

    institutional = await guard_fetch_or_none(session.get(IdcardInstitutionSettings, institution_id))
    if institutional is None:
        institutional = IdcardInstitutionSettings(institution_id=institution_id)
        session.add(institutional)
    institutional.id_code_prefix = validated.id_code_prefix
    institutional.enabled_audiences = list(validated.enabled_audiences)
    await session.flush()
    return validated
