import logging

from fastapi import APIRouter, Depends, HTTPException, Query

from app.core.authorization import AuthContext, authorize
from app.modules.reports.attendance_report import (
    get_faculty_daily_summary,
    get_faculty_student_details,
    list_faculty_sections,
)
from app.modules.reports.service import ReportsService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/faculty/reports", tags=["Faculty: Reports"])


@router.get("/sections")
async def get_my_sections(
    ctx: AuthContext = Depends(authorize()),
):
    """Sections (with course code) the requesting faculty teaches — for the
    attendance-report screen's section picker."""
    return await list_faculty_sections(ctx.user_id)


@router.get("/daily-summary")
async def faculty_daily_summary(
    target_date: str = Query(..., description="Date (YYYY-MM-DD)"),
    student_filter: str = Query("active", description="active|detained|all"),
    ctx: AuthContext = Depends(authorize()),
):
    """Daily attendance summary restricted to the faculty's own sections."""
    try:
        return await get_faculty_daily_summary(ctx.user_id, target_date, student_filter)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/student-details")
async def faculty_student_details(
    section_id: str = Query(...),
    start_date: str = Query(...),
    end_date: str = Query(...),
    student_filter: str = Query("active", description="active|detained|all"),
    ctx: AuthContext = Depends(authorize()),
):
    """Per-student attendance details for one of the faculty's sections."""
    try:
        return await get_faculty_student_details(
            ctx.user_id, section_id, start_date, end_date, student_filter
        )
    except PermissionError:
        raise HTTPException(status_code=403, detail="Section not assigned to this faculty")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/overview")
async def get_overview(
    academic_year: str | None = Query(None),
    semester: str | None = Query(None),
    ctx: AuthContext = Depends(authorize()),
):
    return await ReportsService.get_overview(ctx.user_id, academic_year, semester)


@router.get("/course/{course_code}")
async def get_course_report(
    course_code: str,
    section_id: str | None = Query(None),
    academic_year: str | None = Query(None),
    semester: str | None = Query(None),
    ctx: AuthContext = Depends(authorize()),
):
    return await ReportsService.get_course_report(ctx.user_id, course_code, section_id)


@router.get("/students/at-risk")
async def get_at_risk_students(
    academic_year: str | None = Query(None),
    semester: str | None = Query(None),
    ctx: AuthContext = Depends(authorize()),
):
    return await ReportsService.get_at_risk_students(ctx.user_id, academic_year, semester)


@router.get("/students/top")
async def get_top_performers(
    academic_year: str | None = Query(None),
    semester: str | None = Query(None),
    ctx: AuthContext = Depends(authorize()),
):
    return await ReportsService.get_top_performers(ctx.user_id, academic_year, semester)


@router.get("/sessions")
async def get_session_history(
    limit: int = Query(30, le=100),
    ctx: AuthContext = Depends(authorize()),
):
    return await ReportsService.get_session_history(ctx.user_id, limit)


@router.get("/streak")
async def get_absent_streak(
    min_streak: int = Query(3, ge=2, le=10),
    ctx: AuthContext = Depends(authorize()),
):
    return await ReportsService.get_absent_streak(ctx.user_id, min_streak)
