"""Stage 1: ID Card platform authority, audit and aggregate-only dashboard."""

from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401 — register platform + tenant models
from app.core.database import get_session
from app.models.base import Base
from app.models.idcard_platform import IdcardConfigurationAudit
from app.models.institution_module import InstitutionModule
from app.models.platform_admin import PlatformAdmin
from app.modules.idcard_platform import service
from app.modules.idcard_platform.router import router


def _ctx(platform_admin_id: str = "pa1") -> SimpleNamespace:
    return SimpleNamespace(
        user_id=platform_admin_id,
        email="ops@x.com",
        role="super_admin",
        institution_id=None,
    )


@pytest_asyncio.fixture
async def platform_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(
            PlatformAdmin(
                id="pa1", email="ops@x.com", firebase_uid="uid-1", name="Platform Ops"
            )
        )
        session.add_all(
            [
                InstitutionModule(
                    institution_id="mrcet", module_code="id_cards", enabled=True, config={}
                ),
                InstitutionModule(
                    institution_id="other",
                    module_code="id_cards",
                    enabled=False,
                    access_mode="disabled",
                    config={},
                ),
            ]
        )
        await session.commit()
        yield factory
    await engine.dispose()


def _app(factory, ctx):
    app = FastAPI()
    app.include_router(router)

    async def _session():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_session] = _session

    async def _fake_ctx():
        return ctx

    def _walk_dependencies(dependant):
        for sub in dependant.dependencies:
            call = sub.call
            if (
                getattr(call, "__name__", None) == "dependency"
                and getattr(call, "__module__", "") == "app.core.authorization"
            ):
                app.dependency_overrides[call] = _fake_ctx
            _walk_dependencies(sub)

    def _walk_routes(routes):
        for route in routes:
            if hasattr(route, "dependant"):
                _walk_dependencies(route.dependant)
            nested = getattr(route, "routes", None)
            if nested is None:
                nested = getattr(getattr(route, "original_router", None), "routes", None)
            if nested:
                _walk_routes(nested)

    _walk_routes(app.routes)
    return app


async def test_platform_authority_is_dedicated(platform_db):
    async with platform_db() as session:
        ctx = _ctx()
        with pytest.raises(HTTPException) as denied:
            await service.require_idcard_platform_admin(session, ctx)
        assert denied.value.status_code == 403
        assert denied.value.detail["error_code"] == "ID_CARD_PLATFORM_REQUIRED"

        await service.grant_admin_role(session, ctx=ctx, platform_admin_id="pa1")
        await session.commit()
        assert await service.require_idcard_platform_admin(session, ctx) is ctx

        school_ctx = SimpleNamespace(
            user_id="pa1", email="ops@x.com", role="admin", institution_id="mrcet"
        )
        with pytest.raises(HTTPException) as school_denied:
            await service.require_idcard_platform_admin(session, school_ctx)
        assert school_denied.value.status_code == 403


async def test_grant_revoke_and_audit_are_append_only(platform_db):
    async with platform_db() as session:
        ctx = _ctx()
        first = await service.grant_admin_role(session, ctx=ctx, platform_admin_id="pa1")
        second = await service.grant_admin_role(session, ctx=ctx, platform_admin_id="pa1")
        assert first["id"] == second["id"]
        assert second["status"] == "ACTIVE"

        revoked = await service.revoke_admin_role(session, ctx=ctx, role_id=first["id"])
        assert revoked["status"] == "REVOKED"
        await session.commit()

        audit = await service.list_audit(session)
        actions = [row["action"] for row in audit]
        assert "ID_CARD_PLATFORM_ADMIN_GRANTED" in actions
        assert "ID_CARD_PLATFORM_ADMIN_REVOKED" in actions
        count = await session.scalar(select(func.count()).select_from(IdcardConfigurationAudit))
        assert count == 3  # two grants + one revoke; no update/delete path


async def test_dashboard_is_platform_aggregates_only(platform_db):
    async with platform_db() as session:
        await service.grant_admin_role(session, ctx=_ctx(), platform_admin_id="pa1")
        await session.commit()
        result = await service.dashboard(session)
    assert result["institutions_using_id_cards"] == 2
    assert result["active_institutions"] == 1
    assert result["disabled_institutions"] == 1
    assert result["active_platform_admins"] == 1
    assert "cards" not in result and "students" not in result and "rfid" not in result
    assert len(result["recent_changes"]) >= 1


async def test_http_governance_surface(platform_db):
    async with platform_db() as session:
        await service.grant_admin_role(session, ctx=_ctx(), platform_admin_id="pa1")
        await session.commit()

    async with AsyncClient(
        transport=ASGITransport(app=_app(platform_db, _ctx())), base_url="http://test"
    ) as client:
        dashboard = await client.get("/api/v1/platform/id-cards/dashboard")
        admins = await client.get("/api/v1/platform/id-cards/admins")
        audit = await client.get("/api/v1/platform/id-cards/audit")
        capabilities = await client.get("/api/v1/platform/id-cards/capabilities")
        revoke = await client.post(f"/api/v1/platform/id-cards/admins/{admins.json()[0]['id']}/revoke")
        denied = await client.get("/api/v1/platform/id-cards/dashboard")

    assert dashboard.status_code == 200
    assert admins.status_code == 200 and admins.json()
    assert audit.status_code == 200 and audit.json()
    assert capabilities.status_code == 200 and capabilities.json()["capabilities"]
    assert revoke.status_code == 200
    assert denied.status_code == 403  # same app, revoked authority takes effect immediately
