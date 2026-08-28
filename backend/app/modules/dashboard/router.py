from fastapi import APIRouter, Depends, Query

from app.core.authorization import AuthContext, authorize
from app.modules.dashboard.service import DashboardService

router = APIRouter(prefix="/v2/admin/dashboard", tags=["Admin: Dashboard"])


@router.get("/stats")
async def get_dashboard_stats(
    ctx: AuthContext = Depends(authorize()),
):
    return await DashboardService.get_stats()


@router.get("/attendance-trends")
async def get_attendance_trends(
    days: int = Query(30, ge=7, le=365),
    ctx: AuthContext = Depends(authorize()),
):
    return await DashboardService.get_attendance_trends(days)
