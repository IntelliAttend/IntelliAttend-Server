"""Artifact tenancy boundaries — the ledger is the boundary, not the key."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.tenancy.context import (
    TenantContext,
    clear_tenant_context,
    set_platform_context,
    set_tenant_context,
)
from app.models.artifact import Artifact, ArtifactUsage  # noqa: F401
from app.models.institution import Institution
from app.services.storage.artifact_service import ArtifactService, ArtifactServiceError
from app.services.storage.object_store import InvalidObjectKeyError, validate_key


def _make_artifact(session):
    session.add(Institution(id="t1", slug="test-one", name="One", timezone="UTC"))
    artifact = Artifact(
        id="art_1", institution_id="t1", owner_id="u1",
        entity_type="leave_request", entity_id="lr_1", kind="leave_request",
        storage_path="t1/artifacts/leave_request/lr_1/art_1.pdf",
        sha256="abc", mime="application/pdf", size_bytes=10, security_status="CLEAN",
    )
    session.add(artifact)
    return artifact


@pytest.mark.asyncio
async def test_cross_tenant_read_is_not_found(db_session):
    _make_artifact(db_session)
    await db_session.flush()
    set_tenant_context(TenantContext(tenant_id="t2", user_id="u2", role="faculty"))
    with pytest.raises(ArtifactServiceError) as exc:
        await ArtifactService.get_for_read(
            db_session, artifact_id="art_1", actor_id="u2", role="faculty"
        )
    assert exc.value.code == "ARTIFACT_NOT_FOUND"
    clear_tenant_context()


@pytest.mark.asyncio
async def test_wrong_owner_is_forbidden(db_session):
    _make_artifact(db_session)
    await db_session.flush()
    set_tenant_context(TenantContext(tenant_id="t1", user_id="u2", role="student"))
    with pytest.raises(ArtifactServiceError) as exc:
        await ArtifactService.get_for_read(
            db_session, artifact_id="art_1", actor_id="u2", role="student"
        )
    assert exc.value.code == "ARTIFACT_FORBIDDEN"
    clear_tenant_context()


@pytest.mark.asyncio
async def test_no_context_fails_closed(db_session):
    _make_artifact(db_session)
    await db_session.flush()
    clear_tenant_context()
    with pytest.raises(ArtifactServiceError) as exc:
        await ArtifactService.get_for_read(
            db_session, artifact_id="art_1", actor_id="u1", role="admin"
        )
    assert exc.value.code == "TENANT_CONTEXT_MISSING"


@pytest.mark.asyncio
async def test_presign_uses_row_key_not_a_caller_key(db_session):
    _make_artifact(db_session)
    await db_session.flush()
    set_tenant_context(TenantContext(tenant_id="t1", user_id="u1", role="faculty"))
    store = MagicMock()
    store.presign = AsyncMock(return_value="https://signed")
    with patch("app.services.storage.artifact_service.get_object_store", return_value=store):
        result = await ArtifactService.get_url(
            db_session, artifact_id="art_1", actor_id="u1", role="faculty"
        )
    signed_key = store.presign.await_args.args[0]
    assert signed_key == "t1/artifacts/leave_request/lr_1/art_1.pdf"
    assert result["expires_in"] == 300
    clear_tenant_context()


@pytest.mark.parametrize("key", ["../t2/x.pdf", "/absolute/x", "a//b", "a\\b", ""])
def test_invalid_object_keys_are_rejected(key):
    with pytest.raises(InvalidObjectKeyError):
        validate_key(key)


@pytest.mark.asyncio
async def test_purge_unbound_uses_platform_context(db_session):
    await db_session.flush()
    set_platform_context(user_id="sweeper")
    with patch(
        "app.services.storage.artifact_service.get_object_store"
    ) as factory:
        factory.return_value.delete = AsyncMock(return_value=True)
        count = await ArtifactService.purge_unbound(db_session, older_than_hours=-1)
    assert count == 0
    clear_tenant_context()
