import logging
from typing import Any

from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.enrollment import Enrollment
from app.models.resource import Resource
from app.services.resource_service import get_resources_for_sections
from app.services.storage.r2_client import generate_presigned_url

logger = logging.getLogger(__name__)


class StudentResourceService:
    @staticmethod
    async def list_resources(student_id: str, institution_id: str) -> list[dict[str, Any]]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(Enrollment.section_id), Enrollment).where(
                Enrollment.student_id == student_id,
                Enrollment.status == "active",
            )
            result = await session.execute(stmt)
            section_ids = list({row[0] for row in result})

        if not section_ids:
            return []

        return await get_resources_for_sections(
            institution_id=institution_id,
            section_ids=section_ids,
        )

    @staticmethod
    async def get_presigned_url(
        resource_id: str,
        student_id: str,
        institution_id: str,
    ) -> dict[str, Any]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(Enrollment.section_id), Enrollment).where(
                Enrollment.student_id == student_id,
                Enrollment.status == "active",
            )
            result = await session.execute(stmt)
            enrolled_sections = {row[0] for row in result}

            r_stmt = scope_select(select(Resource), Resource).where(Resource.id == resource_id)
            r_result = await session.execute(r_stmt)
            resource = r_result.scalar_one_or_none()

        if not resource:
            return {"success": False, "error": "RESOURCE_NOT_FOUND"}
        if not resource.is_active:
            return {"success": False, "error": "RESOURCE_INACTIVE"}

        if resource.scope == "faculty_private":
            return {"success": False, "error": "ACCESS_DENIED"}

        if resource.allowed_sections:
            allowed = {s.strip() for s in resource.allowed_sections.split(",")}
            if not allowed.intersection(enrolled_sections):
                return {"success": False, "error": "ACCESS_DENIED"}

        url = await generate_presigned_url(resource.storage_path)
        if not url:
            return {"success": False, "error": "URL_GENERATION_FAILED"}
        return {
            "success": True,
            "url": url,
            "resource_id": resource.id,
            "file_name": resource.file_name,
            "mime_type": resource.mime_type,
            "expires_in": 3600,
        }
