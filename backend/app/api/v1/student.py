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
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Student access required"
            )

    return user


@router.get("/timetable")
async def student_timetable(
    week_start: str | None = None,
    current_user: User = Depends(_resolve_student),
):
    from app.models.department import Course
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

        stmt = (
            select(TimetableSlot, Course.name)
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
    current_user: User = Depends(_resolve_student),
):
    from app.models.attendance_session import AttendanceSummary

    factory = get_session_factory()
    async with factory() as session:
        stmt = (
            select(AttendanceSummary)
            .where(
                AttendanceSummary.student_id == current_user.id,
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
            "scanned_at": r.AttendanceRecord.scanned_at.isoformat()
            if r.AttendanceRecord.scanned_at
            else None,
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


@router.get("/hydrate")
async def hydrate_student_device(
    current_user: User = Depends(_resolve_student),
):
    import hashlib
    from datetime import date, timedelta

    from app.models.department import Course
    from app.models.enrollment import Enrollment, TimetableSlot
    from app.models.student_profile import StudentProfile

    factory = get_session_factory()

    async with factory() as session:
        profile_stmt = select(StudentProfile).where(
            StudentProfile.user_id == current_user.id,
        )
        profile_result = await session.execute(profile_stmt)
        student_profile = profile_result.scalar_one_or_none()

        section_id = student_profile.section_id if student_profile else None
        department_id = student_profile.department_id if student_profile else None
        roll_number = student_profile.roll_number if student_profile else current_user.id

        department_name = "N/A"
        if department_id:
            from app.models.department import Department

            dept_result = await session.execute(
                select(Department).where(Department.id == department_id)
            )
            dept = dept_result.scalar_one_or_none()
            if dept:
                department_name = dept.name

        timetable_data = []
        if section_id:
            today = date.today()
            day_of_week = today.isoweekday()
            slots_stmt = (
                select(TimetableSlot, Course.name)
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

        metrics_stmt = select(AttendanceSummary).where(
            AttendanceSummary.student_id == current_user.id,
        )
        metrics_result = await session.execute(metrics_stmt)
        summaries = metrics_result.scalars().all()

    total_sessions = sum(s.total_sessions for s in summaries)
    attended_sessions = sum(s.attended_sessions for s in summaries)
    attendance_pct = (
        round((attended_sessions / total_sessions * 100), 1) if total_sessions > 0 else 0.0
    )

    personal_metrics = {
        "name": current_user.name,
        "email": current_user.email,
        "roll_number": roll_number,
        "section_id": section_id,
        "department": department_name,
        "department_id": department_id,
        "profile_image": f"https://api.dicebear.com/7.x/identicon/svg?seed={current_user.email}",
        "total_sessions": total_sessions,
        "attended_sessions": attended_sessions,
        "attendance_percentage": attendance_pct,
    }

    manifest_input = f"{current_user.id}:{section_id}:{len(timetable_data)}"
    manifest_hash = hashlib.sha256(manifest_input.encode()).hexdigest()[:16]

    # Fetch slot definitions
    from app.services.academic.slot_definition_service import SlotDefinitionService
    slot_definitions = await SlotDefinitionService.get_definitions(
        current_user.institution_id
    )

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
    current_user: User = Depends(_resolve_student),
):
    return {"compromised": False}


@router.post("/device/compromised")
async def report_device_compromised(
    current_user: User = Depends(_resolve_student),
):
    logger.warning("Device compromised report from student %s", current_user.id)
    return {"status": "reported", "message": "Device flagged for admin review"}


@router.get("/enrollment/challenge")
async def get_enrollment_challenge():
    import secrets

    return {"challenge": secrets.token_hex(32)}


@router.post("/enrollment")
async def enrollment_contract(
    current_user: User = Depends(_resolve_student),
):
    import time

    return {
        "status": "enrolled",
        "key_id": f"key-{current_user.id[:8]}",
        "message": "Enrollment acknowledged",
        "enrolled_at": int(time.time() * 1000),
    }


@router.get("/nonce")
async def get_nonce(
    current_user: User = Depends(_resolve_student),
):
    import secrets

    return {"nonce": secrets.token_hex(16)}
