"""Onboarding asset upload: explicit tenant, MIME/magic bytes, locked guard."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core.tenancy.artifact_policy import ArtifactPolicyError, validate_upload
from app.core.tenancy.context import clear_tenant_context
from app.models.institution import Institution
from app.services.storage import artifact_service
from app.services.storage.artifact_service import ArtifactService, ArtifactServiceError

ROUTER = (
    Path(__file__).resolve().parents[2]
    / "app" / "modules" / "platform" / "router.py"
).read_text(encoding="utf-8")


@pytest.fixture
def store_stub(monkeypatch):
    monkeypatch.setattr(
        artifact_service, "get_object_store",
        lambda: SimpleNamespace(put=AsyncMock()),
    )


async def _institution(session, tenant_id: str) -> None:
    session.add(Institution(
        id=tenant_id, name="Tenant", slug=tenant_id, timezone="UTC",
        isolation_mode="pool", status="provisioning", legal_name="", display_name="",
        country="IN", fiscal_year_start_month=4, progression_rule="annual_grade",
        entitlement_version=1,
    ))
    await session.flush()


@pytest.mark.asyncio
async def test_explicit_tenant_override_needs_no_request_context(db_session, store_stub):
    clear_tenant_context()
    await _institution(db_session, "asset-tenant")
    artifact = await ArtifactService.upload(
        db_session, data=b"\x89PNG\r\n\x1a\npayload",
        file_name="logo.png", mime_type="image/png",
        kind="onboarding_logo", entity_type="onboarding",
        owner_id="operator", institution_id="asset-tenant", actor_id="operator",
    )
    assert artifact.institution_id == "asset-tenant"
    assert artifact.sha256


def test_magic_bytes_are_enforced_for_onboarding_kinds():
    with pytest.raises(ArtifactPolicyError) as exc:
        validate_upload("onboarding_logo", "logo.png", "image/png", 16, b"not-a-png")
    assert exc.value.code == "MAGIC_MISMATCH"
    policy, ext = validate_upload(
        "onboarding_contract", "dpa.pdf", "application/pdf", 8, b"%PDF-1.4"
    )
    assert ext == ".pdf" and policy.module == "admin_console"


@pytest.mark.asyncio
async def test_magic_mismatch_is_rejected_before_storage(db_session, store_stub):
    await _institution(db_session, "asset-bad")
    with pytest.raises(ArtifactServiceError) as exc:
        await ArtifactService.upload(
            db_session, data=b"not-a-png", file_name="logo.png",
            mime_type="image/png", kind="onboarding_logo", entity_type="onboarding",
            owner_id="operator", institution_id="asset-bad", actor_id="operator",
        )
    assert exc.value.code == "MAGIC_MISMATCH"


def test_asset_endpoint_blocks_after_lock():
    assert '"/api/v1/platform/setup/assets"' in ROUTER
    assert '"error_code": "ONBOARDING_LOCKED"' in ROUTER
