"""Tenant-scoped settings over the real institution_settings table.

Only registered keys are exposed. The old `/api/v2/admin/settings` stub writes
nothing; this router is the authoritative tenant configuration surface.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.settings import get_setting, set_setting
from app.models.tenant_handover import TenantHandover

router = APIRouter(prefix="/api/v1/institution", tags=["Institution settings"])

# API name -> registered setting key. Arbitrary keys are deliberately refused.
ALLOWED = {
    "admission_number_prefix": "admission_number_prefix",
    "application_number_prefix": "application_number_prefix",
    "receipt_number_prefix": "receipt_number_prefix",
    "certificate_number_prefix": "certificate_number_prefix",
    "fiscal_year_start_month": "fiscal_year_start_month",
    "archetype": "tenant_archetype",
    "tenant_archetype": "tenant_archetype",
    "student_email_domain": "student_email_domain",
    "working_days": "working_days",
    "label_department": "label_department",
    "label_program": "label_program",
    "label_section": "label_section",
    "label_term": "label_term",
    "admission_types": "admission_types",
    "admission_services": "admission_services",
    "capability_template": "capability_template",
    "numbering_scope": "numbering_scope",
    "academic_year_label": "academic_year_label",
    "tenant_exit_retention_days": "tenant_exit_retention_days",
}

# Locked after handover: statutory/policy facts need a platform v2 amendment.
LOCKED_AFTER_HANDOVER = frozenset({
    "fiscal_year_start_month", "admission_number_prefix",
    "receipt_number_prefix", "certificate_number_prefix",
})


class SettingsUpdate(BaseModel):
    values: dict[str, object]


async def locked_keys_for(session, institution_id: str) -> list[str]:
    """Keys the tenant may no longer change once credentials were handed over."""
    handed_over = (
        await session.execute(
            select(TenantHandover.id).where(
                TenantHandover.institution_id == institution_id
            )
        )
    ).scalar_one_or_none() is not None
    return sorted(LOCKED_AFTER_HANDOVER) if handed_over else []


@router.get("/settings")
async def get_institution_settings(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_VIEW])),
):
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    factory = get_session_factory()
    async with factory() as session:
        return {
            "values": {
                api_key: await get_setting(key, session=session)
                for api_key, key in ALLOWED.items()
            },
            "locked_keys": await locked_keys_for(session, ctx.institution_id),
        }


@router.put("/settings")
async def update_institution_settings(
    body: SettingsUpdate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    if not ctx.institution_id:
        raise HTTPException(status_code=403, detail={"error_code": "TENANT_MISMATCH"})
    unknown = set(body.values) - set(ALLOWED)
    if unknown:
        raise HTTPException(status_code=400, detail={"error_code": "UNKNOWN_SETTING", "keys": sorted(unknown)})
    factory = get_session_factory()
    async with factory() as session:
        handed_over = (
            await session.execute(
                select(TenantHandover.id).where(TenantHandover.institution_id == ctx.institution_id)
            )
        ).scalar_one_or_none() is not None
        if handed_over and set(body.values) & LOCKED_AFTER_HANDOVER:
            raise HTTPException(status_code=403, detail={"error_code": "SETTING_LOCKED"})
        for api_key, value in body.values.items():
            try:
                await set_setting(
                    ALLOWED[api_key], value, session=session, actor_id=ctx.user_id
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail={"error_code": "INVALID_SETTING", "key": api_key, "message": str(exc)}) from exc
        # set_setting only flushes; without this commit the handler's
        # session closes and every save silently rolls back.
        await session.commit()
        return {
            "values": {
                api_key: await get_setting(key, session=session)
                for api_key, key in ALLOWED.items()
            }
        }
