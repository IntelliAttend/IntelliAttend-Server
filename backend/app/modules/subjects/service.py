import logging
from datetime import UTC

from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.department import Course, Department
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
                    "credits": row.Course.credits,
                }
                for row in rows
            ]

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
