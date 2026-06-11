from fastapi import APIRouter, Depends

from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.modules.dashboard.service import DashboardService

router = APIRouter(prefix="/v2/admin/dashboard", tags=["Admin: Dashboard"])


@router.get("/stats")
async def get_dashboard_stats(
    ctx: ClearanceContext = Depends(verify_clearance_axis(
        required_axis=["academic", "infra", "security"],
        required_scopes=["attendance:read"],
        min_clearance=1,
    )),
):
    return await DashboardService.get_stats()
