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
from app.models.hostel import HostelAllocation, HostelRoom, HostelSeat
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
    attendance_category: str = Query("academic", description="academic|hostel"),
    hostel_id: str | None = Query(None),
    ctx: AuthContext = Depends(authorize()),
):
    """Get attendance summary for a specific date, section (or hostel room) by section."""
    try:
        d = date.fromisoformat(target_date)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format")

    is_hostel = attendance_category == "hostel"
    if is_hostel and not hostel_id:
        raise HTTPException(status_code=400, detail="hostel_id is required for hostel attendance")

    factory = get_session_factory()
    async with factory() as session:
        resource_ids = await request_scope(session, request, ctx)
        section_ids = await scoped_section_ids(session, ctx.institution_id, resource_ids)
        student_sets: dict[str, set[str]] = {}
        section_names: dict[str, str] = {}

        if is_hostel:
            rows = (
                await session.execute(
                    select(HostelAllocation, User, HostelSeat, HostelRoom)
                    .join(User, User.id == HostelAllocation.student_id)
                    .outerjoin(HostelSeat, HostelSeat.id == HostelAllocation.seat_id)
                    .outerjoin(HostelRoom, HostelRoom.id == HostelSeat.room_id)
                    .where(
                        HostelAllocation.institution_id == ctx.institution_id,
                        HostelAllocation.hostel_id == hostel_id,
                        HostelAllocation.status == "ACTIVE",
                    )
                )
            ).all()
            for allocation, user, seat, room in rows:
                if room is None:
                    continue
                student_sets.setdefault(room.id, set()).add(user.id)
                section_names[room.id] = room.room_number
        else:
            enrollment_status = (
                ["active"]
                if student_filter == "active"
                else (["dropped"] if student_filter == "detained" else ["active", "dropped"])
            )
            stmt = (
                scope_select(select(Enrollment.section_id, Enrollment.student_id), Enrollment)
                .where(Enrollment.status.in_(enrollment_status))
                .where(Enrollment.section_id.in_(section_ids) if section_ids else True)
                .distinct()
            )
            result = await session.execute(stmt)
            for row in result:
                student_sets.setdefault(row[0], set()).add(row[1])

        utc_start, utc_end = local_date_to_utc_range(d)
        session_stmt = scope_select(select(AttendanceSession), AttendanceSession).where(
            AttendanceSession.started_at >= utc_start,
            AttendanceSession.started_at < utc_end,
            or_(
                AttendanceSession.status == "CLOSED",
                AttendanceSession.submitted_at.isnot(None),
            ),
        )
        if not is_hostel and section_ids:
            session_stmt = session_stmt.where(AttendanceSession.section_id.in_(section_ids))
        if is_hostel:
            session_stmt = session_stmt.where(
                AttendanceSession.institution_id == ctx.institution_id,
                AttendanceSession.attendance_category == "hostel",
                AttendanceSession.hostel_id == hostel_id,
            )
        all_sessions = (await session.execute(session_stmt)).scalars().all()

        if not all_sessions:
            sections = []
            for section_id, students in sorted(student_sets.items()):
                total = len(students)
                if section_id in section_names:
                    name = section_names[section_id]
                else:
                    sec = guard_fetch_or_none(await session.get(Section, section_id))
                    name = sec.name if sec else section_id
                sections.append(
                    {
                        "section_id": section_id,
                        "section_name": name,
                        "total_students": len(students),
                        "present": 0,
                        "absent": 0,
                        "on_leave": 0,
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
                "total_on_leave": 0,
                "overall_percentage": 0.0,
                "sections": sections,
            }

        session_ids = [s.id for s in all_sessions]
        group_col = (
            AttendanceSession.hostel_room_id if is_hostel else AttendanceSession.section_id
        )
        records_stmt = (
            scope_select(
                select(
                    AttendanceRecord.student_id,
                    AttendanceRecord.status,
                    group_col.label("section_id"),
                ),
                AttendanceRecord,
            )
            .join(AttendanceSession, AttendanceRecord.session_id == AttendanceSession.id)
            .where(AttendanceRecord.session_id.in_(session_ids))
        )
        records = (await session.execute(records_stmt)).all()

        section_present: dict[str, set[str]] = {}
        section_on_leave: dict[str, set[str]] = {}
        for student_id, status, section_id in records:
            if student_id not in student_sets.get(section_id, set()):
                continue
            section_present.setdefault(section_id, set())
            section_on_leave.setdefault(section_id, set())
            if status == "present":
                section_present[section_id].add(student_id)
            elif status == "on_leave":
                section_on_leave[section_id].add(student_id)

        sections = []
        for section_id, students in sorted(student_sets.items()):
            if section_id in section_names:
                name = section_names[section_id]
            else:
                sec = guard_fetch_or_none(await session.get(Section, section_id))
                name = sec.name if sec else section_id
            total = len(students)
            present = len(section_present.get(section_id, set()))
            on_leave = len(section_on_leave.get(section_id, set()))
            sessions_count = sum(
                1
                for s in all_sessions
                if (s.hostel_room_id if is_hostel else s.section_id) == section_id
            )
            sections.append(
                {
                    "section_id": section_id,
                    "section_name": name,
                    "total_students": total,
                    "present": present,
                    "absent": max(0, total - present - on_leave),
                    "on_leave": on_leave,
                    "percentage": round((present / total) * 100, 1) if total > 0 else 0.0,
                    "sessions_count": sessions_count,
                    "recorded": True,
                }
            )

        recorded_sections = [s for s in sections if s.get("recorded", True)]
        total_students = sum(s["total_students"] for s in recorded_sections)
        total_present = sum(s["present"] for s in recorded_sections)
        total_on_leave = sum(s.get("on_leave", 0) for s in recorded_sections)
        return {
            "date": target_date,
            "student_filter": student_filter,
            "total_students": total_students,
            "total_present": total_present,
            "total_absent": max(0, total_students - total_present - total_on_leave),
            "total_on_leave": total_on_leave,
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
    attendance_category: str = Query("academic", description="academic|hostel"),
    hostel_id: str | None = Query(None),
    ctx: AuthContext = Depends(authorize()),
):
    """Get per-student attendance details for a section (or hostel room)."""
    try:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format")

    is_hostel = attendance_category == "hostel"
    if is_hostel and not hostel_id:
        raise HTTPException(status_code=400, detail="hostel_id is required for hostel attendance")

    factory = get_session_factory()
    async with factory() as session:
        students: list[dict[str, str]] = []
        seen: set[str] = set()
        if is_hostel:
            rows = (
                await session.execute(
                    select(User, HostelSeat)
                    .join(HostelAllocation, HostelAllocation.student_id == User.id)
                    .join(HostelSeat, HostelSeat.id == HostelAllocation.seat_id)
                    .where(
                        HostelAllocation.institution_id == ctx.institution_id,
                        HostelAllocation.hostel_id == hostel_id,
                        HostelAllocation.status == "ACTIVE",
                        HostelSeat.room_id == section_id,
                    )
                    .order_by(HostelSeat.seat_number)
                )
            ).all()
            for user, seat in rows:
                if user.id in seen:
                    continue
                seen.add(user.id)
                students.append(
                    {"user_id": user.id, "name": user.name or "", "roll": seat.seat_code or ""}
                )
        else:
            enrollment_status = (
                ["active"]
                if student_filter == "active"
                else (["dropped"] if student_filter == "detained" else ["active", "dropped"])
            )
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
            for user, profile in (await session.execute(student_stmt)).all():
                if user.id in seen:
                    continue
                seen.add(user.id)
                students.append(
                    {"user_id": user.id, "name": user.name or "", "roll": profile.roll_number or ""}
                )

        utc_range_start, _ = local_date_to_utc_range(start)
        _, utc_range_end = local_date_to_utc_range(end + timedelta(days=1))
        session_stmt = scope_select(select(AttendanceSession), AttendanceSession).where(
            AttendanceSession.started_at >= utc_range_start,
            AttendanceSession.started_at < utc_range_end,
            or_(
                AttendanceSession.status == "CLOSED",
                AttendanceSession.submitted_at.isnot(None),
            ),
        )
        if is_hostel:
            session_stmt = session_stmt.where(
                AttendanceSession.institution_id == ctx.institution_id,
                AttendanceSession.attendance_category == "hostel",
                AttendanceSession.hostel_id == hostel_id,
                AttendanceSession.hostel_room_id == section_id,
            )
        else:
            session_stmt = session_stmt.where(AttendanceSession.section_id == section_id)
        all_sessions = (
            await session.execute(session_stmt.order_by(AttendanceSession.started_at))
        ).scalars().all()

        session_ids = [s.id for s in all_sessions]
        record_map: dict[str, dict[str, str]] = {}
        records_result = None
        if session_ids:
            record_stmt = scope_select(select(AttendanceRecord), AttendanceRecord).where(
                AttendanceRecord.session_id.in_(session_ids)
            )
            records_result = await session.execute(record_stmt)
            for rec in records_result.scalars().all():
                s_obj = next((s for s in all_sessions if s.id == rec.session_id), None)
                if s_obj and s_obj.started_at:
                    dk = utc_to_local_date(s_obj.started_at).isoformat()
                    record_map.setdefault(rec.student_id, {})
                    if record_map[rec.student_id].get(dk) != "present":
                        record_map[rec.student_id][dk] = rec.status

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

        return {
            "section_id": section_id,
            "start_date": start_date,
            "end_date": end_date,
            "student_filter": student_filter,
            "dates": all_session_dates,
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
