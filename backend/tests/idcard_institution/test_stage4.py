"""Stage 4: institution settings, workflow, local RFID policy and isolation."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
import app.core.tenancy.capability_guard as capability_guard
from app.core.database import get_session
from app.models.base import Base
from app.models.idcard_platform import (
    IdcardFeatureCatalog,
    IdcardInstitutionAudit,
    IdcardQrConfiguration,
    IdcardWorkflowPreset,
)
from app.models.institution import Institution
from app.models.platform_admin import PlatformAdmin
from app.models.rfid import RfidReader, RfidZone
from app.modules.idcard_institution import settings as institution_settings
from app.modules.idcard_institution.schemas import (
    RfidSettingsUpdate, SettingsUpdate, WorkflowUpdate, ZoneUpdate,
)
from app.modules.idcard_platform.features import feature_enabled
from app.modules.rfid.access import RfidAccessResolver
from app.modules.rfid.errors import ZoneDisabledError
from app.modules.rfid.router import router as rfid_router


@pytest_asyncio.fixture
async def stage4_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add_all([
            Institution(id="mrcet", name="MRCET", code="MRCET", slug="mrcet", timezone="Asia/Kolkata"),
            Institution(id="other", name="Other", code="OTHER", slug="other", timezone="Asia/Kolkata"),
        ])
        session.add(PlatformAdmin(id="pa1", email="ops@x.com", firebase_uid="uid-1", name="Ops"))
        for code in ("booking", "approval", "auto_generation", "qr", "rfid",
                     "block_suspend", "replacement", "bulk_issue", "print_download"):
            session.add(IdcardFeatureCatalog(id=f"feat_{code}", feature_code=code,
                                             name=code, category="Workflow",
                                             enabled=True, configurable=True))
        session.add(IdcardQrConfiguration(
            id="qr_default_v1", config_key="DEFAULT", version=1, status="PUBLISHED",
            config={"expiry_seconds": 300, "exposed_fields": ["institution_name", "status"]},
            published_at=datetime.now(UTC), published_by="migration",
        ))
        session.add(IdcardWorkflowPreset(
            id="wf_adopt", code="ADOPT", name="Optional preset", version=1,
            status="PUBLISHED", config={"approval_required": True},
            published_at=datetime.now(UTC), published_by="migration",
        ))
        session.add_all([
            RfidZone(institution_id="mrcet", code="GATE", name="Main Gate", zone_type="GATE", enabled=True),
            RfidZone(institution_id="mrcet", code="BUS", name="School Bus", zone_type="TRANSPORT", enabled=True),
            RfidZone(institution_id="other", code="GATE", name="Other Gate", zone_type="GATE", enabled=True),
        ])
        gate_zone = next(
            row for row in session.new if isinstance(row, RfidZone)
            and row.institution_id == "mrcet" and row.code == "GATE"
        )
        await session.flush()
        session.add(RfidReader(
            institution_id="mrcet", device_uid="demo-gate", pairing_secret_hash="0" * 64,
            label="Gate", zone_id=gate_zone.id, status="ACTIVE",
        ))
        await session.commit()
        yield factory
    await engine.dispose()


def _ctx(institution_id="mrcet", role="admin", user_id="admin-1"):
    return SimpleNamespace(user_id=user_id, email=f"{user_id}@x.com", role=role,
                           institution_id=institution_id)


def _app(factory, ctx):
    app = FastAPI()
    app.include_router(rfid_router)

    async def _session():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_session] = _session

    async def _fake_ctx():
        return ctx

    def _walk(dependant):
        for sub in dependant.dependencies:
            call = sub.call
            if (getattr(call, "__name__", None) == "dependency"
                    and getattr(call, "__module__", "") == "app.core.authorization"):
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


@pytest.fixture(autouse=True)
def _allow_capabilities(monkeypatch):
    async def _allow(ctx, capability):
        return None

    monkeypatch.setattr(capability_guard, "ensure_capability", _allow)


async def test_settings_inherit_and_validate(stage4_db):
    async with stage4_db() as session:
        inherited = await institution_settings.get_settings(session, "mrcet")
        assert inherited["inherited"] is True
        assert inherited["id_code_prefix"] == "IC"
        assert "student_hero" in inherited["enabled_audiences"]

        updated = await institution_settings.update_settings(
            session, institution_id="mrcet", ctx=_ctx(),
            payload=SettingsUpdate(
                id_code_prefix="MR", enabled_audiences=["student_hero", "professional"],
                reason="Institution branding",
            ),
        )
        assert updated["inherited"] is False
        assert updated["id_code_prefix"] == "MR"

        with pytest.raises(HTTPException) as bad_audience:
            await institution_settings.update_settings(
                session, institution_id="mrcet", ctx=_ctx(),
                payload=SettingsUpdate(enabled_audiences=["unknown"], reason="Invalid audience"),
            )
        assert bad_audience.value.detail["error_code"] == "AUDIENCE_NOT_ALLOWED"

        with pytest.raises(HTTPException) as bad_qr:
            await institution_settings.update_settings(
                session, institution_id="mrcet", ctx=_ctx(),
                payload=SettingsUpdate(qr_settings={"expiry_seconds": 9999}, reason="Too long"),
            )
        assert bad_qr.value.detail["error_code"] == "QR_EXPIRY_EXCEEDS_PLATFORM_LIMIT"

        audit = await institution_settings.list_audit(session, "mrcet")
        assert audit[0]["actor_id"] == "admin-1"
        assert audit[0]["reason"] == "Invalid audience" or audit[0]["action"] == "ID_CARD_SETTINGS_UPDATED"


async def test_workflow_preset_adoption_then_customization(stage4_db):
    async with stage4_db() as session:
        adopted = await institution_settings.adopt_preset(
            session, institution_id="mrcet", ctx=_ctx(), preset_id="wf_adopt",
            reason="Start from optional preset",
        )
        assert adopted["adopted_preset_id"] == "wf_adopt"
        assert adopted["approval_required"] is True
        assert adopted["approver_roles"] == []  # no platform-imposed actors

        customized = await institution_settings.update_workflow(
            session, institution_id="mrcet", ctx=_ctx(),
            payload=WorkflowUpdate(
                workflow={"approval_required": True, "approver_roles": ["hod", "principal"]},
                reason="Local approval responsibility",
            ),
        )
        assert customized["approver_roles"] == ["hod", "principal"]
        assert customized["customized"] is True
        assert customized["adopted_preset_id"] == "wf_adopt"

        with pytest.raises(HTTPException) as invalid_role:
            await institution_settings.update_workflow(
                session, institution_id="mrcet", ctx=_ctx(),
                payload=WorkflowUpdate(workflow={"approver_roles": ["super_admin"]}, reason="Bad role"),
            )
        assert invalid_role.value.detail["error_code"] == "INVALID_WORKFLOW_ROLE"


async def test_rfid_zones_are_independent_and_platform_limits_enforced(stage4_db):
    async with stage4_db() as session:
        zones = {
            row.code: row
            for row in (await session.execute(
                select(RfidZone).where(RfidZone.institution_id == "mrcet")
            )).scalars().all()
        }
        await institution_settings.update_rfid_settings(
            session, institution_id="mrcet", ctx=_ctx(),
            payload=RfidSettingsUpdate(
                zone_settings={"GATE": False}, reason="Main Gate does not use RFID",
            ),
        )
        assert await institution_settings.zone_enabled(session, "mrcet", "GATE", "GATE") is False
        assert await institution_settings.zone_enabled(session, "mrcet", "BUS", "TRANSPORT") is True

        gate = await RfidAccessResolver.set_zone_enabled(
            session, "mrcet", zones["GATE"].id, enabled=False,
            actor="admin-1", reason="Gate closed",
        )
        await session.flush()
        assert gate.enabled is False
        assert zones["BUS"].enabled is True  # disabling Main Gate did not touch Bus

        with pytest.raises(ZoneDisabledError):
            await RfidAccessResolver.resolve(
                session, "mrcet", reader_device_uid="demo-gate", uid="AABBCCDD"
            )

        # RFID local switch is independent of QR.
        await institution_settings.update_rfid_settings(
            session, institution_id="mrcet", ctx=_ctx(),
            payload=RfidSettingsUpdate(rfid_enabled=False, reason="No local RFID use"),
        )
        assert await feature_enabled(session, "mrcet", "rfid") is False
        assert await feature_enabled(session, "mrcet", "qr") is True

        # Platform restriction: cannot enable a platform-disabled feature locally.
        platform = await session.get(IdcardFeatureCatalog, "feat_rfid")
        platform.enabled = False
        await session.flush()
        with pytest.raises(HTTPException) as denied:
            await institution_settings.update_rfid_settings(
                session, institution_id="mrcet", ctx=_ctx(),
                payload=RfidSettingsUpdate(rfid_enabled=True, reason="Try to re-enable"),
            )
        assert denied.value.detail["error_code"] == "FEATURE_DISABLED"


async def test_tenant_isolation_and_cross_tenant_zone_write(stage4_db):
    async with stage4_db() as session:
        await institution_settings.update_settings(
            session, institution_id="mrcet", ctx=_ctx(),
            payload=SettingsUpdate(id_code_prefix="MR", reason="Local prefix"),
        )
        await institution_settings.update_settings(
            session, institution_id="other", ctx=_ctx(institution_id="other", user_id="other-admin"),
            payload=SettingsUpdate(id_code_prefix="OT", reason="Other prefix"),
        )
        assert (await institution_settings.get_settings(session, "mrcet"))["id_code_prefix"] == "MR"
        assert (await institution_settings.get_settings(session, "other"))["id_code_prefix"] == "OT"
        assert {row["actor_id"] for row in await institution_settings.list_audit(session, "mrcet")} == {"admin-1"}
        assert {row["actor_id"] for row in await institution_settings.list_audit(session, "other")} == {"other-admin"}

    other_ctx = _ctx(institution_id="other")
    async with stage4_db() as zone:
        mrcet_zone = (await zone.execute(
            select(RfidZone).where(RfidZone.institution_id == "mrcet", RfidZone.code == "GATE")
        )).scalar_one()
        zone_id = mrcet_zone.id

    async with AsyncClient(
        transport=ASGITransport(app=_app(stage4_db, other_ctx)), base_url="http://test"
    ) as client:
        response = await client.put(
            f"/api/v1/rfid/zones/{zone_id}",
            json={"enabled": False, "reason": "Cross tenant attempt"},
        )
    assert response.status_code == 404
