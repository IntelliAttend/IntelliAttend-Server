import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.core.authorization import AuthContext
from app.core.config import settings
from app.core.constants import UserRole
from app.core.database import get_session_factory
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.models.attendance_session import AttendanceAudit, AttendanceRecord, AttendanceSession
from app.models.department import Course, Room, Section
from app.models.enrollment import TimetableSlot
from app.models.faculty_profile import FacultyProfile
from app.models.student_profile import StudentProfile
from app.models.user import User

logger = logging.getLogger(__name__)


def _as_naive_utc(value: str) -> datetime:
    """Parse an ISO timestamp (with or without offset) as naive UTC for comparison."""
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC).replace(tzinfo=None)
    return dt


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
                # The frontend sends IST calendar dates (YYYY-MM-DD). created_at
                # is stored in UTC. Convert the IST day boundaries to UTC so the
                # filter matches the session's IST date (the same convention the
                # frontend uses when it derives a session's date for display).
                from datetime import UTC, datetime, timedelta

                IST_OFFSET = timedelta(hours=5, minutes=30)
                if date_from:
                    d0 = datetime.fromisoformat(date_from).replace(tzinfo=UTC) - IST_OFFSET
                    stmt = stmt.where(AttendanceSession.created_at >= d0)
                if date_to:
                    d1 = (
                        datetime.fromisoformat(date_to).replace(tzinfo=UTC)
                        + timedelta(days=1)
                        - IST_OFFSET
                    )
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
            and _as_naive_utc(s["started_at"] or s["created_at"]) >= cutoff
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
            on_leave_count = sum(1 for r in records if r.status == "on_leave")
            absent_count = sum(
                1 for r in records if r.status not in ("present", "on_leave")
            )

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
                    "on_leave": on_leave_count,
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
    async def _apply_attendance_updates(
        db: Any,
        session_id: str,
        attendance: list[dict],
        actor_id: str,
        device_prefix: str,
        *,
        institution_id: str | None = None,
        allowed_student_ids: set[str] | None = None,
        actor_persona: str | None = None,
        allowed_statuses: set[str] | None = None,
    ) -> int:
        """Shared upsert + audit writer for academic and hostel attendance."""
        allowed_statuses = allowed_statuses or {"present", "absent"}
        remarks_by_student = {
            (item.get("student_id") or "").strip(): item.get("remarks")
            for item in attendance
        }
        now = datetime.now(UTC)
        student_ids: list[str] = []
        for item in attendance:
            student_id = (item.get("student_id") or "").strip()
            status = (item.get("status") or "").lower()
            if not student_id or status not in allowed_statuses:
                raise HTTPException(status_code=400, detail=f"Invalid attendance entry: {item}")
            if allowed_student_ids is not None and student_id not in allowed_student_ids:
                raise HTTPException(status_code=400, detail="Student is not in the session roster")
            student_ids.append(student_id)

        before_stmt = select(  # audit-exempt: tenant scope enforced by hostel/store service context
            AttendanceRecord.id, AttendanceRecord.student_id, AttendanceRecord.status
        ).where(
            AttendanceRecord.session_id == session_id,
            AttendanceRecord.student_id.in_(student_ids),
        )
        before_rows = (await db.execute(before_stmt)).all()
        before: dict[str, tuple[Any, str]] = {}
        for row in before_rows:
            if isinstance(row, tuple):
                if len(row) < 3:
                    continue
                record_id, student_id, status = row[0], row[1], row[2]
            else:
                record_id, student_id, status = row.id, row.student_id, row.status
            before[student_id] = (record_id, status)

        # Upsert each record idempotently (unique on session_id+student_id).
        # PostgreSQL uses the canonical ON CONFLICT statement; SQLite (tests)
        # needs an explicit id because it has no sequence-backed default here.
        try:
            use_pg = db.get_bind().dialect.name != "sqlite"
        except Exception:
            # Lightweight fakes in unit tests do not expose a SQLAlchemy bind.
            use_pg = True
        next_sqlite_id = 1
        if not use_pg:
            next_sqlite_id = (
                await db.execute(select(func.max(AttendanceRecord.id)))
            ).scalar_one() or 0
            next_sqlite_id += 1
        for item in attendance:
            student_id = (item.get("student_id") or "").strip()
            status = (item.get("status") or "").lower()
            if not use_pg:
                existing_id = before.get(student_id, (None, None))[0]
                if existing_id is not None:
                    row = await db.get(AttendanceRecord, existing_id)  # audit-exempt: tenant scope enforced by hostel/store service context
                    if row is not None:
                        row.status = status
                        row.confidence_score = 1.0
                        row.device_id = f"{device_prefix}_{actor_id}"
                        row.scanned_at = now
                        continue
                db.add(
                    AttendanceRecord(
                        id=next_sqlite_id,
                        institution_id=institution_id,
                        session_id=session_id,
                        student_id=student_id,
                        status=status,
                        confidence_score=1.0,
                        device_id=f"{device_prefix}_{actor_id}",
                        scanned_at=now,
                        created_at=now,
                    )
                )
                next_sqlite_id += 1
                continue
            stmt = (
                pg_insert(AttendanceRecord)
                .values(
                    institution_id=institution_id,
                    session_id=session_id,
                    student_id=student_id,
                    status=status,
                    confidence_score=1.0,
                    device_id=f"{device_prefix}_{actor_id}",
                    scanned_at=now,
                )
                .on_conflict_do_update(
                    index_elements=["session_id", "student_id"],
                    set_={
                        "status": status,
                        "confidence_score": 1.0,
                        "device_id": f"{device_prefix}_{actor_id}",
                        "scanned_at": now,
                    },
                )
            )
            await db.execute(stmt)

        after_stmt = select(  # audit-exempt: tenant scope enforced by hostel/store service context
            AttendanceRecord.id, AttendanceRecord.student_id, AttendanceRecord.status
        ).where(
            AttendanceRecord.session_id == session_id,
            AttendanceRecord.student_id.in_(student_ids),
        )
        after_rows = (await db.execute(after_stmt)).all()
        after: dict[str, tuple[Any, str]] = {}
        for row in after_rows:
            if isinstance(row, tuple):
                if len(row) < 3:
                    continue
                record_id, student_id, status = row[0], row[1], row[2]
            else:
                record_id, student_id, status = row.id, row.student_id, row.status
            after[student_id] = (record_id, status)

        next_audit_id = 1
        if not use_pg:
            next_audit_id = (
                await db.execute(select(func.max(AttendanceAudit.id)))
            ).scalar_one() or 0
            next_audit_id += 1

        for student_id, (record_id, status) in after.items():
            previous = before.get(student_id)
            if previous is None:
                event_type = "marked"
                from_status = None
            elif previous[1] != status:
                event_type = "modified"
                from_status = previous[1]
            else:
                continue
            db.add(
                AttendanceAudit(
                    id=None if use_pg else next_audit_id,
                    attendance_record_id=record_id,
                    event_type=event_type,
                    is_offline=False,
                    device_fingerprint=f"{device_prefix}_{actor_id}",
                    details=json.dumps(
                        {
                            "session_id": session_id,
                            "student_id": student_id,
                            "from_status": from_status,
                            "to_status": status,
                            "actor_id": actor_id,
                            "actor_persona": actor_persona,
                            "remarks": remarks_by_student.get(student_id),
                        }
                    ),
                )
            )
            if not use_pg:
                next_audit_id += 1
        return len(attendance)

    @staticmethod
    async def _counts_for_session(db: Any, session_id: str) -> dict[str, int]:
        counts = await db.execute(
            scope_select(
                select(AttendanceRecord.status, func.count()), AttendanceRecord
            )
            .where(AttendanceRecord.session_id == session_id)
            .group_by(AttendanceRecord.status)
        )
        return dict(counts.all())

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
        factory = get_session_factory()
        async with factory() as db:
            session = guard_fetch_or_none(await db.get(AttendanceSession, session_id))
            if not session:
                raise HTTPException(status_code=404, detail="Session not found")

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
            updated = await SessionService._apply_attendance_updates(
                db,
                session_id,
                attendance,
                ctx.user_id,
                "ADMIN_EDIT",
                institution_id=session.institution_id,
                actor_persona=ctx.role,
            )

            if session.submitted_at is None:
                session.submitted_at = now
            await db.commit()
            count_map = await SessionService._counts_for_session(db, session_id)

        try:
            from app.services.common.cache_invalidator import invalidate_attendance_students

            await invalidate_attendance_students(session.course_code, session.section_id)
        except Exception as e:
            logger.warning("Attendance cache invalidation failed for %s: %s", session_id, e)

        try:
            from app.services.system.websocket_manager import manager

            await manager.broadcast_to_attendance(
                session_id,
                {
                    "type": "attendance_updated",
                    "session_id": session_id,
                    "present": count_map.get("present", 0),
                    "absent": count_map.get("absent", 0),
                    "timestamp": datetime.now(UTC).isoformat(),
                },
            )
        except Exception as e:
            logger.warning("Attendance broadcast failed for %s: %s", session_id, e)

        logger.info(
            "Attendance edited: session=%s by=%s role=%s entries=%d",
            session_id,
            ctx.user_id,
            ctx.role,
            updated,
        )
        return {
            "session_id": session_id,
            "updated": updated,
            "present": count_map.get("present", 0),
            "absent": count_map.get("absent", 0),
            "on_leave": count_map.get("on_leave", 0),
        }

    @staticmethod
    async def update_hostel_session_attendance(
        session_id: str,
        attendance: list[dict],
        access: Any,
        allowed_student_ids: set[str],
    ) -> dict:
        """Write hostel attendance through the canonical record writer."""
        if access.persona not in ("warden", "hostel_admin", "admin", "super_admin"):
            raise HTTPException(status_code=403, detail="Not authorized to mark hostel attendance")

        factory = get_session_factory()
        async with factory() as db:
            session = await db.get(AttendanceSession, session_id)  # audit-exempt: tenant scope enforced by hostel/store service context
            if not session or session.attendance_category != "hostel":
                raise HTTPException(status_code=404, detail="Hostel session not found")
            if access.hostel_id and session.hostel_id != access.hostel_id:
                raise HTTPException(status_code=403, detail="Hostel scope denied")

            now = datetime.now(UTC)
            updated = await SessionService._apply_attendance_updates(
                db,
                session_id,
                attendance,
                access.user_id,
                "HOSTEL_MARK",
                institution_id=session.institution_id,
                allowed_student_ids=allowed_student_ids,
                actor_persona=access.persona,
                allowed_statuses={"present", "absent", "on_leave"},
            )
            session.status = "CLOSED"
            if session.submitted_at is None:
                session.submitted_at = now
            await db.commit()
            count_map = await SessionService._counts_for_session(db, session_id)

        logger.info(
            "Hostel attendance saved: session=%s by=%s persona=%s entries=%d",
            session_id,
            access.user_id,
            access.persona,
            updated,
        )
        return {
            "session_id": session_id,
            "updated": updated,
            "present": count_map.get("present", 0),
            "absent": count_map.get("absent", 0),
            "on_leave": count_map.get("on_leave", 0),
        }
