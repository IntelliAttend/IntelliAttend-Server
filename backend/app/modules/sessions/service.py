import logging

from sqlalchemy import func, select

from app.core.database import get_session_factory
from app.models.attendance_session import AttendanceRecord, AttendanceSession
from app.models.department import Course

logger = logging.getLogger(__name__)


class SessionService:
    @staticmethod
    async def list_sessions(
        limit: int = 100,
        offset: int = 0,
        status_filter: str | None = None,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            present_subq = (
                select(
                    AttendanceRecord.session_id,
                    func.count(AttendanceRecord.id).label("present_count"),
                )
                .where(AttendanceRecord.status == "present")
                .group_by(AttendanceRecord.session_id)
                .subquery()
            )

            stmt = (
                select(
                    AttendanceSession.id,
                    AttendanceSession.course_code,
                    AttendanceSession.faculty_id,
                    AttendanceSession.section_id,
                    AttendanceSession.room_id,
                    AttendanceSession.status,
                    AttendanceSession.session_type,
                    AttendanceSession.started_at,
                    AttendanceSession.created_at,
                    Course.name.label("subject_name"),
                    present_subq.c.present_count,
                )
                .join(Course, AttendanceSession.course_code == Course.code)
                .outerjoin(present_subq, AttendanceSession.id == present_subq.c.session_id)
                .order_by(AttendanceSession.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
            if status_filter:
                stmt = stmt.where(AttendanceSession.status == status_filter)

            result = await session.execute(stmt)
            rows = result.all()

            return [
                {
                    "id": row.id,
                    "course_code": row.course_code,
                    "subject_name": row.subject_name,
                    "faculty_id": row.faculty_id,
                    "section_id": row.section_id,
                    "room_id": row.room_id or "",
                    "status": row.status,
                    "session_type": row.session_type,
                    "started_at": row.started_at.isoformat() if row.started_at else None,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                    "present_count": row.present_count or 0,
                }
                for row in rows
            ]

    @staticmethod
    async def list_active_sessions() -> list[dict]:
        # Status is stored as uppercase in database (ACTIVE, not active)
        return await SessionService.list_sessions(status_filter="ACTIVE")
