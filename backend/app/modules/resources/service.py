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
        subject_code: str | None = None,
        permissions: frozenset[str] | set[str] = frozenset(),
    ) -> dict[str, Any]:
        return await resource_service.upload_resource(
            institution_id=institution_id,
            faculty_id=faculty_id,
            file_data=file_data,
            file_name=file_name,
            mime_type=mime_type,
            scope=scope,
            allowed_sections=allowed_sections,
            subject_code=subject_code,
            permissions=frozenset(permissions),
        )

    @staticmethod
    async def get_presigned_url(resource_id: str, faculty_id: str) -> dict[str, Any]:
        return await resource_service.get_presigned_url_for_resource(
            resource_id=resource_id,
            faculty_id=faculty_id,
        )

    @staticmethod
    async def list_my_resources(
        faculty_id: str, permissions: frozenset[str] | set[str] = frozenset()
    ) -> list[dict[str, Any]]:
        return await resource_service.list_faculty_resources(
            faculty_id=faculty_id,
            scope="faculty_private",
            permissions=frozenset(permissions),
        )

    @staticmethod
    async def list_college_resources(
        institution_id: str,
        faculty_id: str | None = None,
        permissions: frozenset[str] | set[str] = frozenset(),
    ) -> list[dict[str, Any]]:
        return await resource_service.list_college_resources(
            institution_id=institution_id,
            faculty_id=faculty_id,
            permissions=frozenset(permissions),
        )

    @staticmethod
    async def delete(
        resource_id: str,
        faculty_id: str,
        permissions: frozenset[str] | set[str] = frozenset(),
        actor_id: str | None = None,
    ) -> dict[str, Any]:
        return await resource_service.deactivate_resource(
            resource_id=resource_id,
            faculty_id=faculty_id,
            permissions=frozenset(permissions),
            actor_id=actor_id or faculty_id,
        )

    @staticmethod
    async def set_board_visibility(
        resource_id: str,
        actor_id: str,
        permissions: frozenset[str] | set[str],
        enabled: bool,
    ) -> dict[str, Any]:
        return await resource_service.set_board_visibility(
            resource_id=resource_id,
            actor_id=actor_id,
            permissions=frozenset(permissions),
            enabled=enabled,
        )

    @staticmethod
    async def board_visible_resources(
        institution_id: str,
        faculty_id: str,
        permissions: frozenset[str] | set[str],
    ) -> list[dict[str, Any]]:
        return await resource_service.list_board_visible_resources(
            institution_id=institution_id,
            faculty_id=faculty_id,
            permissions=frozenset(permissions),
        )

    @staticmethod
    async def push_to_session(
        resource_id: str,
        session_id: str,
        faculty_id: str,
    ) -> dict[str, Any]:
        return await resource_service.push_resource_to_session(
            resource_id=resource_id,
            session_id=session_id,
            faculty_id=faculty_id,
        )

    @staticmethod
    async def push_to_section(
        resource_id: str,
        section_id: str,
        faculty_id: str,
    ) -> dict[str, Any]:
        return await resource_service.push_resource_to_section(
            resource_id=resource_id,
            section_id=section_id,
            faculty_id=faculty_id,
        )

    @staticmethod
    async def push_to_current_smartboard(
        resource_id: str,
        faculty_id: str,
    ) -> dict[str, Any]:
        return await resource_service.push_resource_to_current_smartboard(
            resource_id=resource_id,
            faculty_id=faculty_id,
        )

    @staticmethod
    async def admin_list_all(
        institution_id: str,
        scope: str | None = None,
        is_active: bool | None = None,
        subject_code: str | None = None,
        faculty_id: str | None = None,
        permissions: frozenset[str] | set[str] = frozenset(),
    ) -> list[dict[str, Any]]:
        return await resource_service.admin_list_all_resources(
            institution_id=institution_id,
            scope=scope,
            is_active=is_active,
            subject_code=subject_code,
            faculty_id=faculty_id,
            permissions=frozenset(permissions),
        )

    @staticmethod
    async def admin_restore(
        resource_id: str, actor_id: str | None = None
    ) -> dict[str, Any]:
        return await resource_service.restore_resource(
            resource_id=resource_id, actor_id=actor_id
        )

    @staticmethod
    async def admin_hard_delete(
        resource_id: str, actor_id: str | None = None
    ) -> dict[str, Any]:
        return await resource_service.hard_delete_resource(
            resource_id=resource_id, actor_id=actor_id
        )
