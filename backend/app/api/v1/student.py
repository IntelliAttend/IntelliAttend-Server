import logging
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Security, status
from fastapi.security import HTTPBearer as HTTPAuthorizationBearer
from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.rbac.clearance import _verify_token
from app.models.user import User

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/student", tags=["Student Self-Service"])
_security = HTTPAuthorizationBearer()


async def _resolve_student(credentials: Security = Security(_security)):
    decoded = await _verify_token(credentials.credentials)
    uid = decoded.get("uid", "")
    if not uid:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    factory = get_session_factory()
    async with factory() as session:
        stmt = select(User).where(
            User.firebase_uid == uid,
            User.is_active.is_(True),
        )
        result = await session.execute(stmt)
        user = result.scalar_one_or_none()
        if not user or user.role != "student":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Student access required")

    return user


@router.get("/timetable")
async def student_timetable(
    week_start: str | None = None,
    current_user: User = Depends(_resolve_student),
):
    from app.models.enrollment import Enrollment, TimetableSlot

    if week_start:
        try:
            start = date.fromisoformat(week_start)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date format, use YYYY-MM-DD")
    else:
        today = date.today()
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
            select(Enrollment.section_id).where(
                Enrollment.student_id == current_user.id,
                Enrollment.status == "active",
            )
        )
        section_ids = list({row[0] for row in enrollments})
        if not section_ids:
            return []

        stmt = select(TimetableSlot).where(
            TimetableSlot.section_id.in_(section_ids),
            TimetableSlot.day_of_week.in_(day_numbers),
        ).order_by(TimetableSlot.day_of_week, TimetableSlot.start_time)

        result = await session.execute(stmt)
        slots = result.scalars().all()

    return [
        {
            "id": s.id,
            "course_code": s.course_code,
            "faculty_id": s.faculty_id,
            "section_id": s.section_id,
            "room_id": s.room_id,
            "day_of_week": s.day_of_week,
            "start_time": s.start_time.isoformat() if s.start_time else None,
            "end_time": s.end_time.isoformat() if s.end_time else None,
            "slot_type": s.slot_type,
        }
        for s in slots
    ]


@router.get("/attendance")
async def student_attendance(
    current_user: User = Depends(_resolve_student),
):
    from app.models.attendance_session import AttendanceSummary

    factory = get_session_factory()
    async with factory() as session:
        stmt = select(AttendanceSummary).where(
            AttendanceSummary.student_id == current_user.id,
        ).order_by(AttendanceSummary.course_code)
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
    current_user: User = Depends(_resolve_student),
):
    from app.models.attendance_session import AttendanceRecord, AttendanceSession

    factory = get_session_factory()
    async with factory() as session:
        conditions = [AttendanceRecord.student_id == current_user.id]
        if course_code:
            session_subq = select(AttendanceSession.id).where(
                AttendanceSession.course_code == course_code,
            )
            conditions.append(AttendanceRecord.session_id.in_(session_subq))

        stmt = (
            select(AttendanceRecord, AttendanceSession.course_code, AttendanceSession.section_id)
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
            "scanned_at": r.AttendanceRecord.scanned_at.isoformat() if r.AttendanceRecord.scanned_at else None,
        }
        for r in rows
    ]


@router.get("/profile")
async def student_profile(
    current_user: User = Depends(_resolve_student),
):
    from app.models.enrollment import Enrollment

    factory = get_session_factory()
    async with factory() as session:
        enrollments = await session.execute(
            select(Enrollment).where(
                Enrollment.student_id == current_user.id,
                Enrollment.status == "active",
            )
        )
        enrolled = enrollments.scalars().all()

    return {
        "id": current_user.id,
        "email": current_user.email,
        "name": current_user.name,
        "institution_id": current_user.institution_id,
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
