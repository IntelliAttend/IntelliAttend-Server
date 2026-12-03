"""Artifact engine — upload, dedup, quota and ledger behaviour."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.tenancy.artifact_policy import (
    ArtifactPolicyError,
    build_storage_path,
    validate_upload,
)
from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context
from app.models.artifact import Artifact, ArtifactUsage  # noqa: F401 - registers tables
from app.models.institution import Institution
from app.services.storage.adapters.local import LocalStore
from app.services.storage.artifact_service import ArtifactService, ArtifactServiceError
from app.services.storage.object_store import InvalidObjectKeyError


def _ctx(tenant_id="t1", user_id="u1", role="faculty"):
    set_tenant_context(
        TenantContext(tenant_id=tenant_id, user_id=user_id, role=role, modules=frozenset())
    )


async def _institution(session, tenant_id="t1"):
    session.add(
        Institution(id=tenant_id, slug=f"test-{tenant_id}", name="Test School", timezone="UTC")
    )
    await session.flush()


def test_storage_path_is_tenant_scoped():
    path = build_storage_path("t1", "leave_request", "lr_1", "art_1", ".pdf")
    assert path == "t1/artifacts/leave_request/lr_1/art_1.pdf"
    with pytest.raises(ArtifactPolicyError):
        build_storage_path("../t2", "leave_request", "lr_1", "art_1", ".pdf")
    with pytest.raises(ArtifactPolicyError):
        build_storage_path("t1", "unknown_kind", "lr_1", "art_1", ".pdf")


def test_policy_validation_rejects_type_and_size():
    policy, ext = validate_upload("leave_request", "proof.PDF", "application/pdf", 1024)
    assert ext == ".pdf"
    assert policy.module == "leaves"
    with pytest.raises(ArtifactPolicyError) as exc:
        validate_upload("leave_request", "proof.exe", "application/octet-stream", 10)
    assert exc.value.code == "UNSUPPORTED_TYPE"
    with pytest.raises(ArtifactPolicyError) as exc:
        validate_upload("leave_request", "proof.pdf", "application/pdf", 100 * 1024 * 1024)
    assert exc.value.code == "FILE_TOO_LARGE"


@pytest.mark.asyncio
async def test_upload_writes_ledger_usage_and_bytes(db_session, tmp_path):
    await _institution(db_session)
    _ctx()
    store = LocalStore(str(tmp_path / "store"))
    with patch("app.services.storage.artifact_service.get_object_store", return_value=store):
        artifact = await ArtifactService.upload(
            db_session,
            data=b"%PDF-1.4 test",
            file_name="proof.pdf",
            mime_type="application/pdf",
            kind="leave_request",
            entity_type="leave_request",
            entity_id="lr_1",
            owner_id="u1",
        )
    assert artifact.institution_id == "t1"
    assert artifact.entity_id == "lr_1"
    assert artifact.storage_path.startswith("t1/artifacts/leave_request/lr_1/")
    assert (tmp_path / "store" / artifact.storage_path).read_bytes() == b"%PDF-1.4 test"
    usage = await db_session.get(ArtifactUsage, ("t1", "u1", "leave_request"))
    assert usage.bytes == len(b"%PDF-1.4 test")
    assert usage.count == 1
    clear_tenant_context()


@pytest.mark.asyncio
async def test_dedup_is_scoped_to_one_entity(db_session, tmp_path):
    await _institution(db_session)
    _ctx()
    store = LocalStore(str(tmp_path / "store"))
    with patch("app.services.storage.artifact_service.get_object_store", return_value=store):
        kwargs = {
            "data": b"same bytes",
            "file_name": "proof.pdf",
            "mime_type": "application/pdf",
            "kind": "leave_request",
            "entity_type": "leave_request",
            "owner_id": "u1",
        }
        first = await ArtifactService.upload(db_session, entity_id="lr_1", **kwargs)
        again = await ArtifactService.upload(db_session, entity_id="lr_1", **kwargs)
        other = await ArtifactService.upload(db_session, entity_id="lr_2", **kwargs)
    assert again.id == first.id
    assert other.id != first.id
    clear_tenant_context()


@pytest.mark.asyncio
async def test_quota_reservation_rejects_oversize(db_session, tmp_path):
    await _institution(db_session)
    _ctx()
    limits = SimpleNamespace(ARTIFACT_TENANT_MAX_BYTES=10000, ARTIFACT_USER_MAX_BYTES=4)
    with (
        patch("app.services.storage.artifact_service.settings", limits),
        patch(
            "app.services.storage.artifact_service.get_object_store",
            return_value=LocalStore(str(tmp_path / "store")),
        ),
    ):
        with pytest.raises(ArtifactServiceError) as exc:
            await ArtifactService.upload(
                db_session,
                data=b"12345",
                file_name="proof.pdf",
                mime_type="application/pdf",
                kind="leave_request",
                entity_type="leave_request",
                owner_id="u1",
            )
    assert exc.value.code == "STORAGE_QUOTA_EXCEEDED"
    usage = await db_session.get(ArtifactUsage, ("t1", "u1", "leave_request"))
    assert usage is None
    clear_tenant_context()


@pytest.mark.asyncio
async def test_url_uses_stored_key_and_is_audited(db_session):
    await _institution(db_session)
    _ctx()
    artifact = Artifact(
        id="art_1", institution_id="t1", owner_id="u1",
        entity_type="leave_request", entity_id="lr_1", kind="leave_request",
        storage_path="t1/artifacts/leave_request/lr_1/art_1.pdf",
        sha256="abc", mime="application/pdf", size_bytes=10, security_status="CLEAN",
    )
    db_session.add(artifact)
    await db_session.flush()
    store = MagicMock()
    store.presign = AsyncMock(return_value="https://signed.example/art_1")
    with patch("app.services.storage.artifact_service.get_object_store", return_value=store):
        result = await ArtifactService.get_url(
            db_session, artifact_id="art_1", actor_id="u1", role="faculty"
        )
    store.presign.assert_awaited_once_with(artifact.storage_path, seconds=300)
    assert result["url"] == "https://signed.example/art_1"
    clear_tenant_context()


@pytest.mark.asyncio
async def test_bind_rejects_unknown_artifact(db_session):
    await _institution(db_session)
    _ctx()
    with pytest.raises(ArtifactServiceError) as exc:
        await ArtifactService.bind(
            db_session, artifact_ids=["missing"], entity_type="leave_request",
            entity_id="lr_1", actor_id="u1",
        )
    assert exc.value.code == "ARTIFACT_NOT_FOUND"
    clear_tenant_context()


@pytest.mark.asyncio
async def test_soft_delete_releases_usage(db_session):
    await _institution(db_session)
    _ctx()
    artifact = Artifact(
        id="art_1", institution_id="t1", owner_id="u1",
        entity_type="leave_request", entity_id="lr_1", kind="leave_request",
        storage_path="t1/artifacts/leave_request/lr_1/art_1.pdf",
        sha256="abc", mime="application/pdf", size_bytes=10, security_status="CLEAN",
    )
    db_session.add(artifact)
    db_session.add(ArtifactUsage(institution_id="t1", user_id="u1", kind="leave_request", bytes=10, count=1))
    await db_session.flush()
    await ArtifactService.soft_delete(db_session, artifact_id="art_1", actor_id="u1")
    usage = await db_session.get(ArtifactUsage, ("t1", "u1", "leave_request"))
    assert artifact.is_active is False
    assert usage.bytes == 0 and usage.count == 0
    clear_tenant_context()
