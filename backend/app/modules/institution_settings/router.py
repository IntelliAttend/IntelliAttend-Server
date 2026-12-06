"""Tenant-scoped settings over the real institution_settings table.

Only registered keys are exposed. The old `/api/v2/admin/settings` stub writes
nothing; this router is the authoritative tenant configuration surface.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.settings import get_setting, set_setting

router = APIRouter(prefix="/api/v1/institution", tags=["Institution settings"])

# API name -> registered setting key. Arbitrary keys are deliberately refused.
ALLOWED = {
    "admission_number_prefix": "admission_number_prefix",
    "receipt_number_prefix": "receipt_number_prefix",
    "fiscal_year_start_month": "fiscal_year_start_month",
    "archetype": "tenant_archetype",
    "student_email_domain": "student_email_domain",
    "working_days": "working_days",
    "label_department": "label_department",
    "label_program": "label_program",
    "label_section": "label_section",
    "label_term": "label_term",
}


class SettingsUpdate(BaseModel):
    values: dict[str, object]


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
            }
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
        for api_key, value in body.values.items():
            try:
                await set_setting(
                    ALLOWED[api_key], value, session=session, actor_id=ctx.user_id
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail={"error_code": "INVALID_SETTING", "key": api_key, "message": str(exc)}) from exc
        return {
            "values": {
                api_key: await get_setting(key, session=session)
                for api_key, key in ALLOWED.items()
            }
        }
