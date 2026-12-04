import logging
from datetime import UTC, date, datetime, timedelta
from datetime import time as dt_time
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.authorization import AuthContext
from app.core.config import settings
from app.core.constants import UserRole
from app.core.database import get_session_factory
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.core.time import current_timezone
from app.models.attendance_session import AttendanceRecord, AttendanceSession
from app.models.department import Course, Room, Section
from app.models.enrollment import TimetableSlot
from app.models.faculty_profile import FacultyProfile
from app.models.student_profile import StudentProfile
from app.models.user import User

logger = logging.getLogger(__name__)


def _as_utc(value: str | datetime) -> datetime:
    """Parse an ISO timestamp as an aware UTC instant.

    Naive input is interpreted as UTC, never as server-local time.
    """
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(
        str(value).replace("Z", "+00:00")
    )
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _date_bounds(
    date_from: str | None,
    date_to: str | None,
    timezone_name: str | None = None,
) -> tuple[datetime | None, datetime | None]:
    """Tenant-local calendar day boundaries expressed as aware UTC instants."""
    zone = ZoneInfo(timezone_name or current_timezone())
    start = None
    end = None
    if date_from:
        d0 = date.fromisoformat(date_from)
        start = datetime.combine(d0, dt_time.min, tzinfo=zone).astimezone(UTC)
    if date_to:
        d1 = date.fromisoformat(date_to) + timedelta(days=1)
        end = datetime.combine(d1, dt_time.min, tzinfo=zone).astimezone(UTC)
    return start, end


class SessionService:
    @staticmethod
    async def list_sessions(
        limit: int = 100,
        offset: int = 0,
        status_filter: str | None = None,
        section_id: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        section_ids: set[str] | None = None,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            present_subq = (
                scope_select(select(
                    AttendanceRecord.session_id,
                    func.count(AttendanceRecord.id).label("present_count"),
                ), AttendanceRecord)
                .where(AttendanceRecord.status == "present")
                .group_by(AttendanceRecord.session_id)
                .subquery()
            )

            total_subq = (
                scope_select(select(
                    AttendanceRecord.session_id,
                    func.count(AttendanceRecord.id).label("total_count"),
                ), AttendanceRecord)
                .group_by(AttendanceRecord.session_id)
                .subquery()
            )

            stmt = (
                scope_select(select(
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
                    TimetableSlot.start_time.label("slot_start_time"),
                    TimetableSlot.end_time.label("slot_end_time"),
                    present_subq.c.present_count,
                    total_subq.c.total_count,
                ), AttendanceSession)
                .join(Course, AttendanceSession.course_code == Course.code)
                .outerjoin(TimetableSlot, AttendanceSession.slot_id == TimetableSlot.id)
                .outerjoin(present_subq, AttendanceSession.id == present_subq.c.session_id)
                .outerjoin(total_subq, AttendanceSession.id == total_subq.c.session_id)
                .order_by(AttendanceSession.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
            if status_filter:
                stmt = stmt.where(AttendanceSession.status == status_filter)
            if section_id:
                stmt = stmt.where(AttendanceSession.section_id == section_id)
            if section_ids:
                stmt = stmt.where(AttendanceSession.section_id.in_(section_ids))
            if date_from or date_to:
                # Calendar dates are tenant-local; stored timestamps are UTC.
                d0, d1 = _date_bounds(date_from, date_to)
                if d0 is not None:
                    stmt = stmt.where(AttendanceSession.created_at >= d0)
                if d1 is not None:
                    stmt = stmt.where(AttendanceSession.created_at < d1)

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
                    "slot_start_time": str(row.slot_start_time) if row.slot_start_time else None,
                    "slot_end_time": str(row.slot_end_time) if row.slot_end_time else None,
                    "present_count": row.present_count or 0,
                    "absent_count": (row.total_count or 0) - (row.present_count or 0),
                }
                for row in rows
            ]

    @staticmethod
    async def list_active_sessions() -> list[dict]:
        # Status is stored as uppercase in database (ACTIVE, not active)
        sessions = await SessionService.list_sessions(status_filter="ACTIVE")

        # Defensive: a row stuck ACTIVE past the sweeper's absolute max age is
        # stale — the sweeper would have force-closed it (or failed to). Never
        # surface it to the faculty/admin panel as "live" (see 2026-09-17
        # incident: sessions stayed ACTIVE for 2 days after a close-path bug).
        cutoff = datetime.now(UTC) - timedelta(minutes=settings.ACTIVE_SESSION_MAX_AGE_MINUTES)
        return [
            s
            for s in sessions
            if (s["started_at"] or s["created_at"]) is not None
            and _as_utc(s["started_at"] or s["created_at"]) >= cutoff
        ]

    @staticmethod
    async def get_session_detail(session_id: str, ctx: AuthContext | None = None) -> dict:
        """Fetch full session detail.

        Authorization (when ctx is provided):
          - Faculty: only sessions they own (session.faculty_id == ctx.user_id)
          - Admin / principal / HOD / super_admin: any session
          - Other roles: denied

        The admin panel's SessionDetail is also used on the faculty dashboard
        route, so faculty must be scoped to their own sessions here too.
        """
        from app.core.constants import UserRole

        if ctx is not None:
            if ctx.role == UserRole.FACULTY:
                owns = None
                factory = get_session_factory()
                async with factory() as check_db:
                    owns = guard_fetch_or_none(await check_db.get(AttendanceSession, session_id))
                if owns is None:
                    raise HTTPException(status_code=404, detail="Session not found")
                if owns.faculty_id != ctx.user_id:
                    raise HTTPException(
                        status_code=403,
                        detail="You can only view attendance for sessions you own",
                    )
            elif ctx.role not in (
                UserRole.ADMIN,
                UserRole.SUPER_ADMIN,
                UserRole.PRINCIPAL,
                UserRole.HOD,
            ):
                raise HTTPException(status_code=403, detail="Not authorized to view session")

        factory = get_session_factory()
        async with factory() as db:
            # Fetch the session with joined course, faculty, section, room
            stmt = (
                scope_select(select(
                    AttendanceSession,
                    Course.name.label("course_name"),
                    Course.credits,
                    User.name.label("faculty_name"),
                    User.email.label("faculty_email"),
                    FacultyProfile.employee_id,
                    FacultyProfile.designation,
                    Section.name.label("section_name"),
                    Section.academic_year,
                    Section.semester,
                    Room.room_number,
                    Room.building,
                    TimetableSlot.start_time.label("slot_start_time"),
                    TimetableSlot.end_time.label("slot_end_time"),
                ), AttendanceSession)
                .join(Course, AttendanceSession.course_code == Course.code)
                .join(User, AttendanceSession.faculty_id == User.id)
                .outerjoin(FacultyProfile, User.id == FacultyProfile.user_id)
                .join(Section, AttendanceSession.section_id == Section.id)
                .outerjoin(Room, AttendanceSession.room_id == Room.id)
                .outerjoin(TimetableSlot, AttendanceSession.slot_id == TimetableSlot.id)
                .where(AttendanceSession.id == session_id)
            )
            result = await db.execute(stmt)
            row = result.first()
            if not row:
                raise HTTPException(status_code=404, detail="Session not found")

            attn_session = row[0]

            # Fetch attendance records with student details
            records_stmt = (
                scope_select(select(
                    AttendanceRecord.student_id,
                    AttendanceRecord.status,
                    AttendanceRecord.confidence_score,
                    AttendanceRecord.scanned_at,
                    User.name.label("student_name"),
                    StudentProfile.roll_number,
                ), AttendanceRecord)
                .join(User, AttendanceRecord.student_id == User.id)
                .outerjoin(StudentProfile, User.id == StudentProfile.user_id)
                .where(AttendanceRecord.session_id == session_id)
                .order_by(AttendanceRecord.student_id)
            )
            records_result = await db.execute(records_stmt)
            records = records_result.all()

            present_count = sum(1 for r in records if r.status == "present")
            absent_count = sum(1 for r in records if r.status != "present")

            return {
                "id": attn_session.id,
                "course_code": attn_session.course_code,
                "course_name": row.course_name,
                "course_credits": row.credits,
                "faculty_id": attn_session.faculty_id,
                "faculty_name": row.faculty_name,
                "faculty_email": row.faculty_email,
                "faculty_employee_id": row.employee_id,
                "faculty_designation": row.designation,
                "section_id": attn_session.section_id,
                "section_name": row.section_name,
                "room_id": attn_session.room_id or "",
                "room_number": row.room_number,
                "room_building": row.building,
                "status": attn_session.status,
                "session_type": attn_session.session_type,
                "academic_year": row.academic_year,
                "semester": row.semester,
                "started_at": attn_session.started_at.isoformat()
                if attn_session.started_at
                else None,
                "ended_at": attn_session.ended_at.isoformat() if attn_session.ended_at else None,
                "created_at": attn_session.created_at.isoformat()
                if attn_session.created_at
                else None,
                "submitted_at": attn_session.submitted_at.isoformat()
                if attn_session.submitted_at
                else None,
                "slot_start_time": str(row.slot_start_time) if row.slot_start_time else None,
                "slot_end_time": str(row.slot_end_time) if row.slot_end_time else None,
                "summary": {
                    "total_students": len(records),
                    "present": present_count,
                    "absent": absent_count,
                },
                "attendance_records": [
                    {
                        "student_id": r.student_id,
                        "student_name": r.student_name,
                        "roll_number": r.roll_number,
                        "status": r.status,
                        "confidence_score": r.confidence_score,
                        "scanned_at": r.scanned_at.isoformat() if r.scanned_at else None,
                    }
                    for r in records
                ],
            }

    @staticmethod
    async def update_session_attendance(
        session_id: str,
        attendance: list[dict],
        ctx: AuthContext,
    ) -> dict:
        """Edit attendance for a session (upsert present/absent per student).

        Authorization:
          - Admin / principal / HOD / super_admin: any session.
          - Faculty: only sessions owned by that faculty (session.faculty_id == ctx.user_id).

        An edit implies the attendance is final, so `submitted_at` is set if missing.
        """
        allowed_statuses = {"present", "absent"}

        factory = get_session_factory()
        async with factory() as db:
            session = guard_fetch_or_none(await db.get(AttendanceSession, session_id))
            if not session:
                raise HTTPException(status_code=404, detail="Session not found")

            # Authorization
            if ctx.role == UserRole.FACULTY:
                if session.faculty_id != ctx.user_id:
                    raise HTTPException(
                        status_code=403,
                        detail="You can only modify attendance for sessions you own",
                    )
            elif ctx.role not in (
                UserRole.ADMIN,
                UserRole.SUPER_ADMIN,
                UserRole.PRINCIPAL,
                UserRole.HOD,
            ):
                raise HTTPException(status_code=403, detail="Not authorized to modify attendance")

            now = datetime.now(UTC)

            # Upsert each record idempotently (unique on session_id+student_id)
            for item in attendance:
                student_id = (item.get("student_id") or "").strip()
                status = (item.get("status") or "").lower()
                if not student_id or status not in allowed_statuses:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Invalid attendance entry: {item}",
                    )
                stmt = (
                    pg_insert(AttendanceRecord)
                    .values(
                        session_id=session_id,
                        student_id=student_id,
                        status=status,
                        confidence_score=1.0,
                        device_id=f"ADMIN_EDIT_{ctx.user_id}",
                        scanned_at=now,
                    )
                    .on_conflict_do_update(
                        index_elements=["session_id", "student_id"],
                        set_={
                            "status": status,
                            "confidence_score": 1.0,
                            "device_id": f"ADMIN_EDIT_{ctx.user_id}",
                            "scanned_at": now,
                        },
                    )
                )
                await db.execute(stmt)

            # An edit implies final attendance
            if session.submitted_at is None:
                session.submitted_at = now

            await db.commit()

            # Recompute present/absent counts for the response
            counts = await db.execute(
                scope_select(select(AttendanceRecord.status, func.count()), AttendanceRecord)
                .where(AttendanceRecord.session_id == session_id)
                .group_by(AttendanceRecord.status)
            )
        count_map = dict(counts.all())

        # Invalidate student attendance caches so percentages refresh
        try:
            from app.services.common.cache_invalidator import invalidate_attendance_students

            await invalidate_attendance_students(session.course_code, session.section_id)
        except Exception as e:
            logger.warning("Attendance cache invalidation failed for %s: %s", session_id, e)

        # Broadcast so connected clients (board / faculty app) update in real-time
        try:
            from app.services.system.websocket_manager import manager

            event = {
                "type": "attendance_updated",
                "session_id": session_id,
                "present": count_map.get("present", 0),
                "absent": count_map.get("absent", 0),
                "timestamp": datetime.now(UTC).isoformat(),
            }
            await manager.broadcast_to_attendance(session_id, event)
        except Exception as e:
            logger.warning("Attendance broadcast failed for %s: %s", session_id, e)

        logger.info(
            "Attendance edited: session=%s by=%s role=%s entries=%d",
            session_id,
            ctx.user_id,
            ctx.role,
            len(attendance),
        )
        return {
            "session_id": session_id,
            "updated": len(attendance),
            "present": count_map.get("present", 0),
            "absent": count_map.get("absent", 0),
        }
