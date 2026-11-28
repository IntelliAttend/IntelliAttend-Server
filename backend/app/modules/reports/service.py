import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, case, func, select

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.attendance_session import AttendanceRecord, AttendanceSession
from app.models.department import Course
from app.models.enrollment import Enrollment, TimetableSlot
from app.models.student_profile import StudentProfile
from app.models.user import User

logger = logging.getLogger(__name__)


async def _student_directory(session, student_ids: list[str]) -> dict[str, dict[str, str | None]]:
    """Fetch display info for a batch of students in one query."""
    if not student_ids:
        return {}
    rows = (
        await session.execute(
            scope_select(select(User.id, User.name, StudentProfile.roll_number, User.email), User)
            .outerjoin(StudentProfile, StudentProfile.user_id == User.id)
            .where(User.id.in_(set(student_ids)))
        )
    ).all()
    return {
        uid: {"name": name, "roll_number": roll, "email": email} for uid, name, roll, email in rows
    }


async def _dominant_course(session, faculty_id: str, student_ids: list[str]) -> dict[str, str]:
    """Most frequent course (by record count) each student appears in for this faculty."""
    if not student_ids:
        return {}
    rows = (
        await session.execute(
            scope_select(select(
                AttendanceRecord.student_id,
                AttendanceSession.course_code,
                func.count(AttendanceRecord.id).label("n"),
            ), AttendanceRecord)
            .join(AttendanceSession, AttendanceSession.id == AttendanceRecord.session_id)
            .where(
                AttendanceSession.faculty_id == faculty_id,
                AttendanceRecord.student_id.in_(set(student_ids)),
            )
            .group_by(AttendanceRecord.student_id, AttendanceSession.course_code)
        )
    ).all()
    best: dict[str, tuple[int, str]] = {}
    for sid, code, n in rows:
        if sid not in best or n > best[sid][0]:
            best[sid] = (n, code)
    return {sid: code for sid, (_, code) in best.items()}


class ReportsService:
    @staticmethod
    async def get_overview(
        faculty_id: str,
        academic_year: str | None = None,
        semester: str | None = None,
    ) -> dict[str, Any]:
        """Aggregate stats across all courses taught by this faculty.

        Optionally scoped by academic_year + semester.
        """
        factory = get_session_factory()
        async with factory() as session:
            filters = [AttendanceSession.faculty_id == faculty_id]
            if academic_year:
                filters.append(AttendanceSession.academic_year == academic_year)
            if semester:
                filters.append(AttendanceSession.semester == semester)

            # Get all sessions conducted by this faculty
            sessions_result = await session.execute(
                scope_select(select(
                    AttendanceSession.course_code,
                    func.count(AttendanceSession.id).label("session_count"),
                    func.avg(
                        case(
                            (AttendanceRecord.status == "present", 1),
                            else_=0,
                        )
                    ).label("avg_attendance"),
                ), AttendanceSession)
                .join(AttendanceRecord, AttendanceRecord.session_id == AttendanceSession.id)
                .where(and_(*filters))
                .group_by(AttendanceSession.course_code)
            )
            course_stats = {}
            for row in sessions_result.all():
                course_stats[row.course_code] = {
                    "session_count": row.session_count,
                    "avg_attendance": round((row.avg_attendance or 0) * 100, 1),
                }

            # Get course names
            if course_stats:
                courses_result = await session.execute(
                    scope_select(select(Course.code, Course.name, Course.short_name), Course).where(
                        Course.code.in_(course_stats.keys())
                    )
                )
                for code, name, short_name in courses_result.all():
                    if code in course_stats:
                        course_stats[code]["name"] = name
                        course_stats[code]["short_name"] = short_name or code

            # Total sessions
            total_sessions = sum(c["session_count"] for c in course_stats.values())

            # Overall average
            all_avgs = [
                c["avg_attendance"] for c in course_stats.values() if c["avg_attendance"] > 0
            ]
            overall_avg = round(sum(all_avgs) / len(all_avgs), 1) if all_avgs else 0.0

            # Total students across all enrollments
            student_count_result = await session.execute(
                select(func.count(func.distinct(Enrollment.student_id)))
                .join(TimetableSlot, TimetableSlot.course_code == Enrollment.course_code)
                .where(TimetableSlot.faculty_id == faculty_id)
            )
            total_students = student_count_result.scalar() or 0

            # At-risk students (below 75%)
            at_risk_result = await session.execute(
                scope_select(select(
                    AttendanceRecord.student_id,
                    func.count(AttendanceRecord.id).label("total"),
                    func.sum(case((AttendanceRecord.status == "present", 1), else_=0)).label(
                        "attended"
                    ),
                ), AttendanceRecord)
                .join(AttendanceSession, AttendanceSession.id == AttendanceRecord.session_id)
                .where(AttendanceSession.faculty_id == faculty_id)
                .group_by(AttendanceRecord.student_id)
                .having(
                    func.sum(case((AttendanceRecord.status == "present", 1), else_=0))
                    * 100.0
                    / func.count(AttendanceRecord.id)
                    < 75
                )
            )
            at_risk_count = len(at_risk_result.all())

        return {
            "overall_average": overall_avg,
            "avg_attendance_pct": overall_avg,
            "total_sessions": total_sessions,
            "total_students": total_students,
            "at_risk_count": at_risk_count,
            "courses": [
                {
                    "code": code,
                    "name": data.get("name", code),
                    "short_name": data.get("short_name", code),
                    "session_count": data["session_count"],
                    # Aliases consumed by the admin panel reports page
                    "total_sessions": data["session_count"],
                    "held": data["session_count"],
                    "avg_attendance": data["avg_attendance"],
                    "avg_attendance_pct": data["avg_attendance"],
                }
                for code, data in course_stats.items()
            ],
        }

    @staticmethod
    async def get_course_report(
        faculty_id: str,
        course_code: str,
        section_id: str | None = None,
    ) -> dict[str, Any]:
        """Per-course breakdown with session history and per-student stats."""
        factory = get_session_factory()
        async with factory() as session:
            session_filters = [
                AttendanceSession.faculty_id == faculty_id,
                AttendanceSession.course_code == course_code,
            ]
            if section_id:
                session_filters.append(AttendanceSession.section_id == section_id)

            # Sessions for this course by this faculty
            sessions_result = await session.execute(
                scope_select(select(
                    AttendanceSession.id,
                    AttendanceSession.started_at,
                    AttendanceSession.section_id,
                    func.count(AttendanceRecord.id).label("total"),
                    func.sum(case((AttendanceRecord.status == "present", 1), else_=0)).label(
                        "present"
                    ),
                ), AttendanceSession)
                .outerjoin(AttendanceRecord, AttendanceRecord.session_id == AttendanceSession.id)
                .where(and_(*session_filters))
                .group_by(
                    AttendanceSession.id, AttendanceSession.started_at, AttendanceSession.section_id
                )
                .order_by(AttendanceSession.started_at.desc())
                .limit(20)
            )

            sessions = []
            for row in sessions_result.all():
                total = row.total or 0
                present = row.present or 0
                pct = round((present / total * 100), 1) if total > 0 else 0
                sessions.append(
                    {
                        "session_id": row.id,
                        "date": row.started_at.isoformat() if row.started_at else None,
                        "section_id": row.section_id,
                        "total": total,
                        "present": present,
                        "absent": total - present,
                        "percentage": pct,
                    }
                )

            # Per-student attendance across this course's sessions
            roster_filters = [
                AttendanceSession.faculty_id == faculty_id,
                AttendanceSession.course_code == course_code,
            ]
            if section_id:
                roster_filters.append(AttendanceSession.section_id == section_id)

            student_rows = (
                await session.execute(
                    scope_select(select(
                        AttendanceRecord.student_id,
                        func.count(AttendanceRecord.id).label("total"),
                        func.sum(case((AttendanceRecord.status == "present", 1), else_=0)).label(
                            "attended"
                        ),
                    ), AttendanceRecord)
                    .join(AttendanceSession, AttendanceSession.id == AttendanceRecord.session_id)
                    .where(and_(*roster_filters))
                    .group_by(AttendanceRecord.student_id)
                )
            ).all()

            directory = await _student_directory(session, [r.student_id for r in student_rows])

            students = []
            for r in student_rows:
                total = r.total or 0
                attended = r.attended or 0
                pct = round((attended / total * 100), 1) if total > 0 else 0
                info = directory.get(r.student_id, {})
                students.append(
                    {
                        "student_id": r.student_id,
                        "name": info.get("name") or f"Student {r.student_id[:8]}",
                        "roll_number": info.get("roll_number") or "-",
                        "roll": info.get("roll_number") or "-",
                        "attended": attended,
                        "total_classes": total,
                        "total": total,
                        "percentage": pct,
                        "attendance_pct": pct,
                    }
                )
            students.sort(key=lambda s: s["percentage"])

            # Day-of-week distribution
            # Simplified: just return session counts by day
            day_data = []
            day_names = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
            for day_num in range(7):
                day_sessions = [
                    s
                    for s in sessions
                    if s["date"] and datetime.fromisoformat(s["date"]).weekday() == day_num
                ]
                avg = (
                    sum(s["percentage"] for s in day_sessions) / len(day_sessions)
                    if day_sessions
                    else 0
                )
                day_data.append(
                    {
                        "day": day_names[day_num],
                        "session_count": len(day_sessions),
                        "avg_attendance": round(avg, 1),
                    }
                )

        return {
            "course_code": course_code,
            "section_id": section_id,
            "sessions": sessions,
            "students": students,
            "day_distribution": day_data,
        }

    @staticmethod
    async def get_at_risk_students(
        faculty_id: str,
        academic_year: str | None = None,
        semester: str | None = None,
    ) -> list[dict[str, Any]]:
        """Students with attendance trending downward or below threshold."""
        factory = get_session_factory()
        async with factory() as session:
            filters = [AttendanceSession.faculty_id == faculty_id]
            if academic_year:
                filters.append(AttendanceSession.academic_year == academic_year)
            if semester:
                filters.append(AttendanceSession.semester == semester)

            result = await session.execute(
                scope_select(select(
                    AttendanceRecord.student_id,
                    func.count(AttendanceRecord.id).label("total"),
                    func.sum(case((AttendanceRecord.status == "present", 1), else_=0)).label(
                        "attended"
                    ),
                ), AttendanceRecord)
                .join(AttendanceSession, AttendanceSession.id == AttendanceRecord.session_id)
                .where(and_(*filters))
                .group_by(AttendanceRecord.student_id)
            )

            students = []
            for row in result.all():
                total = row.total or 0
                attended = row.attended or 0
                pct = round((attended / total * 100), 1) if total > 0 else 0
                if pct < 75:
                    is_critical = pct < 60
                    classes_needed = (
                        max(0, int((0.75 * total - attended) / 0.25)) if total > 0 else 0
                    )
                    students.append(
                        {
                            "student_id": row.student_id,
                            "attended": attended,
                            "total": total,
                            "percentage": pct,
                            "is_critical": is_critical,
                            "classes_needed_to_recover": classes_needed,
                            "status": "critical" if is_critical else "at_risk",
                        }
                    )

            students.sort(key=lambda x: x["percentage"])

        # Attach display fields (name, roll, dominant course) in batch
        directory = await _student_directory(session, [s["student_id"] for s in students])
        courses = await _dominant_course(session, faculty_id, [s["student_id"] for s in students])
        for s in students:
            info = directory.get(s["student_id"], {})
            s.update(
                {
                    "name": info.get("name"),
                    "email": info.get("email"),
                    "roll_number": info.get("roll_number"),
                    "roll": info.get("roll_number"),
                    "course_code": courses.get(s["student_id"]),
                    "code": courses.get(s["student_id"]),
                    "pct": s["percentage"],
                }
            )
        return students

    @staticmethod
    async def get_top_performers(
        faculty_id: str,
        academic_year: str | None = None,
        semester: str | None = None,
    ) -> list[dict[str, Any]]:
        """Students with attendance above 90%."""
        factory = get_session_factory()
        async with factory() as session:
            filters = [AttendanceSession.faculty_id == faculty_id]
            if academic_year:
                filters.append(AttendanceSession.academic_year == academic_year)
            if semester:
                filters.append(AttendanceSession.semester == semester)

            result = await session.execute(
                scope_select(select(
                    AttendanceRecord.student_id,
                    func.count(AttendanceRecord.id).label("total"),
                    func.sum(case((AttendanceRecord.status == "present", 1), else_=0)).label(
                        "attended"
                    ),
                ), AttendanceRecord)
                .join(AttendanceSession, AttendanceSession.id == AttendanceRecord.session_id)
                .where(and_(*filters))
                .group_by(AttendanceRecord.student_id)
                .having(
                    func.sum(case((AttendanceRecord.status == "present", 1), else_=0))
                    * 100.0
                    / func.count(AttendanceRecord.id)
                    >= 90
                )
            )

            students = []
            for row in result.all():
                total = row.total or 0
                attended = row.attended or 0
                pct = round((attended / total * 100), 1) if total > 0 else 0
                students.append(
                    {
                        "student_id": row.student_id,
                        "attended": attended,
                        "total": total,
                        "percentage": pct,
                    }
                )

            students.sort(key=lambda x: x["percentage"], reverse=True)

        directory = await _student_directory(session, [s["student_id"] for s in students])
        courses = await _dominant_course(session, faculty_id, [s["student_id"] for s in students])
        for s in students:
            info = directory.get(s["student_id"], {})
            s.update(
                {
                    "name": info.get("name"),
                    "email": info.get("email"),
                    "roll_number": info.get("roll_number"),
                    "roll": info.get("roll_number"),
                    "course_code": courses.get(s["student_id"]),
                    "code": courses.get(s["student_id"]),
                    "pct": s["percentage"],
                }
            )
        return students

    @staticmethod
    async def get_session_history(faculty_id: str, limit: int = 30) -> list[dict[str, Any]]:
        """Recent session history with attendance breakdown."""
        factory = get_session_factory()
        async with factory() as session:
            result = await session.execute(
                scope_select(select(
                    AttendanceSession.id,
                    AttendanceSession.course_code,
                    AttendanceSession.section_id,
                    AttendanceSession.started_at,
                    AttendanceSession.status,
                    func.count(AttendanceRecord.id).label("total"),
                    func.sum(case((AttendanceRecord.status == "present", 1), else_=0)).label(
                        "present"
                    ),
                ), AttendanceSession)
                .outerjoin(AttendanceRecord, AttendanceRecord.session_id == AttendanceSession.id)
                .where(AttendanceSession.faculty_id == faculty_id)
                .group_by(
                    AttendanceSession.id,
                    AttendanceSession.course_code,
                    AttendanceSession.section_id,
                    AttendanceSession.started_at,
                    AttendanceSession.status,
                )
                .order_by(AttendanceSession.started_at.desc())
                .limit(limit)
            )

            sessions = []
            for row in result.all():
                total = row.total or 0
                present = row.present or 0
                pct = round((present / total * 100), 1) if total > 0 else 0
                sessions.append(
                    {
                        "session_id": row.id,
                        "course_code": row.course_code,
                        "section_id": row.section_id,
                        "date": row.started_at.isoformat() if row.started_at else None,
                        "status": row.status,
                        "total": total,
                        "present": present,
                        "absent": total - present,
                        "percentage": pct,
                    }
                )
        return sessions

    @staticmethod
    async def get_absent_streak(faculty_id: str, min_streak: int = 3) -> list[dict[str, Any]]:
        """Students with consecutive absences >= min_streak."""
        factory = get_session_factory()
        async with factory() as session:
            # Get all sessions ordered by date
            sessions_result = await session.execute(
                scope_select(select(AttendanceSession.id, AttendanceSession.started_at), AttendanceSession)
                .where(AttendanceSession.faculty_id == faculty_id)
                .order_by(AttendanceSession.started_at.asc())
            )
            session_ids = [row.id for row in sessions_result.all()]

            if not session_ids:
                return []

            # Get all attendance records
            records_result = await session.execute(
                scope_select(select(
                    AttendanceRecord.student_id,
                    AttendanceRecord.session_id,
                    AttendanceRecord.status,
                ), AttendanceRecord)
                .where(AttendanceRecord.session_id.in_(session_ids))
                .order_by(AttendanceRecord.student_id)
            )

            # Build student → session status map
            student_sessions: dict[str, dict[str, str]] = {}
            for row in records_result.all():
                if row.student_id not in student_sessions:
                    student_sessions[row.student_id] = {}
                student_sessions[row.student_id][row.session_id] = row.status

            # Find streaks
            streaks: list[dict[str, Any]] = []
            for student_id, session_map in student_sessions.items():
                max_streak = 0
                current_streak = 0
                for sid in session_ids:
                    status = session_map.get(sid, "absent")
                    if status != "present":
                        current_streak += 1
                        max_streak = max(max_streak, current_streak)
                    else:
                        current_streak = 0

                if max_streak >= min_streak:
                    streaks.append(
                        {
                            "student_id": student_id,
                            "max_streak": max_streak,
                            "streak": max_streak,
                        }
                    )

            streaks.sort(key=lambda x: x["max_streak"], reverse=True)

        directory = await _student_directory(session, [str(s["student_id"]) for s in streaks])
        for s in streaks:
            info = directory.get(str(s["student_id"]), {})
            s.update(
                {
                    "name": info.get("name"),
                    "email": info.get("email"),
                    "roll_number": info.get("roll_number"),
                    "roll": info.get("roll_number"),
                    "absences": s["max_streak"],
                }
            )
        return streaks
