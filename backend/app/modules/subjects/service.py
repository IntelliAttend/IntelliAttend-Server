import logging
from datetime import UTC

from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.tenancy.context import get_required_tenant
from app.core.tenancy.repository import scope_select
from app.core.time import utc_now
from app.models.academic_term import AcademicTerm
from app.models.department import Course, CourseOffering, Department, Program
from app.services.common.cache_invalidator import invalidate_all_hydration

logger = logging.getLogger(__name__)


class SubjectService:
    @staticmethod
    async def list_subjects(resource_ids: set[str] | None = None) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                scope_select(select(Course, Department.name.label("department_name")), Course)
                .outerjoin(Department, Course.department_id == Department.id)
                .where(Course.deleted_at.is_(None))
                .order_by(Course.code)
            )
            if resource_ids:
                stmt = stmt.where(Course.department_id.in_(resource_ids))
            result = await session.execute(stmt)
            rows = result.all()

            offering_rows = (
                await session.execute(
                    scope_select(select(CourseOffering), CourseOffering)
                )
            ).scalars().all()
            by_course: dict[str, list[dict]] = {}
            for off in offering_rows:
                by_course.setdefault(off.course_code, []).append(
                    {
                        "id": off.id,
                        "program_id": off.program_id,
                        "class_level": off.class_level,
                        "term_id": off.term_id,
                        "is_active": off.is_active,
                    }
                )

            return [
                {
                    "id": row.Course.code,
                    "code": row.Course.code,
                    "name": row.Course.name,
                    "short_name": row.Course.short_name,
                    "subject_code": row.Course.code,
                    "subject_name": row.Course.name,
                    "department": row.department_name,
                    "department_id": row.Course.department_id,
                    "regulation_code": row.Course.regulation_code,
                    "credits": row.Course.credits,
                    "offerings": by_course.get(row.Course.code, []),
                }
                for row in rows
            ]

    @staticmethod
    async def _validate_offering(session, tenant_id: str, offering: dict) -> dict:
        """Resolve an offering's scope inside the caller's tenant."""
        program_id = offering.get("program_id") or None
        class_level = str(offering.get("class_level") or "").strip() or None
        term_id = offering.get("term_id") or None
        if program_id:
            row = await session.scalar(
                scope_select(
                    select(Program.id).where(Program.id == program_id), Program
                )
            )
            if row is None:
                raise ValueError("PROGRAM_NOT_FOUND")
        if term_id:
            row = await session.scalar(
                scope_select(
                    select(AcademicTerm.id).where(AcademicTerm.id == term_id),
                    AcademicTerm,
                )
            )
            if row is None:
                raise ValueError("TERM_NOT_FOUND")
        return {
            "institution_id": tenant_id,
            "program_id": program_id,
            "class_level": class_level,
            "term_id": term_id,
        }

    @staticmethod
    async def create_subject(data: dict) -> dict:
        """Create a course in the caller's tenant.

        ``courses.code`` is the primary key, so a code is globally unique;
        a collision is a 409 rather than silently reassigning another
        tenant's course.
        """
        code = str(data.get("code") or "").strip().upper()
        name = str(data.get("name") or "").strip()
        if not code or not name:
            raise ValueError("CODE_AND_NAME_REQUIRED")

        tenant_id = get_required_tenant().tenant_id
        requested_tenant = data.get("institution_id")
        if requested_tenant and str(requested_tenant) != str(tenant_id):
            raise ValueError("TENANT_MISMATCH")

        factory = get_session_factory()
        async with factory() as session:
            exists = (
                await session.execute(select(Course).where(Course.code == code))
            ).scalar_one_or_none()
            if exists is not None:
                raise ValueError("SUBJECT_EXISTS")

            department_id = data.get("department_id") or None
            if department_id:
                department = (
                    await session.execute(
                        scope_select(
                            select(Department).where(Department.id == department_id),
                            Department,
                        )
                    )
                ).scalar_one_or_none()
                if department is None:
                    raise ValueError("DEPARTMENT_NOT_FOUND")

            credits = data.get("credits")
            stamp = utc_now()
            course = Course(
                code=code,
                institution_id=tenant_id,
                name=name,
                short_name=data.get("short_name") or None,
                regulation_code=data.get("regulation_code") or None,
                department_id=department_id,
                credits=int(credits) if credits not in (None, "") else None,
                created_at=stamp,
                updated_at=stamp,
            )
            session.add(course)
            await session.flush()

            offerings = []
            for offering in data.get("offerings") or []:
                if not isinstance(offering, dict):
                    continue
                scope = await SubjectService._validate_offering(session, tenant_id, offering)
                row = CourseOffering(course_code=code, **scope)
                session.add(row)
                await session.flush()
                offerings.append({
                    "id": row.id, "program_id": row.program_id,
                    "class_level": row.class_level, "term_id": row.term_id,
                    "is_active": row.is_active,
                })

            await session.commit()
            return {
                "id": course.code,
                "code": course.code,
                "subject_code": course.code,
                "name": course.name,
                "subject_name": course.name,
                "short_name": course.short_name,
                "regulation_code": course.regulation_code,
                "department_id": course.department_id,
                "credits": course.credits,
                "institution_id": course.institution_id,
                "offerings": offerings,
            }

    @staticmethod
    async def add_offering(code: str, offering: dict) -> dict:
        tenant_id = get_required_tenant().tenant_id
        factory = get_session_factory()
        async with factory() as session:
            course = await session.scalar(
                scope_select(select(Course).where(Course.code == code), Course)
            )
            if course is None:
                raise ValueError("SUBJECT_NOT_FOUND")
            scope = await SubjectService._validate_offering(session, tenant_id, offering)
            row = CourseOffering(course_code=code, **scope)
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return {
                "id": row.id, "program_id": row.program_id,
                "class_level": row.class_level, "term_id": row.term_id,
                "is_active": row.is_active,
            }

    @staticmethod
    async def remove_offering(code: str, offering_id: int) -> None:
        factory = get_session_factory()
        async with factory() as session:
            row = await session.scalar(
                scope_select(
                    select(CourseOffering).where(
                        CourseOffering.id == offering_id,
                        CourseOffering.course_code == code,
                    ),
                    CourseOffering,
                )
            )
            if row is None:
                raise ValueError("OFFERING_NOT_FOUND")
            await session.delete(row)
            await session.commit()

    @staticmethod
    async def get_subject(code: str) -> dict | None:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                scope_select(select(Course, Department.name.label("department_name")), Course)
                .outerjoin(Department, Course.department_id == Department.id)
                .where(Course.code == code, Course.deleted_at.is_(None))
            )
            result = await session.execute(stmt)
            row = result.one_or_none()
            if not row:
                return None
            return {
                "id": row.Course.code,
                "code": row.Course.code,
                "name": row.Course.name,
                "subject_name": row.Course.name,
                "short_name": row.Course.short_name,
                "regulation_code": row.Course.regulation_code,
                "department": row.department_name,
                "department_id": row.Course.department_id,
                "credits": row.Course.credits,
            }

    @staticmethod
    async def update_subject(code: str, data: dict) -> None:
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(Course), Course).where(Course.code == code, Course.deleted_at.is_(None))
            result = await session.execute(stmt)
            course = result.scalar_one_or_none()
            if not course:
                raise ValueError("SUBJECT_NOT_FOUND")

            if "name" in data:
                course.name = data["name"]
            if "department_id" in data:
                course.department_id = data["department_id"]
            if "short_name" in data:
                course.short_name = data["short_name"] or None
            if "regulation_code" in data:
                course.regulation_code = data["regulation_code"] or None
            if "credits" in data:
                course.credits = int(data["credits"])

            await session.commit()

        await invalidate_all_hydration()
        logger.info(
            "Updated subject %s: name=%s dept=%s credits=%s",
            code,
            data.get("name"),
            data.get("department_id"),
            data.get("credits"),
        )

    @staticmethod
    async def delete_subject(code: str) -> None:
        from datetime import datetime, timezone

        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(Course), Course).where(Course.code == code, Course.deleted_at.is_(None))
            result = await session.execute(stmt)
            course = result.scalar_one_or_none()
            if not course:
                raise ValueError("SUBJECT_NOT_FOUND")

            course.deleted_at = datetime.now(UTC)
            await session.commit()

        await invalidate_all_hydration()
        logger.info("Soft-deleted subject %s", code)
