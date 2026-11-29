"""Legacy resource uploads now go through the artifact engine."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.core.tenancy.context import clear_tenant_context
from app.services import resource_service


@pytest.mark.asyncio
async def test_resource_upload_stores_through_artifact_service():
    clear_tenant_context()
    artifact = SimpleNamespace(
        storage_path="t1/artifacts/resource/unbound/art_1.pdf",
        sha256="abc",
        security_status="CLEAN",
    )
    with (
        patch.object(
            resource_service, "_find_existing_by_hash", new=AsyncMock(return_value=None)
        ),
        patch(
            "app.services.storage.artifact_service.ArtifactService.upload",
            new=AsyncMock(return_value=artifact),
        ) as upload,
        patch.object(
            resource_service,
            "_create_resource_ledger",
            new=AsyncMock(return_value=SimpleNamespace(id="r1")),
        ) as ledger,
        patch.object(resource_service, "invalidate_resource_cache", new=AsyncMock()),
        patch.object(resource_service, "get_session_factory") as factory,
    ):
        factory.return_value.__aenter__ = AsyncMock()
        factory.return_value.__aexit__ = AsyncMock(return_value=False)
        result = await resource_service.upload_resource(
            institution_id="t1",
            faculty_id="u1",
            file_data=b"data",
            file_name="notes.pdf",
            mime_type="application/pdf",
            scope="college_shared",
        )

    assert result["success"] is True
    assert result["resource_id"] == "r1"
    assert upload.await_args.kwargs["kind"] == "resource"
    assert upload.await_args.kwargs["owner_id"] == "u1"
    assert ledger.await_args.kwargs["storage_path"] == artifact.storage_path
    assert ledger.await_args.kwargs["sha256_hash"] == "abc"
    clear_tenant_context()


@pytest.mark.asyncio
async def test_private_resource_never_dedups_across_owners():
    clear_tenant_context()
    artifact = SimpleNamespace(
        storage_path="t1/artifacts/resource/unbound/art_2.pdf",
        sha256="abc",
        security_status="CLEAN",
    )
    with (
        patch.object(
            resource_service, "_find_existing_by_hash", new=AsyncMock()
        ) as find_existing,
        patch(
            "app.services.storage.artifact_service.ArtifactService.upload",
            new=AsyncMock(return_value=artifact),
        ),
        patch.object(
            resource_service,
            "_create_resource_ledger",
            new=AsyncMock(return_value=SimpleNamespace(id="r2")),
        ),
        patch.object(resource_service, "invalidate_resource_cache", new=AsyncMock()),
        patch.object(resource_service, "get_session_factory") as factory,
    ):
        factory.return_value.__aenter__ = AsyncMock()
        factory.return_value.__aexit__ = AsyncMock(return_value=False)
        await resource_service.upload_resource(
            institution_id="t1",
            faculty_id="u1",
            file_data=b"data",
            file_name="notes.pdf",
            mime_type="application/pdf",
            scope="faculty_private",
        )
    find_existing.assert_not_called()
    clear_tenant_context()
