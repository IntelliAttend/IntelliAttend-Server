from fastapi import APIRouter, Depends

from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.modules.settings.service import SettingService

router = APIRouter(prefix="/v2/admin/settings", tags=["Admin: Settings"])


@router.get("")
async def get_settings(
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["infra", "academic"],
            required_scopes=["settings:read"],
            min_clearance=1,
        )
    ),
):
    return await SettingService.get_settings()


@router.put("")
async def update_settings(
    body: dict,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["infra"],
            required_scopes=["settings:write"],
            min_clearance=2,
        )
    ),
):
    await SettingService.update_settings(body, ctx.uid)
    return {"message": "Settings updated"}
