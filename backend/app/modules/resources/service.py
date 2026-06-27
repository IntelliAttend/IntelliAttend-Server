import logging
from typing import Any

from app.services import resource_service

logger = logging.getLogger(__name__)


class ResourceService:

    @staticmethod
    async def upload(
        institution_id: str,
        faculty_id: str,
        file_data: bytes,
        file_name: str,
        mime_type: str,
        scope: str = "faculty_private",
        allowed_sections: list[str] | None = None,
    ) -> dict[str, Any]:
        return await resource_service.upload_resource(
            institution_id=institution_id,
            faculty_id=faculty_id,
            file_data=file_data,
            file_name=file_name,
            mime_type=mime_type,
            scope=scope,
            allowed_sections=allowed_sections,
        )

    @staticmethod
    async def get_presigned_url(resource_id: str, faculty_id: str) -> dict[str, Any]:
        return await resource_service.get_presigned_url_for_resource(
            resource_id=resource_id, faculty_id=faculty_id,
        )

    @staticmethod
    async def list_my_resources(faculty_id: str) -> list[dict[str, Any]]:
        return await resource_service.list_faculty_resources(
            faculty_id=faculty_id, scope="faculty_private",
        )

    @staticmethod
    async def list_college_resources(institution_id: str) -> list[dict[str, Any]]:
        return await resource_service.list_college_resources(
            institution_id=institution_id,
        )

    @staticmethod
    async def delete(resource_id: str, faculty_id: str) -> dict[str, Any]:
        return await resource_service.deactivate_resource(
            resource_id=resource_id, faculty_id=faculty_id,
        )

    @staticmethod
    async def push_to_session(
        resource_id: str, session_id: str, faculty_id: str,
    ) -> dict[str, Any]:
        return await resource_service.push_resource_to_session(
            resource_id=resource_id, session_id=session_id, faculty_id=faculty_id,
        )

    @staticmethod
    async def push_to_section(
        resource_id: str, section_id: str, faculty_id: str,
    ) -> dict[str, Any]:
        return await resource_service.push_resource_to_section(
            resource_id=resource_id, section_id=section_id, faculty_id=faculty_id,
        )
