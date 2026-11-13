"""Principal dashboard service — institution-wide queries."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import case, func, select

from app.core.authorization import AuthContext
from app.core.tenancy.repository import scope_select
from app.models.attendance_session import AttendanceRecord, AttendanceSession
from app.models.department import Department
from app.models.faculty_allocation import FacultyAllocation
from app.models.faculty_profile import FacultyProfile
from app.models.student_profile import StudentProfile
from app.models.user import User


async def _institution_name(institution_id: str | None) -> str:
    """The institution's real display name. Never a literal."""
    if not institution_id:
        return ""
    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.institution import Institution

    factory = get_session_factory()
    async with factory() as session:
        row = (
            await session.execute(
                select(Institution.name).where(Institution.id == institution_id)
            )
        ).scalar_one_or_none()
    return row or ""


class PrincipalService:
    # ── Profile ──────────────────────────────────────────────────────────
    @staticmethod
    async def get_profile(ctx: AuthContext) -> dict:
        return {
            "id": ctx.user_id,
            "name": ctx.name,
            "email": ctx.email,
            "institution_name": await _institution_name(ctx.institution_id),
            "designation": "Principal",
        }

    # ── Dashboard stats ──────────────────────────────────────────────────
    @staticmethod
    async def get_stats(ctx: AuthContext) -> dict:
        factory = _factory()
        async with factory() as session:
            inst_id = ctx.institution_id or ""

            student_count = (
                await session.scalar(
                    select(func.count())
                    .select_from(StudentProfile)
                    .join(User, User.id == StudentProfile.user_id)
                    .where(User.institution_id == inst_id)
                )
            ) or 0

            faculty_count = (
                await session.scalar(
                    select(func.count())
                    .select_from(FacultyProfile)
                    .join(User, User.id == FacultyProfile.user_id)
                    .where(User.institution_id == inst_id)
                )
            ) or 0

            dept_count = (
                await session.scalar(
                    select(func.count())
                    .select_from(Department)
                    .where(Department.institution_id == inst_id)
                )
            ) or 0

            # Active sessions
            active_sessions = (
                await session.scalar(
                    select(func.count())
                    .select_from(AttendanceSession)
                    .where(
                        AttendanceSession.institution_id == inst_id,
                        AttendanceSession.status.in_(["active", "igniting"]),
                    )
                )
            ) or 0

            # Average attendance (last 30 days)
            avg_att = await _inst_avg_attendance(session, inst_id, days=30)

            # Defaulters
            defaulters = await _inst_defaulters_count(session, inst_id)

            # Today's sessions
            today = datetime.now(UTC).date()
            today_start = datetime.combine(today, datetime.min.time())
            today_sessions = (
                await session.scalar(
                    select(func.count())
                    .select_from(AttendanceSession)
                    .where(
                        AttendanceSession.institution_id == inst_id,
                        AttendanceSession.created_at >= today_start,
                    )
                )
            ) or 0

            # Sections
            sections = await session.execute(
                scope_select(select(FacultyAllocation.section_id), FacultyAllocation)
                .where(FacultyAllocation.is_active == True)  # noqa: E712
                .distinct()
            )

            return {
                "total_students": student_count,
                "total_faculty": faculty_count,
                "total_departments": dept_count,
                "active_sessions": active_sessions,
                "avg_attendance": avg_att,
                "defaulters_count": defaulters,
                "today_sessions": today_sessions,
                "total_sections": len(sections.all()),
            }

    # ── Attendance trends ────────────────────────────────────────────────
    @staticmethod
    async def get_attendance_trends(ctx: AuthContext, days: int = 14) -> list[dict]:
        factory = _factory()
        async with factory() as session:
            inst_id = ctx.institution_id or ""

            cutoff = datetime.now(UTC) - timedelta(days=days)

            session_ids_q = (
                scope_select(select(AttendanceSession.id), AttendanceSession).where(
                    AttendanceSession.institution_id == inst_id,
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

    # ── Departments overview ─────────────────────────────────────────────
    @staticmethod
    async def get_departments(ctx: AuthContext) -> list[dict]:
        factory = _factory()
        async with factory() as session:
            inst_id = ctx.institution_id or ""

            depts = await session.execute(
                scope_select(select(Department), Department).where(Department.institution_id == inst_id)
            )
            dept_list = depts.scalars().all()

            result = []
            for dept in dept_list:
                # Student count
                sc = (
                    await session.scalar(
                        select(func.count())
                        .select_from(StudentProfile)
                        .where(StudentProfile.department_id == dept.id)
                    )
                ) or 0

                # Faculty count
                fc = (
                    await session.scalar(
                        select(func.count())
                        .select_from(FacultyProfile)
                        .where(FacultyProfile.department_id == dept.id)
                    )
                ) or 0

                # Avg attendance for this dept
                avg = await _dept_avg_att(session, dept.id)

                # Defaulters
                defCount = await _dept_defaulter_count(session, dept.id)

                result.append(
                    {
                        "id": dept.id,
                        "name": dept.name,
                        "code": dept.code,
                        "total_students": sc,
                        "total_faculty": fc,
                        "avg_attendance": avg,
                        "defaulters_count": defCount,
                    }
                )
            return result

    # ── Students ─────────────────────────────────────────────────────────
    @staticmethod
    async def get_students(ctx: AuthContext, limit: int = 100, offset: int = 0) -> list[dict]:
        factory = _factory()
        async with factory() as session:
            result = await session.execute(
                scope_select(select(StudentProfile, User, Department), StudentProfile)
                .join(User, User.id == StudentProfile.user_id)
                .outerjoin(Department, Department.id == StudentProfile.department_id)
                .where(User.institution_id == (ctx.institution_id or ""))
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
                    "department_id": sp.department_id,
                    "department": d.name if d else None,
                    "section_id": sp.section_id,
                    "year": sp.year,
                    "status": u.auth_status,
                }
                for sp, u, d in result.all()
            ]

    # ── Faculty ──────────────────────────────────────────────────────────
    @staticmethod
    async def get_faculty(ctx: AuthContext, limit: int = 100, offset: int = 0) -> list[dict]:
        factory = _factory()
        async with factory() as session:
            result = await session.execute(
                scope_select(select(FacultyProfile, User, Department), FacultyProfile)
                .join(User, User.id == FacultyProfile.user_id)
                .outerjoin(Department, Department.id == FacultyProfile.department_id)
                .where(User.institution_id == (ctx.institution_id or ""))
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
                    "department_id": fp.department_id,
                    "department": d.name if d else None,
                    "designation": fp.designation,
                    "status": u.auth_status,
                }
                for fp, u, d in result.all()
            ]

    # ── Sessions ─────────────────────────────────────────────────────────
    @staticmethod
    async def get_sessions(ctx: AuthContext, limit: int = 50, offset: int = 0) -> list[dict]:
        factory = _factory()
        async with factory() as session:
            result = await session.execute(
                scope_select(select(AttendanceSession), AttendanceSession)
                .where(AttendanceSession.institution_id == (ctx.institution_id or ""))
                .order_by(AttendanceSession.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
            return [_session_dict(s) for s in result.scalars().all()]

    @staticmethod
    async def get_active_sessions(ctx: AuthContext) -> list[dict]:
        factory = _factory()
        async with factory() as session:
            result = await session.execute(
                scope_select(select(AttendanceSession), AttendanceSession)
                .where(
                    AttendanceSession.institution_id == (ctx.institution_id or ""),
                    AttendanceSession.status.in_(["active", "igniting"]),
                )
                .order_by(AttendanceSession.created_at.desc())
            )
            return [_session_dict(s) for s in result.scalars().all()]

    # ── Security events ──────────────────────────────────────────────────
    @staticmethod
    async def get_security_events(ctx: AuthContext, limit: int = 50) -> list[dict]:
        factory = _factory()
        async with factory() as session:
            from sqlalchemy import text

            result = await session.execute(
                text(
                    "SELECT id, event_type, severity, user_id, ip_address, "
                    "event_metadata, timestamp FROM security_events "
                    "WHERE institution_id = :inst ORDER BY timestamp DESC LIMIT :lim"
                ),
                {"inst": ctx.institution_id or "", "lim": limit},
            )
            return [
                {
                    "event_id": str(r.id),
                    "actor_id": r.user_id or "",
                    "action_type": r.event_type,
                    "resource": "security",
                    "description": r.severity,
                    "created_at": r.timestamp.isoformat() if r.timestamp else None,
                    "resolved": False,
                }
                for r in result.all()
            ]


# ── Helpers ──────────────────────────────────────────────────────────────


def _factory():
    from app.core.database import get_session_factory

    return get_session_factory()


async def _inst_avg_attendance(session, inst_id: str, days: int = 30) -> float:
    cutoff = datetime.now(UTC) - timedelta(days=days)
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
            AttendanceSession.institution_id == inst_id,
            AttendanceSession.created_at >= cutoff,
        )
    )
    return float((avg or 0) * 100)


async def _inst_defaulters_count(session, inst_id: str) -> int:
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
        .where(AttendanceSession.institution_id == inst_id)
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


async def _dept_avg_att(session, dept_id: str) -> float:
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
        .join(StudentProfile, StudentProfile.user_id == AttendanceRecord.student_id)
        .where(StudentProfile.department_id == dept_id)
    )
    return float((avg or 0) * 100)


async def _dept_defaulter_count(session, dept_id: str) -> int:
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
        .join(StudentProfile, StudentProfile.user_id == AttendanceRecord.student_id)
        .where(StudentProfile.department_id == dept_id)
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
