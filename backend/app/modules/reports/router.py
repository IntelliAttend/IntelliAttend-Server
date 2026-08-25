import logging

from fastapi import APIRouter, Depends, Query

from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.modules.reports.service import ReportsService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/faculty/reports", tags=["Faculty: Reports"])


@router.get("/overview")
async def get_overview(
    academic_year: str | None = Query(None),
    semester: str | None = Query(None),
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "faculty"],
            required_scopes=["reports:read"],
            min_clearance=1,
        )
    ),
):
    return await ReportsService.get_overview(ctx.uid, academic_year, semester)


@router.get("/course/{course_code}")
async def get_course_report(
    course_code: str,
    section_id: str | None = Query(None),
    academic_year: str | None = Query(None),
    semester: str | None = Query(None),
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "faculty"],
            required_scopes=["reports:read"],
            min_clearance=1,
        )
    ),
):
    return await ReportsService.get_course_report(ctx.uid, course_code, section_id)


@router.get("/students/at-risk")
async def get_at_risk_students(
    academic_year: str | None = Query(None),
    semester: str | None = Query(None),
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "faculty"],
            required_scopes=["reports:read"],
            min_clearance=1,
        )
    ),
):
    return await ReportsService.get_at_risk_students(ctx.uid, academic_year, semester)


@router.get("/students/top")
async def get_top_performers(
    academic_year: str | None = Query(None),
    semester: str | None = Query(None),
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "faculty"],
            required_scopes=["reports:read"],
            min_clearance=1,
        )
    ),
):
    return await ReportsService.get_top_performers(ctx.uid, academic_year, semester)


@router.get("/sessions")
async def get_session_history(
    limit: int = Query(30, le=100),
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "faculty"],
            required_scopes=["reports:read"],
            min_clearance=1,
        )
    ),
):
    return await ReportsService.get_session_history(ctx.uid, limit)


@router.get("/streak")
async def get_absent_streak(
    min_streak: int = Query(3, ge=2, le=10),
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["academic", "faculty"],
            required_scopes=["reports:read"],
            min_clearance=1,
        )
    ),
):
    return await ReportsService.get_absent_streak(ctx.uid, min_streak)
