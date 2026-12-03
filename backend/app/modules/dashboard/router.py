from fastapi import APIRouter, Depends, HTTPException, Query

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


@router.get("/day-view")
async def get_day_view(
    date: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
    ctx: AuthContext = Depends(authorize()),
):
    """Server-computed date view; the AdminPanel consumes it verbatim."""
    try:
        return await DashboardService.get_day_view(date, ctx)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
