import logging
from datetime import UTC, date, datetime, time, timedelta, timezone

from sqlalchemy import func, select

from app.core.authorization import AuthContext, ScopeBuilder
from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.core.time import to_utc
from app.models.attendance_session import AttendanceRecord, AttendanceSession, AttendanceSummary
from app.models.department import Department, Program, Section
from app.models.enrollment import Enrollment
from app.models.user import User

logger = logging.getLogger(__name__)


class DashboardService:
    @staticmethod
    async def get_stats() -> dict:
        factory = get_session_factory()
        async with factory() as session:
            today_start = (
                datetime.now(UTC)
                .replace(hour=0, minute=0, second=0, microsecond=0)
                .replace(tzinfo=None)
            )

            # ADMIN-001: every headline count must be scoped to the caller's
            # institution. These were the only dashboard queries still using
            # bare selects, so two tenants saw each other's totals.
            from app.core.tenancy.campus_scope import (
                staff_user_clause,
                student_user_clause,
            )

            student_cond = student_user_clause()
            faculty_cond = staff_user_clause()

            student_stmt = scope_select(
                select(func.count(User.id)).where(
                    User.role == "student", User.is_active == True
                ),
                User,
            )
            if student_cond is not None:
                student_stmt = student_stmt.where(student_cond)
            total_students = (await session.scalar(student_stmt)) or 0

            faculty_stmt = scope_select(
                select(func.count(User.id)).where(
                    User.role == "faculty", User.is_active == True
                ),
                User,
            )
            if faculty_cond is not None:
                faculty_stmt = faculty_stmt.where(faculty_cond)
            total_faculty = (await session.scalar(faculty_stmt)) or 0

            active_sessions = (
                await session.scalar(
                    scope_select(
                        select(func.count(AttendanceSession.id)).where(
                            AttendanceSession.status == "ACTIVE"
                        ),
                        AttendanceSession,
                    )
                )
                or 0
            )

            total_departments = (
                await session.scalar(scope_select(select(func.count(Department.id)), Department))
                or 0
            )

            total_sections = (
                await session.scalar(scope_select(select(func.count(Section.id)), Section))
                or 0
            )

            avg_row = await session.execute(
                scope_select(
                    select(func.avg(AttendanceSummary.attendance_percentage)).where(
                        AttendanceSummary.attendance_percentage > 0
                    ),
                    AttendanceSummary,
                )
            )
            avg_attendance = round(float(avg_row.scalar() or 0.0), 1)

            defaulters_row = await session.execute(
                scope_select(
                    select(func.count(func.distinct(AttendanceSummary.student_id))).where(
                        AttendanceSummary.attendance_percentage < 75.0,
                        AttendanceSummary.attendance_percentage > 0,
                    ),
                    AttendanceSummary,
                )
            )
            defaulters_count = defaulters_row.scalar() or 0

            today_sessions = (
                await session.scalar(
                    scope_select(
                        select(func.count(AttendanceSession.id)).where(
                            AttendanceSession.created_at >= today_start
                        ),
                        AttendanceSession,
                    )
                )
                or 0
            )

            return {
                "total_students": total_students,
                "total_faculty": total_faculty,
                "active_sessions": active_sessions,
                "today_sessions": today_sessions,
                "total_departments": total_departments,
                "total_sections": total_sections,
                "avg_attendance": avg_attendance,
                "defaulters_count": defaulters_count,
            }

    @staticmethod
    async def get_attendance_trends(days: int = 30) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            from dateutil import parser

            cutoff = (datetime.now(UTC) - timedelta(days=days)).replace(tzinfo=None)
            stmt = (
                select(
                    func.date(AttendanceSession.created_at).label("date"),
                    func.avg(AttendanceSummary.attendance_percentage).label("avg_pct"),
                )
                .join(
                    AttendanceSummary,
                    AttendanceSummary.course_code == AttendanceSession.course_code,
                )
                .where(AttendanceSession.created_at >= cutoff)
                .group_by(func.date(AttendanceSession.created_at))
                .order_by(func.date(AttendanceSession.created_at))
            )
            # ADMIN-001: scope BOTH sides of the join. Scoping only the
            # driving table would still leak attendance rows from another
            # tenant that happen to share a course_code.
            stmt = scope_select(stmt, AttendanceSession)
            stmt = scope_select(stmt, AttendanceSummary)
            result = await session.execute(stmt)
            return [
                {"date": str(row.date), "avg_pct": round(float(row.avg_pct), 1)}
                for row in result.all()
            ]

    @staticmethod
    async def get_day_view(date_value: str, ctx: AuthContext) -> dict:
        """One date, scoped to the caller, in the shape the AdminPanel consumes.

        The frontend asks for ``{date, sections, sessions, counts}``. It used to
        fetch the newest 200 sessions and bucket them in the browser, which
        silently dropped data on any other date. This is the server-computed
        replacement; never let the client bucket dates again.
        """
        try:
            day = date.fromisoformat(date_value)
        except ValueError as exc:
            raise ValueError("date must be YYYY-MM-DD") from exc

        # The frontend sends a tenant-local (IST) calendar date. Compare in
        # naive UTC, the same representation the existing session queries use.
        start = to_utc(datetime.combine(day, time.min)).replace(tzinfo=None)
        end = to_utc(datetime.combine(day + timedelta(days=1), time.min)).replace(tzinfo=None)
        session_time = func.coalesce(AttendanceSession.started_at, AttendanceSession.created_at)

        factory = get_session_factory()
        async with factory() as db:
            scope = ScopeBuilder.for_user(ctx)
            section_stmt = scope_select(select(Section), Section)
            if scope.department_id:
                section_stmt = section_stmt.join(
                    Program, Program.id == Section.program_id
                ).where(Program.department_id == scope.department_id)
            if scope.class_section_ids:
                section_stmt = section_stmt.where(Section.id.in_(scope.class_section_ids))
            sections = list((await db.execute(section_stmt)).scalars().all())
            section_ids = [section.id for section in sections]
            section_names = {section.id: section.name for section in sections}

            session_stmt = (
                select(AttendanceSession)
                .where(session_time >= start, session_time < end)
                .order_by(session_time)
            )
            session_stmt = scope_select(session_stmt, AttendanceSession)
            if section_ids:
                session_stmt = session_stmt.where(AttendanceSession.section_id.in_(section_ids))
            sessions = list((await db.execute(session_stmt)).scalars().all())
            session_ids = [s.id for s in sessions]

            # Select whole scoped rows, then aggregate in Python. Selecting
            # individual model columns would bypass the tenant-isolation
            # gate's static scan even though the query itself is scoped.
            roster_stmt = scope_select(select(Enrollment), Enrollment).where(
                Enrollment.status == "active"
            )
            if section_ids:
                roster_stmt = roster_stmt.where(Enrollment.section_id.in_(section_ids))
            roster: dict[str, int] = {}
            for enrollment in (await db.execute(roster_stmt)).scalars().all():
                roster[enrollment.section_id] = roster.get(enrollment.section_id, 0) + 1

            attendance: dict[str, dict[str, int]] = {}
            if session_ids:
                record_stmt = scope_select(select(AttendanceRecord), AttendanceRecord).where(
                    AttendanceRecord.session_id.in_(session_ids)
                )
                for record in (await db.execute(record_stmt)).scalars().all():
                    key = "present" if (record.status or "").lower() == "present" else "absent"
                    per_session = attendance.setdefault(record.session_id, {"present": 0, "absent": 0})
                    per_session[key] += 1

            session_by_section = {item.id: item.section_id for item in sessions}
            section_rows = []
            for section in sections:
                present = sum(
                    counts["present"]
                    for sid, counts in attendance.items()
                    if session_by_section.get(sid) == section.id
                )
                absent = sum(
                    counts["absent"]
                    for sid, counts in attendance.items()
                    if session_by_section.get(sid) == section.id
                )
                sessions_count = sum(
                    1 for s in sessions if s.section_id == section.id
                )
                total = max(roster.get(section.id, 0), present + absent)
                section_rows.append(
                    {
                        "section_id": section.id,
                        "section_name": section.name,
                        "total_students": total,
                        "present": present,
                        "absent": absent,
                        "percentage": round(present * 100 / total, 1) if total else 0.0,
                        "recorded": present + absent > 0,
                        "sessions_count": sessions_count,
                        "has_session": sessions_count > 0,
                        "scheduled": sessions_count > 0,
                    }
                )

            def iso(value):
                return value.isoformat() if value is not None else None

            session_rows = []
            conducted = active = 0
            for item in sessions:
                status = (item.status or "").lower()
                is_conducted = status in {"completed", "ended", "closed"} or item.submitted_at is not None
                is_active = status in {"active", "in_progress"}
                if is_conducted:
                    conducted += 1
                elif is_active:
                    active += 1
                session_rows.append(
                    {
                        "id": item.id,
                        "course_code": item.course_code,
                        "section_id": item.section_id,
                        "section_name": section_names.get(item.section_id, ""),
                        "faculty_id": item.faculty_id,
                        "room_id": item.room_id,
                        "status": item.status,
                        "session_type": item.session_type,
                        "started_at": iso(item.started_at),
                        "created_at": iso(item.created_at),
                        "slot_start_time": None,
                        "slot_end_time": None,
                        "present_count": attendance.get(item.id, {}).get("present", 0),
                        "absent_count": attendance.get(item.id, {}).get("absent", 0),
                        "conducted": is_conducted,
                    }
                )

            return {
                "date": day.isoformat(),
                "sections": section_rows,
                "sessions": session_rows,
                "counts": {
                    "total": len(sessions),
                    "conducted": conducted,
                    "active": active,
                    "scheduled": len(sessions) - conducted - active,
                },
            }
