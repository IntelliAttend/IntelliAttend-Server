"""Stage 2: platform blueprints, immutable versions, pinned institution selection."""

from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.core.database import get_session
from app.models.base import Base
from app.models.id_card import IdCardTemplate
from app.models.idcard_platform import IdcardTemplateVersion
from app.models.institution_module import InstitutionModule
from app.models.platform_admin import PlatformAdmin
from app.modules.idcard_platform import service
from app.modules.idcard_platform.router import router
from app.modules.idcard_platform.schemas import BlueprintCreate


def _ctx():
    return SimpleNamespace(
        user_id="pa1", email="ops@x.com", role="super_admin", institution_id=None
    )


def _payload(code="BLUE-01", name="Blue Template", audience="student_hero"):
    return BlueprintCreate(
        template_code=code,
        name=name,
        audience=audience,
        orientation="PORTRAIT",
        front_layout={"title": "front"},
        back_layout={"title": "back"},
        palette={"header": "#123456"},
        field_layout=["name", "rollNumber"],
    )


@pytest_asyncio.fixture
async def stage2_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(PlatformAdmin(id="pa1", email="ops@x.com", firebase_uid="uid-1", name="Ops"))
        session.add(
            InstitutionModule(
                institution_id="mrcet", module_code="id_cards", enabled=True, config={}
            )
        )
        session.add(
            InstitutionModule(
                institution_id="other", module_code="id_cards", enabled=True, config={}
            )
        )
        await session.commit()
        await service.grant_admin_role(session, ctx=_ctx(), platform_admin_id="pa1")
        await session.commit()
        yield factory
    await engine.dispose()


def _platform_app(factory, ctx):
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


async def test_blueprint_lifecycle_publishes_immutable_versions(stage2_db):
    async with stage2_db() as session:
        created = await service.create_blueprint(session, ctx=_ctx(), payload=_payload())
        assert created["status"] == "DRAFT"
        assert created["latest_version"] == 1

        with pytest.raises(HTTPException) as duplicate:
            await service.create_blueprint(session, ctx=_ctx(), payload=_payload())
        assert duplicate.value.status_code == 409

        v1 = await service.publish_version(session, ctx=_ctx(), blueprint_id=created["id"])
        assert v1["status"] == "PUBLISHED"
        v1_snapshot = dict(v1["snapshot"])

        updated = await service.update_blueprint(
            session,
            ctx=_ctx(),
            blueprint_id=created["id"],
            payload=_payload(name="Blue Template Revised"),
        )
        assert updated["latest_version"] == 2
        assert [v["status"] for v in updated["versions"]] == ["DRAFT", "PUBLISHED"]

        # Published snapshot cannot be edited by a later update.
        published = (await session.get(IdcardTemplateVersion, v1["id"])).snapshot
        assert published == v1_snapshot

        v2 = await service.publish_version(session, ctx=_ctx(), blueprint_id=created["id"])
        assert v2["version"] == 2
        archived = await service.archive_blueprint(session, ctx=_ctx(), blueprint_id=created["id"])
        assert archived["status"] == "ARCHIVED"
        assert (await session.get(IdcardTemplateVersion, v1["id"])).status == "PUBLISHED"


async def test_institution_selection_is_explicit_and_pinned(stage2_db):
    async with stage2_db() as session:
        blueprint = await service.create_blueprint(session, ctx=_ctx(), payload=_payload())
        v1 = await service.publish_version(session, ctx=_ctx(), blueprint_id=blueprint["id"])

        # Draft versions are never selectable.
        draft = await service.update_blueprint(
            session, ctx=_ctx(), blueprint_id=blueprint["id"], payload=_payload(name="V2")
        )
        draft_id = next(v["id"] for v in draft["versions"] if v["status"] == "DRAFT")
        with pytest.raises(HTTPException) as unavailable:
            await service.select_published_version(
                session, institution_id="mrcet", version_id=draft_id, actor="admin"
            )
        assert unavailable.value.status_code == 404

        first = await service.select_published_version(
            session, institution_id="mrcet", version_id=v1["id"], actor="admin"
        )
        tenant_template_id = first["tenant_template_id"]
        assert tenant_template_id is not None

        # Selecting the same version twice is idempotent.
        again = await service.select_published_version(
            session, institution_id="mrcet", version_id=v1["id"], actor="admin"
        )
        assert again["id"] == first["id"]

        v2 = await service.publish_version(session, ctx=_ctx(), blueprint_id=blueprint["id"])
        second = await service.select_published_version(
            session, institution_id="mrcet", version_id=v2["id"], actor="admin"
        )
        assert second["blueprint_version_id"] == v2["id"]

        pins = await service.list_institution_templates(session, "mrcet")
        assert {p["blueprint_version_id"] for p in pins} == {v1["id"], v2["id"]}
        pinned_v1 = next(p for p in pins if p["blueprint_version_id"] == v1["id"])
        assert pinned_v1["tenant_template_id"] == tenant_template_id

        # A different institution has no assignments and never sees ours.
        assert await service.list_institution_templates(session, "other") == []
        template = await session.get(IdCardTemplate, tenant_template_id)
        assert template.institution_id == "mrcet"
        assert template.audience == "student_hero"


async def test_archived_blueprint_cannot_be_selected(stage2_db):
    async with stage2_db() as session:
        blueprint = await service.create_blueprint(session, ctx=_ctx(), payload=_payload())
        version = await service.publish_version(session, ctx=_ctx(), blueprint_id=blueprint["id"])
        await service.archive_blueprint(session, ctx=_ctx(), blueprint_id=blueprint["id"])
        assert await service.list_published_versions(session) == []
        with pytest.raises(HTTPException):
            await service.select_published_version(
                session, institution_id="mrcet", version_id=version["id"], actor="admin"
            )


async def test_archived_blueprint_can_be_restored(stage2_db):
    async with stage2_db() as session:
        blueprint = await service.create_blueprint(session, ctx=_ctx(), payload=_payload())
        version = await service.publish_version(session, ctx=_ctx(), blueprint_id=blueprint["id"])
        await service.archive_blueprint(session, ctx=_ctx(), blueprint_id=blueprint["id"])

        restored = await service.unarchive_blueprint(
            session, ctx=_ctx(), blueprint_id=blueprint["id"]
        )
        assert restored["status"] == "PUBLISHED"
        assert (await session.get(IdcardTemplateVersion, version["id"])).status == "PUBLISHED"

        # Published again, so institutions can select it once more.
        assert await service.list_published_versions(session)
        selected = await service.select_published_version(
            session, institution_id="mrcet", version_id=version["id"], actor="admin"
        )
        assert selected["blueprint_version_id"] == version["id"]

        # Restoring an already-live blueprint is rejected.
        with pytest.raises(HTTPException) as not_archived:
            await service.unarchive_blueprint(
                session, ctx=_ctx(), blueprint_id=blueprint["id"]
            )
        assert not_archived.value.status_code == 409


async def test_restore_draft_only_blueprint_returns_to_draft(stage2_db):
    async with stage2_db() as session:
        blueprint = await service.create_blueprint(session, ctx=_ctx(), payload=_payload())
        await service.archive_blueprint(session, ctx=_ctx(), blueprint_id=blueprint["id"])

        restored = await service.unarchive_blueprint(
            session, ctx=_ctx(), blueprint_id=blueprint["id"]
        )
        assert restored["status"] == "DRAFT"
        assert [v["status"] for v in restored["versions"]] == ["DRAFT"]


async def test_platform_template_http_surface(stage2_db):
    async with AsyncClient(
        transport=ASGITransport(app=_platform_app(stage2_db, _ctx())), base_url="http://test"
    ) as client:
        created = await client.post(
            "/api/v1/platform/id-cards/templates", json=_payload().model_dump()
        )
        assert created.status_code == 201
        blueprint_id = created.json()["id"]
        listed = await client.get("/api/v1/platform/id-cards/templates")
        assert listed.status_code == 200 and listed.json()
        published = await client.post(f"/api/v1/platform/id-cards/templates/{blueprint_id}/publish")
        assert published.status_code == 200 and published.json()["status"] == "PUBLISHED"
        detail = await client.get(f"/api/v1/platform/id-cards/templates/{blueprint_id}")
        assert detail.status_code == 200
        assert detail.json()["versions"][0]["status"] == "PUBLISHED"

    # Institution identity cannot reach platform blueprint routes.
    school_ctx = SimpleNamespace(
        user_id="pa1", email="ops@x.com", role="admin", institution_id="mrcet"
    )
    async with AsyncClient(
        transport=ASGITransport(app=_platform_app(stage2_db, school_ctx)), base_url="http://test"
    ) as client:
        denied = await client.get("/api/v1/platform/id-cards/templates")
    assert denied.status_code == 403
