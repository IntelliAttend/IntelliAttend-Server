from fastapi import APIRouter, Depends

from app.core.authorization import AuthContext, authorize
from app.core.rbac.permissions import Permission
from app.modules.settings.service import SettingService

router = APIRouter(prefix="/v2/admin/settings", tags=["Admin: Settings"])


@router.get("")
async def get_settings(
    ctx: AuthContext = Depends(authorize()),
):
    return await SettingService.get_settings()


@router.put("")
async def update_settings(
    body: dict,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.CONFIG_UPDATE])),
):
    await SettingService.update_settings(body, ctx.uid)
    return {"message": "Settings updated"}
