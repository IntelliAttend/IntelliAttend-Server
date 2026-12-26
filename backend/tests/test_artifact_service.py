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
async def test_url_falls_back_to_signed_content_when_presign_unavailable(db_session, tmp_path):
    await _institution(db_session)
    _ctx()
    artifact = Artifact(
        id="art_c", institution_id="t1", owner_id="u1",
        entity_type="leave_request", entity_id="lr_1", kind="leave_request",
        storage_path="t1/artifacts/leave_request/lr_1/art_c.pdf",
        sha256="abc", mime="application/pdf", size_bytes=5, security_status="CLEAN",
    )
    db_session.add(artifact)
    await db_session.flush()
    store = LocalStore(str(tmp_path / "store"))
    await store.put(artifact.storage_path, b"%PDF-", "application/pdf")
    store.presign = AsyncMock(side_effect=RuntimeError("no presign support"))
    with patch("app.services.storage.artifact_service.get_object_store", return_value=store):
        result = await ArtifactService.get_url(
            db_session, artifact_id="art_c", actor_id="u1", role="faculty"
        )
        assert result["url"].startswith("/api/v1/artifacts/art_c/content?token=")
        token = result["url"].split("token=", 1)[1]
        data, mime = await ArtifactService.read_content(
            db_session, artifact_id="art_c", token=token
        )
    assert data == b"%PDF-"
    assert mime == "application/pdf"

    with patch("app.services.storage.artifact_service.get_object_store", return_value=store):
        with pytest.raises(ArtifactServiceError) as exc:
            await ArtifactService.read_content(db_session, artifact_id="art_c", token="not-a-token")
    assert exc.value.code == "ARTIFACT_LINK_INVALID"
    clear_tenant_context()


@pytest.mark.asyncio
async def test_exam_paper_pdf_artifact_url_is_denied(db_session):
    """Confidential paper PDFs never mint shareable artifact URLs."""
    await _institution(db_session)
    _ctx(role="admin")
    artifact = Artifact(
        id="art_pdf", institution_id="t1", owner_id="u1",
        entity_type="exam_paper_version", entity_id="v1", kind="exam_paper_pdf",
        storage_path="t1/artifacts/exam_paper_version/v1/art_pdf.pdf",
        sha256="abc", mime="application/pdf", size_bytes=10, security_status="CLEAN",
    )
    db_session.add(artifact)
    await db_session.flush()
    store = MagicMock()
    store.presign = AsyncMock(return_value="https://signed.example/art_pdf")
    with patch("app.services.storage.artifact_service.get_object_store", return_value=store):
        with pytest.raises(ArtifactServiceError) as exc:
            await ArtifactService.get_url(
                db_session, artifact_id="art_pdf", actor_id="u1", role="admin"
            )
    assert exc.value.code == "ARTIFACT_FORBIDDEN"
    store.presign.assert_not_awaited()
    clear_tenant_context()


@pytest.mark.asyncio
async def test_exam_paper_pdf_content_token_is_rejected(db_session):
    """A content token can never stream a confidential paper PDF."""
    from app.services.storage.artifact_service import _sign_content_token

    await _institution(db_session)
    _ctx(role="admin")
    artifact = Artifact(
        id="art_pdf2", institution_id="t1", owner_id="u1",
        entity_type="exam_paper_version", entity_id="v1", kind="exam_paper_pdf",
        storage_path="t1/artifacts/exam_paper_version/v1/art_pdf2.pdf",
        sha256="abc", mime="application/pdf", size_bytes=10, security_status="CLEAN",
    )
    db_session.add(artifact)
    await db_session.flush()
    token = _sign_content_token(artifact.id, "t1", 300)
    with patch(
        "app.services.storage.artifact_service.get_object_store",
        return_value=MagicMock(),
    ):
        with pytest.raises(ArtifactServiceError) as exc:
            await ArtifactService.read_content(
                db_session, artifact_id="art_pdf2", token=token
            )
    assert exc.value.code == "ARTIFACT_FORBIDDEN"
    clear_tenant_context()


@pytest.mark.asyncio
async def test_artifact_listing_hides_confidential_pdfs(db_session):
    """Generic listing must not enumerate paper-PDF artifact ids."""
    await _institution(db_session)
    _ctx()
    for artifact_id, kind in (("art_asset", "exam_asset"), ("art_pdf3", "exam_paper_pdf")):
        db_session.add(
            Artifact(
                id=artifact_id, institution_id="t1", owner_id="u1",
                entity_type="exam_paper_version", entity_id="v1", kind=kind,
                storage_path=f"t1/artifacts/exam_paper_version/v1/{artifact_id}.pdf",
                sha256="abc", mime="application/pdf", size_bytes=10,
                security_status="CLEAN",
            )
        )
    await db_session.flush()
    rows = await ArtifactService.list_for_entity(
        db_session, entity_type="exam_paper_version", entity_id="v1"
    )
    assert [row.id for row in rows] == ["art_asset"]
    clear_tenant_context()


@pytest.mark.asyncio
async def test_pdf_logo_uri_embeds_stored_artifact(db_session, tmp_path):
    from app.modules.exam_management import pdf_renderer
    from app.modules.exam_management.service import PdfService

    await _institution(db_session)
    _ctx()
    png = (pdf_renderer.BRANDING_DIR / "college_crest.png").read_bytes()
    artifact = Artifact(
        id="art_logo", institution_id="t1", owner_id="u1",
        entity_type="exam_template", entity_id="tpl_1", kind="exam_asset",
        storage_path="t1/artifacts/exam_template/tpl_1/art_logo.png",
        sha256="abc", mime="image/png", size_bytes=len(png), security_status="CLEAN",
    )
    db_session.add(artifact)
    await db_session.flush()
    store = LocalStore(str(tmp_path / "store"))
    await store.put(artifact.storage_path, png, "image/png")
    design = {
        "header": {
            "left_logo": {
                "artifact_id": "art_logo", "width": 20, "height": 20, "fit": "contain",
            },
            "right_logo": {
                "artifact_id": None, "width": 20, "height": 20, "fit": "contain",
            },
        }
    }
    with patch("app.services.storage.object_store.get_object_store", return_value=store):
        left, right = await PdfService._logo_uris(db_session, design)
    # The uploaded college logo is embedded from the stored bytes, not a URL.
    assert left is not None and left.startswith("data:image/")
    assert right is not None and right.startswith("data:image/")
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
