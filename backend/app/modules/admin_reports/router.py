"""
Admin Reports Router — Attendance Reports & Excel Export
"""

import logging
from datetime import date, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import case, func, or_, select

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.core.tenancy.scoped import request_scope, scoped_section_ids
from app.models.attendance_session import AttendanceRecord, AttendanceSession
from app.models.department import Section
from app.models.enrollment import Enrollment
from app.models.student_profile import StudentProfile
from app.models.user import User
from app.modules.admin_reports.date_utils import local_date_to_utc_range, utc_to_local_date
from app.services.academic.attendance_export_service import (
    generate_attendance_excel,
    list_sections_for_export,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v2/admin/reports", tags=["Admin: Reports"])


@router.get("/sections")
async def get_available_sections(
    request: Request,
    year: str | None = Query(None, description="Filter by academic year"),
    ctx: AuthContext = Depends(authorize()),
):
    factory = get_session_factory()
    async with factory() as session:
        resource_ids = await request_scope(session, request, ctx)
        section_ids = await scoped_section_ids(session, ctx.institution_id, resource_ids)
    return await list_sections_for_export(year, section_ids=section_ids)


@router.get("/daily-summary")
async def get_daily_summary(
    request: Request,
    target_date: str = Query(..., description="Date (YYYY-MM-DD)"),
    student_filter: str = Query("active", description="active|detained|all"),
    ctx: AuthContext = Depends(authorize()),
):
    """Get attendance summary for a specific date, section by section."""
    try:
        d = date.fromisoformat(target_date)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format")

    factory = get_session_factory()
    async with factory() as session:
        resource_ids = await request_scope(session, request, ctx)
        section_ids = await scoped_section_ids(session, ctx.institution_id, resource_ids)
        # Get all sections with enrollments
        enrollment_status = (
            ["active"]
            if student_filter == "active"
            else (["dropped"] if student_filter == "detained" else ["active", "dropped"])
        )

        # Get students per section based on filter
        student_sets: dict[str, set[str]] = {}
        # ADMIN-003: the daily summary must use the same "active person"
        # definition as student-details and the people surfaces, not raw
        # enrollment rows (which include inactive/deleted accounts).
        stmt = (
            scope_select(select(Enrollment.section_id, Enrollment.student_id), Enrollment)
            .join(User, User.id == Enrollment.student_id)
            .join(StudentProfile, StudentProfile.user_id == Enrollment.student_id)
            .where(Enrollment.status.in_(enrollment_status))
            .where(User.is_active.is_(True))  # noqa: E712
            .where(User.deleted_at.is_(None))
            .where(StudentProfile.deleted_at.is_(None))
            .where(Enrollment.section_id.in_(section_ids) if section_ids else True)
            .distinct()
        )
        result = await session.execute(stmt)
        for row in result:
            student_sets.setdefault(row[0], set()).add(row[1])

        # Get attendance for the date — accept any session that was either
        # formally CLOSED or had attendance submitted (submitted_at set).
        # The submitted_at check ensures attendance data is never silently
        # dropped just because the session wasn't formally ended.
        # Convert user-selected local date to UTC boundaries for accurate matching.
        utc_start, utc_end = local_date_to_utc_range(d)
        session_stmt = scope_select(select(AttendanceSession), AttendanceSession).where(
            AttendanceSession.started_at >= utc_start,
            AttendanceSession.started_at < utc_end,
            or_(
                AttendanceSession.status == "CLOSED",
                AttendanceSession.submitted_at.isnot(None),
            ),
            AttendanceSession.section_id.in_(section_ids) if section_ids else True,
        )
        sessions_result = await session.execute(session_stmt)
        all_sessions = sessions_result.scalars().all()

        if not all_sessions:
            # No attendance sessions for this date — mark as not recorded
            # rather than defaulting to all absent.
            sections: list[dict[str, Any]] = []
            for section_id, students in sorted(student_sets.items()):
                total = len(students)
                sec = guard_fetch_or_none(await session.get(Section, section_id))
                sections.append(
                    {
                        "section_id": section_id,
                        "section_name": sec.name if sec else section_id,
                        "total_students": total,
                        "present": 0,
                        "absent": 0,
                        "percentage": 0.0,
                        "sessions_count": 0,
                        "recorded": False,
                    }
                )
            return {
                "date": target_date,
                "student_filter": student_filter,
                "total_students": sum(s["total_students"] for s in sections),
                "total_present": 0,
                "total_absent": sum(s["total_students"] for s in sections),
                "overall_percentage": 0.0,
                "sections": sections,
            }

        # Get all records for these sessions
        session_ids = [s.id for s in all_sessions]
        records_stmt = (
            scope_select(select(
                AttendanceRecord.student_id, AttendanceRecord.status, AttendanceSession.section_id
            ), AttendanceRecord)
            .join(AttendanceSession, AttendanceRecord.session_id == AttendanceSession.id)
            .where(AttendanceRecord.session_id.in_(session_ids))
        )
        records_result = await session.execute(records_stmt)
        records = records_result.all()

        # Build per-section present set
        section_present: dict[str, set[str]] = {}
        for student_id, status, section_id in records:
            if student_id not in student_sets.get(section_id, set()):
                continue  # Skip students not in filter
            section_present.setdefault(section_id, set())
            if status == "present":
                section_present[section_id].add(student_id)

        # Build response
        sections = []
        for section_id, students in sorted(student_sets.items()):
            total = len(students)
            present = len(section_present.get(section_id, set()))
            sec = guard_fetch_or_none(await session.get(Section, section_id))
            sections.append(
                {
                    "section_id": section_id,
                    "section_name": sec.name if sec else section_id,
                    "total_students": total,
                    "present": present,
                    "absent": total - present,
                    "percentage": round((present / total) * 100, 1) if total > 0 else 0.0,
                    "sessions_count": len([s for s in all_sessions if s.section_id == section_id]),
                    "recorded": True,
                }
            )

        # Only count sections where attendance was actually recorded
        recorded_sections = [s for s in sections if s.get("recorded", True)]
        total_students = sum(s["total_students"] for s in recorded_sections)
        total_present = sum(s["present"] for s in recorded_sections)

        return {
            "date": target_date,
            "student_filter": student_filter,
            "total_students": total_students,
            "total_present": total_present,
            "total_absent": total_students - total_present,
            "overall_percentage": round((total_present / total_students) * 100, 1)
            if total_students > 0
            else 0.0,
            "sections": sections,
        }


@router.get("/student-details")
async def get_student_details(
    section_id: str = Query(...),
    start_date: str = Query(...),
    end_date: str = Query(...),
    student_filter: str = Query("active", description="active|detained|all"),
    ctx: AuthContext = Depends(authorize()),
):
    """Get per-student attendance details for a section within a date range."""
    try:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format")

    factory = get_session_factory()
    async with factory() as session:
        enrollment_status = (
            ["active"]
            if student_filter == "active"
            else (["dropped"] if student_filter == "detained" else ["active", "dropped"])
        )

        # Get students
        student_stmt = (
            scope_select(select(User, StudentProfile), User)
            .join(StudentProfile, User.id == StudentProfile.user_id)
            .join(Enrollment, Enrollment.student_id == User.id)
            .where(
                Enrollment.section_id == section_id,
                Enrollment.status.in_(enrollment_status),
                User.is_active == True,
                StudentProfile.deleted_at.is_(None),
            )
            .distinct()
            .order_by(StudentProfile.roll_number)
        )
        result = await session.execute(student_stmt)
        students = []
        seen = set()
        for user, profile in result:
            if user.id not in seen:
                seen.add(user.id)
                students.append(
                    {"user_id": user.id, "name": user.name or "", "roll": profile.roll_number or ""}
                )

        # Get sessions in date range — accept submitted or CLOSED
        # Convert user-selected local dates to UTC boundaries
        utc_range_start, _ = local_date_to_utc_range(start)
        _, utc_range_end = local_date_to_utc_range(end + timedelta(days=1))
        session_stmt = (
            scope_select(select(AttendanceSession), AttendanceSession)
            .where(
                AttendanceSession.section_id == section_id,
                AttendanceSession.started_at >= utc_range_start,
                AttendanceSession.started_at < utc_range_end,
                or_(
                    AttendanceSession.status == "CLOSED",
                    AttendanceSession.submitted_at.isnot(None),
                ),
            )
            .order_by(AttendanceSession.started_at)
        )
        sessions_result = await session.execute(session_stmt)
        all_sessions = sessions_result.scalars().all()

        # Get all records — key by local date, not UTC date
        session_ids = [s.id for s in all_sessions]
        record_map: dict[str, dict[str, str]] = {}  # student_id -> {local_date_str: status}
        if session_ids:
            record_stmt = scope_select(select(AttendanceRecord), AttendanceRecord).where(
                AttendanceRecord.session_id.in_(session_ids)
            )
            records_result = await session.execute(record_stmt)
            for rec in records_result.scalars().all():
                s_obj = next((s for s in all_sessions if s.id == rec.session_id), None)
                if s_obj and s_obj.started_at:
                    local_d = utc_to_local_date(s_obj.started_at)
                    dk = local_d.isoformat()
                    record_map.setdefault(rec.student_id, {})
                    if record_map[rec.student_id].get(dk) != "present":
                        record_map[rec.student_id][dk] = rec.status

        # Build per-student details — use local dates for consistency.
        # Students without an explicit mark on a session date are recorded as
        # "absent" (mirrors the daily-summary aggregation), so the dossier grid
        # shows P/A for every student on every session date and "-" only on days
        # with no session at all.
        all_session_dates = sorted(
            set(
                utc_to_local_date(sess.started_at).isoformat()
                for sess in all_sessions
                if sess.started_at
            )
        )
        student_details = []
        for s in students:
            att = record_map.get(s["user_id"], {})
            for dk in all_session_dates:
                att.setdefault(dk, "absent")
            total_days = len(all_session_dates)
            present_days = sum(1 for v in att.values() if v == "present")
            student_details.append(
                {
                    "roll": s["roll"],
                    "name": s["name"],
                    "present_days": present_days,
                    "total_days": total_days,
                    "percentage": round((present_days / total_days) * 100, 1)
                    if total_days > 0
                    else 0.0,
                    "daily": att,
                }
            )

        # Get dates list — use local dates
        dates = all_session_dates

        return {
            "section_id": section_id,
            "start_date": start_date,
            "end_date": end_date,
            "student_filter": student_filter,
            "dates": dates,
            "students": student_details,
        }


@router.get("/attendance-export")
async def export_attendance(
    section_ids: str = Query(..., description="Comma-separated section IDs"),
    start_date: str = Query(..., description="Start date (YYYY-MM-DD)"),
    end_date: str = Query(..., description="End date (YYYY-MM-DD)"),
    student_filter: str = Query("active", description="active|detained|all"),
    ctx: AuthContext = Depends(authorize()),
):
    """Generate and download attendance Excel."""
    try:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format")

    if start > end:
        raise HTTPException(status_code=400, detail="start_date must be before end_date")

    ids = [s.strip() for s in section_ids.split(",") if s.strip()]
    if not ids:
        raise HTTPException(status_code=400, detail="At least one section_id is required")

    try:
        excel_bytes = await generate_attendance_excel(
            ids, start, end, student_filter, institution_id=ctx.institution_id
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        logger.exception("Failed to generate attendance export")
        raise HTTPException(status_code=500, detail="Failed to generate attendance report")

    filename = (
        f"attendance_{len(ids)}_sections_{start_date}_{end_date}.xlsx"
        if len(ids) > 1
        else f"attendance_{ids[0]}_{start_date}_{end_date}.xlsx"
    )

    return StreamingResponse(
        iter([excel_bytes]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
