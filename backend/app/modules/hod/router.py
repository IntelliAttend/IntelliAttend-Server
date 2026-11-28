"""HOD routes — scoped to department."""

from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.authorization import AuthContext, authorize
from app.core.rbac.permissions import Permission
from app.modules.dashboard.service import DashboardService
from app.modules.hod.service import HodService

router = APIRouter(prefix="/v1/hod", tags=["HOD"])


@router.get("/profile")
async def get_profile(ctx: AuthContext = Depends(authorize())):
    return await HodService.get_profile(ctx)


@router.get("/dashboard/stats")
async def get_stats(ctx: AuthContext = Depends(authorize())):
    return await HodService.get_stats(ctx)


@router.get("/dashboard/attendance-trends")
async def get_attendance_trends(
    days: int = Query(14, ge=7, le=90),
    ctx: AuthContext = Depends(authorize()),
):
    return await HodService.get_attendance_trends(ctx, days)


@router.get("/dashboard/day-view")
async def get_day_view(
    date: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
    ctx: AuthContext = Depends(authorize()),
):
    try:
        return await DashboardService.get_day_view(date, ctx)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/students")
async def get_students(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(authorize()),
):
    return await HodService.get_students(ctx, limit, offset)


@router.get("/faculty")
async def get_faculty(
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(authorize()),
):
    return await HodService.get_faculty(ctx, limit, offset)


@router.get("/allocations")
async def get_allocations(ctx: AuthContext = Depends(authorize())):
    return await HodService.get_allocations(ctx)


@router.get("/sessions")
async def get_sessions(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(authorize()),
):
    return await HodService.get_sessions(ctx, limit, offset)


@router.get("/sessions/active")
async def get_active_sessions(ctx: AuthContext = Depends(authorize())):
    return await HodService.get_active_sessions(ctx)


@router.get("/timetable")
async def get_timetable(
    week_start: str | None = Query(None),
    ctx: AuthContext = Depends(authorize()),
):
    return await HodService.get_timetable(ctx, week_start)
