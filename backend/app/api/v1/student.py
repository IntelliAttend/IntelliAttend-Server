import logging
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from app.core import time as time_mod
from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/student", tags=["Student Self-Service"])


async def _resolve_student(ctx: AuthContext = Depends(authorize())) -> AuthContext:
    """Enforce student-only access."""
    if ctx.role != "student":
        raise HTTPException(status_code=403, detail="Student access required")
    return ctx


@router.get("/timetable")
async def student_timetable(
    week_start: str | None = None,
    ctx: AuthContext = Depends(_resolve_student),
):
    from app.models.department import Course
    from app.models.enrollment import Enrollment, TimetableSlot

    if week_start:
        try:
            start = date.fromisoformat(week_start)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date format, use YYYY-MM-DD")
    else:
        today = time_mod.today()
        start = today - timedelta(days=today.weekday())

    end = start + timedelta(days=6)
    day_numbers = []
    d = start
    while d <= end:
        day_numbers.append(d.isoweekday())
        d += timedelta(days=1)

    factory = get_session_factory()
    async with factory() as session:
        enrollments = await session.execute(
            scope_select(select(Enrollment.section_id), Enrollment).where(
                Enrollment.student_id == ctx.user_id,
                Enrollment.status == "active",
            )
        )
        section_ids = list({row[0] for row in enrollments})
        if not section_ids:
            return []

        stmt = (
            scope_select(select(TimetableSlot, Course.name), TimetableSlot)
            .outerjoin(Course, TimetableSlot.course_code == Course.code)
            .where(
                TimetableSlot.section_id.in_(section_ids),
                TimetableSlot.day_of_week.in_(day_numbers),
            )
            .order_by(TimetableSlot.day_of_week, TimetableSlot.start_time)
        )

        result = await session.execute(stmt)
        rows = result.all()

    return [
        {
            "id": s.id,
            "course_code": s.course_code,
            "subject_name": course_name or s.course_code,
            "faculty_id": s.faculty_id,
            "section_id": s.section_id,
            "room_id": s.room_id,
            "day_of_week": s.day_of_week,
            "start_time": s.start_time.isoformat() if s.start_time else None,
            "end_time": s.end_time.isoformat() if s.end_time else None,
            "slot_type": s.slot_type,
        }
        for s, course_name in rows
    ]


@router.get("/attendance")
async def student_attendance(
    ctx: AuthContext = Depends(_resolve_student),
):
    from app.models.attendance_session import AttendanceSummary

    factory = get_session_factory()
    async with factory() as session:
        stmt = (
            scope_select(select(AttendanceSummary), AttendanceSummary)
            .where(
                AttendanceSummary.student_id == ctx.user_id,
            )
            .order_by(AttendanceSummary.course_code)
        )
        result = await session.execute(stmt)
        summaries = result.scalars().all()

    return [
        {
            "course_code": s.course_code,
            "section_id": s.section_id,
            "total_sessions": s.total_sessions,
            "attended_sessions": s.attended_sessions,
            "attendance_percentage": s.attendance_percentage,
            "academic_year": s.academic_year,
            "semester": s.semester,
        }
        for s in summaries
    ]


@router.get("/attendance/detail")
async def student_attendance_detail(
    course_code: str | None = None,
    limit: int = 100,
    ctx: AuthContext = Depends(_resolve_student),
):
    from app.models.attendance_session import AttendanceRecord, AttendanceSession

    factory = get_session_factory()
    async with factory() as session:
        conditions = [AttendanceRecord.student_id == ctx.user_id]
        if course_code:
            session_subq = scope_select(select(AttendanceSession.id), AttendanceSession).where(
                AttendanceSession.course_code == course_code,
            )
            conditions.append(AttendanceRecord.session_id.in_(session_subq))

        stmt = (
            scope_select(select(AttendanceRecord, AttendanceSession.course_code, AttendanceSession.section_id), AttendanceRecord)
            .join(AttendanceSession, AttendanceRecord.session_id == AttendanceSession.id)
            .where(*conditions)
            .order_by(AttendanceRecord.scanned_at.desc())
            .limit(limit)
        )
        result = await session.execute(stmt)
        rows = result.all()

    return [
        {
            "session_id": r.AttendanceRecord.session_id,
            "course_code": r.course_code,
            "section_id": r.section_id,
            "status": r.AttendanceRecord.status,
            "scanned_at": r.AttendanceRecord.scanned_at.isoformat()
            if r.AttendanceRecord.scanned_at
            else None,
        }
        for r in rows
    ]


@router.get("/profile")
async def student_profile(
    ctx: AuthContext = Depends(_resolve_student),
):
    from app.models.enrollment import Enrollment

    factory = get_session_factory()
    async with factory() as session:
        enrollments = await session.execute(
            scope_select(select(Enrollment), Enrollment).where(
                Enrollment.student_id == ctx.user_id,
                Enrollment.status == "active",
            )
        )
        enrolled = enrollments.scalars().all()

    return {
        "id": ctx.user_id,
        "email": ctx.email,
        "name": ctx.name,
        "institution_id": ctx.institution_id,
        "enrollments": [
            {
                "course_code": e.course_code,
                "section_id": e.section_id,
                "academic_year": e.academic_year,
                "semester": e.semester,
            }
            for e in enrolled
        ],
    }


@router.get("/hydrate")
async def hydrate_student_device(
    ctx: AuthContext = Depends(_resolve_student),
):
    import hashlib
    from datetime import date, timedelta

    from app.models.department import Course
    from app.models.enrollment import Enrollment, TimetableSlot
    from app.models.student_profile import StudentProfile

    factory = get_session_factory()

    async with factory() as session:
        profile_stmt = scope_select(select(StudentProfile), StudentProfile).where(
            StudentProfile.user_id == ctx.user_id,
        )
        profile_result = await session.execute(profile_stmt)
        student_profile = profile_result.scalar_one_or_none()

        section_id = student_profile.section_id if student_profile else None
        department_id = student_profile.department_id if student_profile else None
        roll_number = student_profile.roll_number if student_profile else ctx.user_id

        department_name = "N/A"
        if department_id:
            from app.models.department import Department

            dept_result = await session.execute(
                scope_select(select(Department), Department).where(Department.id == department_id)
            )
            dept = dept_result.scalar_one_or_none()
            if dept:
                department_name = dept.name

        timetable_data = []
        if section_id:
            today = time_mod.today()
            day_of_week = today.isoweekday()
            slots_stmt = (
                scope_select(select(TimetableSlot, Course.name), TimetableSlot)
                .outerjoin(Course, TimetableSlot.course_code == Course.code)
                .where(
                    TimetableSlot.section_id == section_id,
                    TimetableSlot.day_of_week == day_of_week,
                )
                .order_by(TimetableSlot.start_time)
            )
            result = await session.execute(slots_stmt)
            rows = result.all()
            for s, course_name in rows:
                timetable_data.append(
                    {
                        "slot_id": str(s.id),
                        "course_code": s.course_code,
                        "subject_name": course_name or s.course_code,
                        "faculty_id": s.faculty_id,
                        "room_id": s.room_id or "",
                        "start_time": s.start_time.isoformat() if s.start_time else "",
                        "end_time": s.end_time.isoformat() if s.end_time else "",
                        "slot_type": s.slot_type,
                        "day_of_week": s.day_of_week,
                    }
                )

        from app.models.attendance_session import AttendanceSummary

        metrics_stmt = scope_select(select(AttendanceSummary), AttendanceSummary).where(
            AttendanceSummary.student_id == ctx.user_id,
        )
        metrics_result = await session.execute(metrics_stmt)
        summaries = metrics_result.scalars().all()

    total_sessions = sum(s.total_sessions for s in summaries)
    attended_sessions = sum(s.attended_sessions for s in summaries)
    attendance_pct = (
        round((attended_sessions / total_sessions * 100), 1) if total_sessions > 0 else 0.0
    )

    personal_metrics = {
        "name": ctx.name,
        "email": ctx.email,
        "roll_number": roll_number,
        "section_id": section_id,
        "department": department_name,
        "department_id": department_id,
        "profile_image": f"https://api.dicebear.com/7.x/identicon/svg?seed={ctx.email}",
        "total_sessions": total_sessions,
        "attended_sessions": attended_sessions,
        "attendance_percentage": attendance_pct,
    }

    manifest_input = f"{ctx.user_id}:{section_id}:{len(timetable_data)}"
    manifest_hash = hashlib.sha256(manifest_input.encode()).hexdigest()[:16]

    # Fetch slot definitions
    from app.services.academic.slot_definition_service import SlotDefinitionService

    slot_definitions = await SlotDefinitionService.get_definitions(ctx.institution_id)

    return {
        "manifest_hash": manifest_hash,
        "section_id": section_id,
        "timetable_slots": timetable_data,
        "slot_definitions": slot_definitions or {"slots": [], "settings": {}},
        "personal_metrics": personal_metrics,
        "section_info": {
            "section_id": section_id,
            "total_timetable_slots": len(timetable_data),
        },
    }


@router.get("/device/compromised")
async def device_compromised_status(
    ctx: AuthContext = Depends(_resolve_student),
):
    return {"compromised": False}


@router.post("/device/compromised")
async def report_device_compromised(
    ctx: AuthContext = Depends(_resolve_student),
):
    logger.warning("Device compromised report from student %s", ctx.user_id)
    return {"status": "reported", "message": "Device flagged for admin review"}


@router.get("/enrollment/challenge")
async def get_enrollment_challenge():
    # ATTENDANCE-011: removed the stateless random "challenge" that was never
    # verified. No device-enrollment proof exists in this build.
    raise HTTPException(status_code=501, detail="Device enrollment challenge is not implemented")


@router.post("/enrollment")
async def enrollment_contract(
    ctx: AuthContext = Depends(_resolve_student),
):
    # Removed the fake "enrolled" + key_id response that deceived clients into
    # treating an unstored, unverified value as proof of enrollment.
    raise HTTPException(status_code=501, detail="Device enrollment is not implemented")


@router.get("/nonce")
async def get_nonce(
    ctx: AuthContext = Depends(_resolve_student),
):
    raise HTTPException(status_code=501, detail="Enrollment nonce is not implemented")
