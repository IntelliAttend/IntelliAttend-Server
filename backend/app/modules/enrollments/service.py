import logging

from sqlalchemy import and_, func, select

from app.core.database import get_session_factory
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.models.department import Course, Section
from app.models.enrollment import Enrollment
from app.models.user import User
from app.services.common.hydration_base import invalidate_hydration_cache

logger = logging.getLogger(__name__)

async def _current_academic_year() -> str:
    """The tenant's current academic year, from its own fiscal start month."""
    from app.core.scope import fiscal_year
    from app.core.settings import get_setting

    start_month = int(await get_setting("fiscal_year_start_month"))
    return fiscal_year(start_month=start_month)

class EnrollmentService:
    @staticmethod
    async def list_enrollments(
        limit: int = 100,
        offset: int = 0,
        student_id: str | None = None,
        course_code: str | None = None,
        section_id: str | None = None,
        academic_year: str | None = None,
        semester: str | None = None,
        section_ids: set[str] | None = None,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                scope_select(select(
                    Enrollment.id,
                    Enrollment.student_id,
                    Enrollment.course_code,
                    Enrollment.section_id,
                    Enrollment.academic_year,
                    Enrollment.semester,
                    Enrollment.status,
                    Enrollment.enrolled_at,
                    Enrollment.dropped_at,
                    User.name.label("student_name"),
                    Course.name.label("course_name"),
                    Section.name.label("section_name"),
                ), Enrollment)
                .join(User, Enrollment.student_id == User.id)
                .outerjoin(Course, Enrollment.course_code == Course.code)
                .join(Section, Enrollment.section_id == Section.id)
                .order_by(
                    Enrollment.academic_year.desc(), Enrollment.semester, Enrollment.student_id
                )
            )

            conditions = []
            if student_id:
                conditions.append(Enrollment.student_id == student_id)
            if course_code:
                conditions.append(Enrollment.course_code == course_code)
            if section_id:
                conditions.append(Enrollment.section_id == section_id)
            if academic_year:
                conditions.append(Enrollment.academic_year == academic_year)
            if semester:
                conditions.append(Enrollment.semester == semester)
            if section_ids:
                conditions.append(Enrollment.section_id.in_(section_ids))
            if conditions:
                stmt = stmt.where(and_(*conditions))

            stmt = stmt.offset(offset).limit(limit)
            result = await session.execute(stmt)
            rows = result.all()

            return [
                {
                    "id": row.id,
                    "student_id": row.student_id,
                    "student_name": row.student_name,
                    "course_code": row.course_code,
                    "course_name": row.course_name,
                    "section_id": row.section_id,
                    "section_name": row.section_name,
                    "academic_year": row.academic_year,
                    "semester": row.semester,
                    "status": row.status,
                    "enrolled_at": str(row.enrolled_at) if row.enrolled_at else None,
                    "dropped_at": str(row.dropped_at) if row.dropped_at else None,
                }
                for row in rows
            ]

    @staticmethod
    async def create_enrollment(data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            student_id = data["student_id"]
            course_code = data["course_code"]
            section_id = data["section_id"]
            academic_year = data.get("academic_year") or await _current_academic_year()
            semester = data.get("semester", "Fall")

            user = guard_fetch_or_none(await session.get(User, student_id))
            if not user:
                raise ValueError("STUDENT_NOT_FOUND")

            course = guard_fetch_or_none(await session.get(Course, course_code))
            if not course:
                raise ValueError("COURSE_NOT_FOUND")

            section = guard_fetch_or_none(await session.get(Section, section_id))
            if not section:
                raise ValueError("SECTION_NOT_FOUND")

            existing = await session.execute(
                scope_select(select(Enrollment), Enrollment).where(
                    Enrollment.student_id == student_id,
                    Enrollment.course_code == course_code,
                    Enrollment.section_id == section_id,
                    Enrollment.academic_year == academic_year,
                    Enrollment.semester == semester,
                )
            )
            if existing.scalar_one_or_none():
                raise ValueError("DUPLICATE_ENROLLMENT")

            from app.core.tenancy.repository import stamp_if_context

            enrollment = Enrollment(
                student_id=student_id,
                course_code=course_code,
                section_id=section_id,
                academic_year=academic_year,
                semester=semester,
                status=data.get("status", "active"),
            )
            stamp_if_context(enrollment)
            session.add(enrollment)
            await session.commit()
            await session.refresh(enrollment)

            await invalidate_hydration_cache("student", student_id)
            logger.info(
                "Enrolled %s in %s/%s (%s %s)",
                student_id,
                course_code,
                section_id,
                academic_year,
                semester,
            )

            return {"id": enrollment.id, "student_id": student_id, "course_code": course_code}

    @staticmethod
    async def update_enrollment(enrollment_id: int, data: dict) -> None:
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(Enrollment), Enrollment).where(Enrollment.id == enrollment_id)
            result = await session.execute(stmt)
            enrollment = result.scalar_one_or_none()
            if not enrollment:
                raise ValueError("ENROLLMENT_NOT_FOUND")

            old_student_id = enrollment.student_id

            if "status" in data:
                enrollment.status = data["status"]
            if "section_id" in data:
                enrollment.section_id = data["section_id"]
            if "course_code" in data:
                enrollment.course_code = data["course_code"]
            if "academic_year" in data:
                enrollment.academic_year = data["academic_year"]
            if "semester" in data:
                enrollment.semester = data["semester"]

            await session.commit()
            await invalidate_hydration_cache("student", old_student_id)
            logger.info("Updated enrollment %d for %s", enrollment_id, old_student_id)

    @staticmethod
    async def delete_enrollment(enrollment_id: int) -> None:
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(Enrollment), Enrollment).where(Enrollment.id == enrollment_id)
            result = await session.execute(stmt)
            enrollment = result.scalar_one_or_none()
            if not enrollment:
                raise ValueError("ENROLLMENT_NOT_FOUND")

            student_id = enrollment.student_id
            await session.delete(enrollment)
            await session.commit()
            await invalidate_hydration_cache("student", student_id)
            logger.info("Deleted enrollment %d for %s", enrollment_id, student_id)
