import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from app.core.database import get_session_factory
from app.models.attendance_session import AttendanceSession, AttendanceSummary
from app.models.department import Department, Section
from app.models.enrollment import Enrollment
from app.models.user import User

logger = logging.getLogger(__name__)


class DashboardService:
    @staticmethod
    async def get_stats() -> dict:
        factory = get_session_factory()
        async with factory() as session:
            today_start = (
                datetime.now(timezone.utc)
                .replace(hour=0, minute=0, second=0, microsecond=0)
                .replace(tzinfo=None)
            )

            total_students = (
                await session.scalar(
                    select(func.count(User.id)).where(
                        User.role == "student", User.is_active == True
                    )
                )
                or 0
            )

            total_faculty = (
                await session.scalar(
                    select(func.count(User.id)).where(
                        User.role == "faculty", User.is_active == True
                    )
                )
                or 0
            )

            active_sessions = (
                await session.scalar(
                    select(func.count(AttendanceSession.id)).where(
                        AttendanceSession.status == "active"
                    )
                )
                or 0
            )

            total_departments = await session.scalar(select(func.count(Department.id))) or 0

            total_sections = await session.scalar(select(func.count(Section.id))) or 0

            avg_row = await session.execute(
                select(func.avg(AttendanceSummary.attendance_percentage)).where(
                    AttendanceSummary.attendance_percentage > 0
                )
            )
            avg_attendance = round(float(avg_row.scalar() or 0.0), 1)

            defaulters_row = await session.execute(
                select(func.count(func.distinct(AttendanceSummary.student_id))).where(
                    AttendanceSummary.attendance_percentage < 75.0,
                    AttendanceSummary.attendance_percentage > 0,
                )
            )
            defaulters_count = defaulters_row.scalar() or 0

            today_sessions = (
                await session.scalar(
                    select(func.count(AttendanceSession.id)).where(
                        AttendanceSession.created_at >= today_start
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

            cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).replace(tzinfo=None)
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
            result = await session.execute(stmt)
            return [
                {"date": str(row.date), "avg_pct": round(float(row.avg_pct), 1)}
                for row in result.all()
            ]
