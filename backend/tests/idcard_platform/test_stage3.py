"""Stage 3: feature enforcement, signed QR invalidation, workflow presets."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import jwt
import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.core.config import settings
from app.core.database import get_session
from app.models.base import Base
from app.models.id_card import IdCardDomain, IdCardOrder, IdCardTemplate
from app.models.idcard_platform import (
    IdcardFeatureCatalog,
    IdcardInstitutionFeature,
    IdcardQrConfiguration,
    IdcardWorkflowPreset,
)
from app.models.institution import Institution
from app.models.platform_admin import PlatformAdmin
from app.modules.id_cards.router import router as idcards_router
from app.modules.idcard_platform import governance, qr, service
from app.modules.idcard_platform.features import ensure_feature, feature_enabled
from app.modules.idcard_platform.schemas import QrConfigCreate, WorkflowPresetCreate


@pytest_asyncio.fixture
async def stage3_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(Institution(id="mrcet", name="MRCET", code="MRCET", slug="mrcet",
                                timezone="Asia/Kolkata"))
        session.add(Institution(id="other", name="Other College", code="OTHER", slug="other",
                                timezone="Asia/Kolkata"))
        session.add(PlatformAdmin(id="pa1", email="ops@x.com", firebase_uid="uid-1", name="Ops"))
        for code, name, category in (
            ("booking", "Card booking", "Workflow"),
            ("approval", "Approval workflow", "Workflow"),
            ("auto_generation", "Card generation and issue", "Workflow"),
            ("qr", "Signed QR codes", "Security"),
            ("rfid", "RFID credentials", "RFID"),
            ("block_suspend", "Block, suspend and revoke", "Workflow"),
            ("replacement", "Card replacement", "Workflow"),
            ("bulk_issue", "Bulk issuing", "Operations"),
            ("print_download", "Printing and download", "Operations"),
        ):
            session.add(IdcardFeatureCatalog(id=f"feat_{code}", feature_code=code,
                                             name=name, category=category,
                                             enabled=True, configurable=True))
        session.add(IdcardQrConfiguration(
            id="qr_default_v1", config_key="DEFAULT", version=1, status="PUBLISHED",
            config={"expiry_seconds": 300, "payload_type": "SIGNED_TOKEN",
                    "exposed_fields": ["institution_name", "status"]},
            published_at=datetime.now(UTC), published_by="migration",
        ))
        session.add(IdcardWorkflowPreset(
            id="wf_basic_v1", code="BASIC_ISSUE", name="Basic", version=1, status="PUBLISHED",
            config={"approval_required": True}, published_at=datetime.now(UTC),
            published_by="migration",
        ))
        await session.commit()
        yield factory
    await engine.dispose()


def _platform_ctx():
    return SimpleNamespace(user_id="pa1", email="ops@x.com", role="super_admin", institution_id=None)


def _tenant_ctx(institution_id="mrcet"):
    return SimpleNamespace(user_id="admin-1", email="admin@x.com", role="admin",
                           institution_id=institution_id)


def _tenant_app(factory, ctx):
    app = FastAPI()
    app.include_router(idcards_router)

    async def _session():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_session] = _session

    async def _fake_ctx():
        return ctx

    def _walk(dependant):
        for sub in dependant.dependencies:
            call = sub.call
            if (
                getattr(call, "__name__", None) == "dependency"
                and getattr(call, "__module__", "") == "app.core.authorization"
            ):
                app.dependency_overrides[call] = _fake_ctx
            _walk(sub)

    def _routes(routes):
        for route in routes:
            if hasattr(route, "dependant"):
                _walk(route.dependant)
            nested = getattr(route, "routes", None)
            if nested is None:
                nested = getattr(getattr(route, "original_router", None), "routes", None)
            if nested:
                _routes(nested)

    _routes(app.routes)
    return app


async def _card(session, status="ISSUED"):
    template = IdCardTemplate(institution_id="mrcet", code="STAGE3-T", name="Template",
                              audience="student_hero", enabled=True, version=1)
    session.add(template)
    await session.flush()
    order = IdCardOrder(institution_id="mrcet", template_id=template.id, person_id="s1",
                        person_role="student", id_code="OC-STAGE3", status=status, source="TEST")
    session.add(order)
    await session.flush()
    card = IdCardDomain(institution_id="mrcet", order_id=order.id, person_id="s1",
                        person_role="student", card_number="IC-STAGE3", status=status, version=1)
    session.add(card)
    await session.flush()
    return card


async def test_feature_availability_is_independent_for_rfid_and_qr(stage3_db):
    async with stage3_db() as session:
        assert await feature_enabled(session, "mrcet", "qr") is True
        assert await feature_enabled(session, "mrcet", "rfid") is True

        ctx = _platform_ctx()
        await service.grant_admin_role(session, ctx=ctx, platform_admin_id="pa1")
        await governance.set_platform_feature(session, ctx=ctx, feature_code="qr", enabled=False)
        assert await feature_enabled(session, "mrcet", "qr") is False
        # RFID is independent: it remains available.
        assert await feature_enabled(session, "mrcet", "rfid") is True

        await governance.set_platform_feature(session, ctx=ctx, feature_code="qr", enabled=True)
        await governance.set_institution_feature(
            session, ctx=ctx, institution_id="mrcet", feature_code="qr", enabled=False
        )
        assert await feature_enabled(session, "mrcet", "qr") is False
        assert await feature_enabled(session, "other", "qr") is True
        with pytest.raises(HTTPException) as denied:
            await ensure_feature(session, "mrcet", "qr")
        assert denied.value.status_code == 403
        assert denied.value.detail["error_code"] == "FEATURE_DISABLED"


async def test_unknown_institution_features_are_not_found(stage3_db):
    """A random institution id must not render as 'everything Enabled'."""
    async with stage3_db() as session:
        ctx = _platform_ctx()
        with pytest.raises(HTTPException) as not_found:
            await governance.list_institution_features(session, "hdifheghr")
        assert not_found.value.status_code == 404
        assert not_found.value.detail["error_code"] == "INSTITUTION_NOT_FOUND"

        with pytest.raises(HTTPException) as not_found_set:
            await governance.set_institution_feature(
                session, ctx=ctx, institution_id="hdifheghr", feature_code="qr", enabled=False
            )
        assert not_found_set.value.status_code == 404
        assert not_found_set.value.detail["error_code"] == "INSTITUTION_NOT_FOUND"

        # A real institution with no override still inherits Enabled defaults.
        defaults = await governance.list_institution_features(session, "other")
        assert defaults and all(row["enabled"] is True for row in defaults)


async def test_disabled_feature_blocks_writes_but_reads_stay_available(stage3_db, monkeypatch):
    import app.core.tenancy.capability_guard as capability_guard

    async def _allow(ctx, capability):
        return None

    monkeypatch.setattr(capability_guard, "ensure_capability", _allow)
    async with stage3_db() as session:
        ctx = _platform_ctx()
        await service.grant_admin_role(session, ctx=ctx, platform_admin_id="pa1")
        await governance.set_institution_feature(
            session, ctx=ctx, institution_id="mrcet", feature_code="booking", enabled=False
        )
        await session.commit()

    async with AsyncClient(
        transport=ASGITransport(app=_tenant_app(stage3_db, _tenant_ctx())), base_url="http://test"
    ) as client:
        booking = await client.post("/api/v1/id-cards/orders", json={
            "template_id": 1, "person_id": "s1", "person_role": "student",
        })
        listing = await client.get("/api/v1/id-cards/cards")
    assert booking.status_code == 403
    assert booking.json()["detail"]["error_code"] == "FEATURE_DISABLED"
    assert listing.status_code == 200


async def test_signed_qr_exposes_only_institution_and_status_and_revokes_immediately(stage3_db):
    async with stage3_db() as session:
        card = await _card(session)
        token = await qr.issue_token(session, card)
        payload = jwt.decode(token, settings.QR_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
        assert payload["card_id"] == str(card.id)
        assert payload["tenant_id"] == "mrcet"
        assert payload["nonce"] and payload["exp"] > datetime.now(UTC).timestamp()
        assert payload["fingerprint"] == qr.status_fingerprint(card)

        resolved = await qr.resolve_token(session, token)
        assert set(resolved) == {"institution_name", "status"}
        assert resolved == {"institution_name": "MRCET", "status": "ISSUED"}

        # Blocking the card changes its status fingerprint: token is revoked now.
        card.status = "BLOCKED"
        await session.flush()
        with pytest.raises(HTTPException) as revoked:
            await qr.resolve_token(session, token)
        assert revoked.value.detail["error_code"] == "QR_REVOKED"

        # Independent expiry: a signed but expired token is rejected.
        expired_payload = dict(payload)
        expired_payload["exp"] = datetime.now(UTC) - timedelta(seconds=1)
        expired = jwt.encode(expired_payload, settings.QR_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
        with pytest.raises(HTTPException) as expired_error:
            await qr.resolve_token(session, expired)
        assert expired_error.value.detail["error_code"] == "QR_EXPIRED"


async def test_workflow_preset_publish_is_immutable_and_optional(stage3_db):
    async with stage3_db() as session:
        ctx = _platform_ctx()
        created = await governance.create_preset(session, ctx=ctx, payload=WorkflowPresetCreate(
            code="OPTIONAL", name="Optional preset", approval_required=False,
        ))
        assert created["status"] == "DRAFT"
        with pytest.raises(HTTPException):
            await governance.create_preset(session, ctx=ctx, payload=WorkflowPresetCreate(
                code="OPTIONAL", name="Duplicate",
            ))
        published = await governance.publish_preset(session, ctx=ctx, preset_id=created["id"])
        assert published["status"] == "PUBLISHED"
        original_config = dict(published["config"])
        with pytest.raises(HTTPException):
            await governance.publish_preset(session, ctx=ctx, preset_id=created["id"])
        assert (await session.get(IdcardWorkflowPreset, created["id"])).config == original_config

        presets = await governance.published_presets(session)
        codes = {preset["code"] for preset in presets}
        assert {"BASIC_ISSUE", "OPTIONAL"} <= codes


async def test_archived_presets_and_qr_configs_can_be_restored(stage3_db):
    async with stage3_db() as session:
        ctx = _platform_ctx()

        draft = await governance.create_preset(session, ctx=ctx, payload=WorkflowPresetCreate(
            code="RESTORE_DRAFT", name="Restorable draft",
        ))
        await governance.archive_preset(session, ctx=ctx, preset_id=draft["id"])
        restored_draft = await governance.unarchive_preset(session, ctx=ctx, preset_id=draft["id"])
        assert restored_draft["status"] == "DRAFT"

        published = await governance.create_preset(session, ctx=ctx, payload=WorkflowPresetCreate(
            code="RESTORE_PUBLISHED", name="Restorable published",
        ))
        await governance.publish_preset(session, ctx=ctx, preset_id=published["id"])
        await governance.archive_preset(session, ctx=ctx, preset_id=published["id"])
        restored_published = await governance.unarchive_preset(session, ctx=ctx, preset_id=published["id"])
        assert restored_published["status"] == "PUBLISHED"
        adoptable = {preset["code"] for preset in await governance.published_presets(session)}
        assert "RESTORE_PUBLISHED" in adoptable

        with pytest.raises(HTTPException) as not_archived:
            await governance.unarchive_preset(session, ctx=ctx, preset_id=draft["id"])
        assert not_archived.value.status_code == 409

        qr = await governance.create_qr_config(session, ctx=ctx, payload=QrConfigCreate(config_key="BADGE"))
        await governance.archive_qr_config(session, ctx=ctx, config_id=qr["id"])
        restored_qr = await governance.unarchive_qr_config(session, ctx=ctx, config_id=qr["id"])
        assert restored_qr["status"] == "DRAFT"

        published_qr = await governance.create_qr_config(
            session, ctx=ctx, payload=QrConfigCreate(config_key="BADGE_PUBLISHED")
        )
        await governance.publish_qr_config(session, ctx=ctx, config_id=published_qr["id"])
        await governance.archive_qr_config(session, ctx=ctx, config_id=published_qr["id"])
        restored_published_qr = await governance.unarchive_qr_config(
            session, ctx=ctx, config_id=published_qr["id"]
        )
        assert restored_published_qr["status"] == "PUBLISHED"

        with pytest.raises(HTTPException) as qr_not_archived:
            await governance.unarchive_qr_config(session, ctx=ctx, config_id=qr["id"])
        assert qr_not_archived.value.status_code == 409
