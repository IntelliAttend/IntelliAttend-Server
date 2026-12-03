"""HOD dashboard service — queries scoped to department."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import case, func, select

from app.core.authorization import AuthContext
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.models.attendance_session import AttendanceRecord, AttendanceSession
from app.models.department import Department
from app.models.faculty_allocation import FacultyAllocation
from app.models.faculty_profile import FacultyProfile
from app.models.student_profile import StudentProfile
from app.models.user import User


class HodService:
    # ── Profile ──────────────────────────────────────────────────────────
    @staticmethod
    async def get_profile(ctx: AuthContext) -> dict:
        factory = _factory()
        async with factory() as session:
            fp = await _get_faculty_profile(session, ctx.user_id)
            dept_name = ""
            if fp and fp.department_id:
                d = guard_fetch_or_none(await session.get(Department, fp.department_id))
                dept_name = d.name if d else ""
            return {
                "id": ctx.user_id,
                "name": ctx.name,
                "email": ctx.email,
                "department_id": ctx.department_id or "",
                "department_name": dept_name,
                "designation": fp.designation if fp else "",
            }

    # ── Dashboard stats ──────────────────────────────────────────────────
    @staticmethod
    async def get_stats(ctx: AuthContext) -> dict:
        dept_id = ctx.department_id or ""
        factory = _factory()
        async with factory() as session:
            # Students in department
            student_count = (
                await session.scalar(
                    select(func.count())
                    .select_from(StudentProfile)
                    .where(StudentProfile.department_id == dept_id)
                )
            ) or 0

            # Faculty in department
            faculty_count = (
                await session.scalar(
                    select(func.count())
                    .select_from(FacultyProfile)
                    .where(FacultyProfile.department_id == dept_id)
                )
            ) or 0

            # Sections in department
            sections = await session.execute(
                scope_select(select(FacultyAllocation.section_id), FacultyAllocation)
                .where(FacultyAllocation.is_active == True)  # noqa: E712
                .distinct()
            )
            # We'll count unique sections by joining through allocations
            section_ids = {r[0] for r in sections.all()}

            # Active sessions (faculty in this dept)
            fids = await _dept_faculty_ids(session, dept_id)
            active_sessions = 0
            if fids:
                active_sessions = (
                    await session.scalar(
                        select(func.count())
                        .select_from(AttendanceSession)
                        .where(
                            AttendanceSession.faculty_id.in_(fids),
                            AttendanceSession.status.in_(["active", "igniting"]),
                        )
                    )
                ) or 0

            # Average attendance (last 30 days)
            avg_att = await _dept_avg_attendance(session, dept_id, days=30)

            # Defaulters (<75%)
            defaulters = await _dept_defaulters_count(session, dept_id)

            # Today's sessions
            today = datetime.now(UTC).date()
            today_start = datetime.combine(today, datetime.min.time())
            today_sessions = 0
            if fids:
                today_sessions = (
                    await session.scalar(
                        select(func.count())
                        .select_from(AttendanceSession)
                        .where(
                            AttendanceSession.faculty_id.in_(fids),
                            AttendanceSession.created_at >= today_start,
                        )
                    )
                ) or 0

            return {
                "total_students": student_count,
                "total_faculty": faculty_count,
                "active_sessions": active_sessions,
                "avg_attendance": avg_att,
                "defaulters_count": defaulters,
                "today_sessions": today_sessions,
                "total_sections": len(section_ids),
            }

    # ── Attendance trends ────────────────────────────────────────────────
    @staticmethod
    async def get_attendance_trends(ctx: AuthContext, days: int = 14) -> list[dict]:
        factory = _factory()
        async with factory() as session:
            dept_id = ctx.department_id or ""
            fids = await _dept_faculty_ids(session, dept_id)
            if not fids:
                return []

            cutoff = datetime.now(UTC) - timedelta(days=days)

            # Get sessions in department since cutoff
            session_ids_q = (
                scope_select(select(AttendanceSession.id), AttendanceSession).where(
                    AttendanceSession.faculty_id.in_(fids),
                    AttendanceSession.created_at >= cutoff,
                )
            ).subquery()

            result = await session.execute(
                select(
                    func.date(AttendanceSession.created_at).label("day"),
                    func.avg(
                        case(
                            (AttendanceRecord.status == "present", 1.0),
                            else_=0.0,
                        )
                    ).label("avg_pct"),
                )
                .join(AttendanceRecord, AttendanceRecord.session_id == AttendanceSession.id)
                .where(AttendanceSession.id.in_(select(session_ids_q.c.id)))
                .group_by(func.date(AttendanceSession.created_at))
                .order_by(func.date(AttendanceSession.created_at))
            )

            return [{"date": str(r.day), "avg_pct": float(r.avg_pct or 0)} for r in result.all()]

    # ── Students ─────────────────────────────────────────────────────────
    @staticmethod
    async def get_students(ctx: AuthContext, limit: int = 100, offset: int = 0) -> list[dict]:
        factory = _factory()
        async with factory() as session:
            result = await session.execute(
                scope_select(select(StudentProfile, User), StudentProfile)
                .join(User, User.id == StudentProfile.user_id)
                .where(StudentProfile.department_id == (ctx.department_id or ""))
                .order_by(User.name)
                .limit(limit)
                .offset(offset)
            )
            return [
                {
                    "id": str(sp.id),
                    "student_id": sp.user_id,
                    "name": u.name,
                    "email": u.email,
                    "roll_number": sp.roll_number,
                    "section_id": sp.section_id,
                    "year": sp.year,
                    "status": u.auth_status,
                }
                for sp, u in result.all()
            ]

    # ── Faculty ──────────────────────────────────────────────────────────
    @staticmethod
    async def get_faculty(ctx: AuthContext, limit: int = 100, offset: int = 0) -> list[dict]:
        factory = _factory()
        async with factory() as session:
            result = await session.execute(
                scope_select(select(FacultyProfile, User), FacultyProfile)
                .join(User, User.id == FacultyProfile.user_id)
                .where(FacultyProfile.department_id == (ctx.department_id or ""))
                .order_by(User.name)
                .limit(limit)
                .offset(offset)
            )
            return [
                {
                    "id": str(fp.id),
                    "name": u.name,
                    "email": u.email,
                    "employee_id": fp.employee_id,
                    "designation": fp.designation,
                    "status": u.auth_status,
                }
                for fp, u in result.all()
            ]

    # ── Allocations ──────────────────────────────────────────────────────
    @staticmethod
    async def get_allocations(ctx: AuthContext) -> list[dict]:
        factory = _factory()
        async with factory() as session:
            # Get faculty IDs in department
            fids = await _dept_faculty_ids(session, ctx.department_id or "")
            if not fids:
                return []

            result = await session.execute(
                scope_select(select(FacultyAllocation), FacultyAllocation)
                .where(
                    FacultyAllocation.faculty_id.in_(fids),
                    FacultyAllocation.is_active == True,  # noqa: E712
                )
                .order_by(FacultyAllocation.course_code)
            )
            return [
                {
                    "id": fa.id,
                    "faculty_id": fa.faculty_id,
                    "course_code": fa.course_code,
                    "section_id": fa.section_id,
                    "academic_year": fa.academic_year,
                    "semester": fa.semester,
                    "is_primary": fa.is_primary,
                    "is_active": fa.is_active,
                }
                for fa in result.scalars().all()
            ]

    # ── Sessions ─────────────────────────────────────────────────────────
    @staticmethod
    async def get_sessions(ctx: AuthContext, limit: int = 50, offset: int = 0) -> list[dict]:
        factory = _factory()
        async with factory() as session:
            fids = await _dept_faculty_ids(session, ctx.department_id or "")
            if not fids:
                return []

            result = await session.execute(
                scope_select(select(AttendanceSession), AttendanceSession)
                .where(AttendanceSession.faculty_id.in_(fids))
                .order_by(AttendanceSession.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
            return [_session_dict(s) for s in result.scalars().all()]

    @staticmethod
    async def get_active_sessions(ctx: AuthContext) -> list[dict]:
        factory = _factory()
        async with factory() as session:
            fids = await _dept_faculty_ids(session, ctx.department_id or "")
            if not fids:
                return []

            result = await session.execute(
                scope_select(select(AttendanceSession), AttendanceSession)
                .where(
                    AttendanceSession.faculty_id.in_(fids),
                    AttendanceSession.status.in_(["active", "igniting"]),
                )
                .order_by(AttendanceSession.created_at.desc())
            )
            return [_session_dict(s) for s in result.scalars().all()]

    # ── Timetable ────────────────────────────────────────────────────────
    @staticmethod
    async def get_timetable(ctx: AuthContext, week_start: str | None = None) -> list[dict]:
        factory = _factory()
        async with factory() as session:
            from app.models.enrollment import TimetableSlot

            fids = await _dept_faculty_ids(session, ctx.department_id or "")
            if not fids:
                return []

            result = await session.execute(
                scope_select(select(TimetableSlot), TimetableSlot)
                .where(TimetableSlot.faculty_id.in_(fids))
                .order_by(TimetableSlot.day_of_week, TimetableSlot.start_time)
            )
            return [
                {
                    "id": ts.id,
                    "course_code": ts.course_code,
                    "subject_name": ts.course_code,  # courses table join for name
                    "faculty_id": ts.faculty_id,
                    "section_id": ts.section_id,
                    "room_id": ts.room_id,
                    "day_of_week": ts.day_of_week,
                    "start_time": str(ts.start_time),
                    "end_time": str(ts.end_time),
                    "slot_type": ts.slot_type,
                }
                for ts in result.scalars().all()
            ]


# ── Helpers ──────────────────────────────────────────────────────────────


def _factory():
    from app.core.database import get_session_factory

    return get_session_factory()


async def _get_faculty_profile(session, user_id: str):
    from sqlalchemy import select as sel

    result = await session.execute(sel(FacultyProfile).where(FacultyProfile.user_id == user_id))
    return result.scalar_one_or_none()


async def _dept_faculty_ids(session, dept_id: str) -> list[str]:
    result = await session.execute(
        scope_select(select(FacultyProfile.user_id), FacultyProfile).where(FacultyProfile.department_id == dept_id)
    )
    return [r[0] for r in result.all()]


async def _dept_avg_attendance(session, dept_id: str, days: int = 30) -> float:
    cutoff = datetime.now(UTC) - timedelta(days=days)
    fids = await _dept_faculty_ids(session, dept_id)
    if not fids:
        return 0.0

    avg = await session.scalar(
        select(
            func.avg(
                case(
                    (AttendanceRecord.status == "present", 1.0),
                    else_=0.0,
                )
            )
        )
        .join(AttendanceSession, AttendanceSession.id == AttendanceRecord.session_id)
        .where(
            AttendanceSession.faculty_id.in_(fids),
            AttendanceSession.created_at >= cutoff,
        )
    )
    return float((avg or 0) * 100)


async def _dept_defaulters_count(session, dept_id: str) -> int:
    fids = await _dept_faculty_ids(session, dept_id)
    if not fids:
        return 0

    # Students with <75% attendance in department sessions
    subq = (
        scope_select(select(
            AttendanceRecord.student_id,
            func.avg(
                case(
                    (AttendanceRecord.status == "present", 1.0),
                    else_=0.0,
                )
            ).label("pct"),
        ), AttendanceRecord)
        .join(AttendanceSession, AttendanceSession.id == AttendanceRecord.session_id)
        .where(AttendanceSession.faculty_id.in_(fids))
        .group_by(AttendanceRecord.student_id)
        .having(
            func.avg(
                case(
                    (AttendanceRecord.status == "present", 1.0),
                    else_=0.0,
                )
            )
            < 0.75
        )
    ).subquery()

    result = await session.scalar(select(func.count()).select_from(subq))
    return result or 0


def _session_dict(s: AttendanceSession) -> dict:
    return {
        "id": s.id,
        "course_code": s.course_code,
        "subject_name": s.course_code,
        "faculty_id": s.faculty_id,
        "section_id": s.section_id,
        "status": s.status,
        "session_type": s.session_type,
        "started_at": s.started_at.isoformat() if s.started_at else None,
        "created_at": s.created_at.isoformat() if s.created_at else None,
    }
