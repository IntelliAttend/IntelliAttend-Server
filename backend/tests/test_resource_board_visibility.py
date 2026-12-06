"""Per-file SmartBoard visibility is driven by institution RBAC grants."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.core.rbac.permissions import Permission
from app.models.resource import Resource
from app.services import resource_service


def _resource() -> Resource:
    return Resource(
        id="r1",
        institution_id="t1",
        faculty_id="faculty-1",
        file_name="heart.pdf",
        storage_path="t1/artifacts/resource/unbound/a1.pdf",
        file_size=10,
        mime_type="application/pdf",
        sha256_hash="abc",
        scope="faculty_private",
        security_status="VERIFIED_SAFE",
        is_active=True,
    )


@pytest.mark.parametrize(
    ("mime", "kind"),
    [
        ("application/pdf", "pdf"),
        (
            "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            "slide",
        ),
        ("image/png", "image"),
        ("text/plain", "download"),
    ],
)
def test_board_render_kind_is_derived_server_side(mime: str, kind: str):
    assert resource_service.board_render_kind_for(mime) == kind


def test_descriptor_rights_come_from_permissions_not_role_names():
    resource = _resource()

    own = resource_service._resource_to_dict(
        resource,
        viewer_id="faculty-1",
        permissions=frozenset(
            {
                Permission.RESOURCE_DELETE_OWN.value,
                Permission.RESOURCE_TOGGLE_BOARD.value,
            }
        ),
    )
    assert own["can_delete"] is True
    assert own["can_toggle"] is True
    assert own["board_visible"] is False
    assert own["board_render_kind"] == "pdf"

    other = resource_service._resource_to_dict(
        resource,
        viewer_id="faculty-2",
        permissions=frozenset(
            {
                Permission.RESOURCE_DELETE_OWN.value,
                Permission.RESOURCE_TOGGLE_BOARD.value,
            }
        ),
    )
    assert other["can_delete"] is False
    assert other["can_toggle"] is False

    admin = resource_service._resource_to_dict(
        resource,
        viewer_id="admin-1",
        permissions=frozenset(
            {
                Permission.RESOURCE_DELETE_ANY.value,
                Permission.RESOURCE_TOGGLE_BOARD_ANY.value,
            }
        ),
    )
    assert admin["can_delete"] is True
    assert admin["can_toggle"] is True


@pytest.mark.asyncio
async def test_visibility_change_denied_without_permission():
    with (
        patch.object(
            resource_service,
            "_get_resource_by_id",
            new=AsyncMock(return_value=_resource()),
        ),
        patch.object(resource_service, "broadcast_resource_event", new=AsyncMock()) as broadcast,
    ):
        result = await resource_service.set_board_visibility(
            "r1", "faculty-1", frozenset(), True
        )

    assert result == {"success": False, "error": "ACCESS_DENIED"}
    broadcast.assert_not_awaited()


@pytest.mark.asyncio
async def test_board_list_requires_board_view_permission():
    result = await resource_service.list_board_visible_resources(
        "t1", "faculty-1", frozenset()
    )
    assert result == []


@pytest.mark.asyncio
async def test_delete_denied_without_ownership_or_permission():
    resource = _resource()
    with patch.object(
        resource_service, "_get_resource_by_id", new=AsyncMock(return_value=resource)
    ):
        result = await resource_service.deactivate_resource(
            "r1", "faculty-2", frozenset()
        )
    assert result == {"success": False, "error": "ACCESS_DENIED"}


def test_admin_permissions_are_seeded_into_role_catalogue():
    from app.core.constants import UserRole
    from app.core.rbac.policies import ROLE_PERMISSIONS

    assert Permission.RESOURCE_TOGGLE_BOARD in ROLE_PERMISSIONS[UserRole.FACULTY]
    assert Permission.RESOURCE_DELETE_OWN in ROLE_PERMISSIONS[UserRole.FACULTY]
    assert Permission.RESOURCE_DELETE_ANY in ROLE_PERMISSIONS[UserRole.ADMIN]
    assert Permission.RESOURCE_BOARD_VIEW in ROLE_PERMISSIONS[UserRole.BOARD]
