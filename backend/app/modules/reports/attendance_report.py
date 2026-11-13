"""Faculty-scoped attendance reports (daily-summary + student-details).

Provides the same daily attendance summary and per-student detail data the
admin reports module produces, but restricted to the sections the requesting
faculty actually teaches. The frontend uses this to generate PDF / Excel
reports for faculty submission.
"""

import logging
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select

from app.core.database import get_session_factory
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.models.attendance_session import AttendanceRecord, AttendanceSession
from app.models.department import Section
from app.models.enrollment import Enrollment, TimetableSlot
from app.models.student_profile import StudentProfile
from app.models.user import User
from app.modules.admin_reports.date_utils import local_date_to_utc_range, utc_to_local_date

logger = logging.getLogger(__name__)


async def list_faculty_sections(faculty_id: str) -> list[dict[str, Any]]:
    """Distinct (course_code, section_id, section_name) taught by this faculty,
    including the active roster size per section (for the picker UI)."""
    factory = get_session_factory()
    async with factory() as session:
        rows = (
            await session.execute(
                scope_select(select(TimetableSlot.course_code, TimetableSlot.section_id), TimetableSlot)
                .where(TimetableSlot.faculty_id == faculty_id)
                .distinct()
            )
        ).all()
        result: list[dict[str, Any]] = []
        for course_code, section_id in rows:
            sec = guard_fetch_or_none(await session.get(Section, section_id))
            student_count = (
                await session.scalar(
                    select(func.count(func.distinct(Enrollment.student_id))).where(
                        Enrollment.section_id == section_id,
                        Enrollment.status == "active",
                    )
                )
            ) or 0
            result.append(
                {
                    "course_code": course_code,
                    "section_id": section_id,
                    "section_name": sec.name if sec else section_id,
                    "student_count": student_count,
                }
            )
        return result


async def _faculty_section_ids(faculty_id: str) -> set[str]:
    """Section IDs the faculty teaches (timetable allocations + their sessions)."""
    factory = get_session_factory()
    async with factory() as session:
        slot_rows = (
            await session.execute(
                scope_select(select(TimetableSlot.section_id), TimetableSlot)
                .where(TimetableSlot.faculty_id == faculty_id)
                .distinct()
            )
        ).all()
        session_rows = (
            await session.execute(
                scope_select(select(AttendanceSession.section_id), AttendanceSession)
                .where(
                    AttendanceSession.faculty_id == faculty_id,
                    AttendanceSession.section_id.isnot(None),
                )
                .distinct()
            )
        ).all()
    return {r[0] for r in slot_rows} | {r[0] for r in session_rows}


def _enrollment_statuses(student_filter: str) -> list[str]:
    if student_filter == "active":
        return ["active"]
    if student_filter == "detained":
        return ["dropped"]
    return ["active", "dropped"]


async def get_faculty_daily_summary(
    faculty_id: str, target_date: str, student_filter: str = "active"
) -> dict[str, Any]:
    """Daily attendance summary for the faculty's own sections.

    Mirrors the admin daily-summary shape so the frontend PDF/Excel generators
    can be reused unchanged.
    """
    try:
        d = date.fromisoformat(target_date)
    except ValueError:
        raise ValueError("Invalid date format")

    section_ids = await _faculty_section_ids(faculty_id)
    if not section_ids:
        return {
            "date": target_date,
            "student_filter": student_filter,
            "total_students": 0,
            "total_present": 0,
            "total_absent": 0,
            "overall_percentage": 0.0,
            "sections": [],
        }

    enrollment_status = _enrollment_statuses(student_filter)

    factory = get_session_factory()
    async with factory() as session:
        student_stmt = (
            scope_select(select(Enrollment.section_id, Enrollment.student_id), Enrollment)
            .where(
                Enrollment.section_id.in_(section_ids),
                Enrollment.status.in_(enrollment_status),
            )
            .distinct()
        )
        result = await session.execute(student_stmt)
        student_sets: dict[str, set[str]] = {}
        for sec_id, stud_id in result:
            student_sets.setdefault(sec_id, set()).add(stud_id)

        utc_start, utc_end = local_date_to_utc_range(d)
        session_stmt = scope_select(select(AttendanceSession), AttendanceSession).where(
            AttendanceSession.section_id.in_(section_ids),
            AttendanceSession.started_at >= utc_start,
            AttendanceSession.started_at < utc_end,
            or_(
                AttendanceSession.status == "CLOSED",
                AttendanceSession.submitted_at.isnot(None),
            ),
        )
        all_sessions = (await session.execute(session_stmt)).scalars().all()

        sections: list[dict[str, Any]] = []
        if not all_sessions:
            for sec_id, students in sorted(student_sets.items()):
                total = len(students)
                sec = guard_fetch_or_none(await session.get(Section, sec_id))
                sections.append(
                    {
                        "section_id": sec_id,
                        "section_name": sec.name if sec else sec_id,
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

        session_ids = [s.id for s in all_sessions]
        records_stmt = (
            scope_select(select(
                AttendanceRecord.student_id, AttendanceRecord.status, AttendanceSession.section_id
            ), AttendanceRecord)
            .join(AttendanceSession, AttendanceRecord.session_id == AttendanceSession.id)
            .where(AttendanceRecord.session_id.in_(session_ids))
        )
        records = (await session.execute(records_stmt)).all()

        section_present: dict[str, set[str]] = {}
        for stud_id, status, sec_id in records:
            if stud_id not in student_sets.get(sec_id, set()):
                continue
            section_present.setdefault(sec_id, set())
            if status == "present":
                section_present[sec_id].add(stud_id)

        for sec_id, students in sorted(student_sets.items()):
            total = len(students)
            present = len(section_present.get(sec_id, set()))
            sec = guard_fetch_or_none(await session.get(Section, sec_id))
            sections.append(
                {
                    "section_id": sec_id,
                    "section_name": sec.name if sec else sec_id,
                    "total_students": total,
                    "present": present,
                    "absent": total - present,
                    "percentage": round((present / total) * 100, 1) if total > 0 else 0.0,
                    "sessions_count": len([s for s in all_sessions if s.section_id == sec_id]),
                    "recorded": True,
                }
            )

        recorded = [s for s in sections if s.get("recorded", True)]
        total_students = sum(s["total_students"] for s in recorded)
        total_present = sum(s["present"] for s in recorded)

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


async def get_faculty_student_details(
    faculty_id: str,
    section_id: str,
    start_date: str,
    end_date: str,
    student_filter: str = "active",
) -> dict[str, Any]:
    """Per-student attendance details for one of the faculty's sections.

    The section must belong to the faculty, otherwise raises PermissionError.
    Mirrors the admin student-details shape for reuse by the PDF/Excel
    generators.
    """
    try:
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date)
    except ValueError:
        raise ValueError("Invalid date format")

    section_ids = await _faculty_section_ids(faculty_id)
    if section_id not in section_ids:
        raise PermissionError("Section not assigned to this faculty")

    enrollment_status = _enrollment_statuses(student_filter)

    factory = get_session_factory()
    async with factory() as session:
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
        students: list[dict[str, Any]] = []
        seen: set[str] = set()
        for user, profile in result:
            if user.id not in seen:
                seen.add(user.id)
                students.append(
                    {"user_id": user.id, "name": user.name or "", "roll": profile.roll_number or ""}
                )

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
        all_sessions = (await session.execute(session_stmt)).scalars().all()

        session_ids = [s.id for s in all_sessions]
        record_map: dict[str, dict[str, str]] = {}
        if session_ids:
            record_stmt = scope_select(select(AttendanceRecord), AttendanceRecord).where(
                AttendanceRecord.session_id.in_(session_ids)
            )
            for rec in (await session.execute(record_stmt)).scalars().all():
                s_obj = next((s for s in all_sessions if s.id == rec.session_id), None)
                if s_obj and s_obj.started_at:
                    local_d = utc_to_local_date(s_obj.started_at)
                    dk = local_d.isoformat()
                    record_map.setdefault(rec.student_id, {})
                    if record_map[rec.student_id].get(dk) != "present":
                        record_map[rec.student_id][dk] = rec.status

        student_details = []
        all_session_dates = sorted(
            set(
                utc_to_local_date(sess.started_at).isoformat()
                for sess in all_sessions
                if sess.started_at
            )
        )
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

        dates = all_session_dates

        return {
            "section_id": section_id,
            "start_date": start_date,
            "end_date": end_date,
            "student_filter": student_filter,
            "dates": dates,
            "students": student_details,
        }
