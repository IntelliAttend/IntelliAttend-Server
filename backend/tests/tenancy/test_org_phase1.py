"""Phase 1 organization shell regressions.

Covers:
  * migration backfill helpers, ORM constraints and defensive users/device keys
  * multi-unit user auth with X-Institution-ID switching and host isolation
  * organization_members Chairman access + tenant-owned `users` row linking
  * unit_type='central' readiness carve-out
  * WS ticket redemption for a multi-unit Firebase UID
  * host resolution precedence
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.authorization import AuthContext, authorize
from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context

UID = "uid-multi-1"
ORG_A = "org_shantiniketan"
ORG_B = "org_sdr"
INST_CBSE = "shantiniketan-cbse"
INST_PRIMARY = "shantiniketan-primary"
INST_CENTRAL = "shantiniketan-central"
INST_SDR = "sdr-main"

BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture
async def db_factory(tmp_path):
    import app.models  # noqa: F401
    from app.models.base import Base

    # File-backed SQLite (NullPool) so TestClient's thread/loop sees the same DB.
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'org_phase1.db'}",
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    yield factory
    await engine.dispose()


async def _seed(db_factory):
    from app.models.institution import Institution
    from app.models.organization import Organization
    from app.models.organization_domain import OrganizationDomain
    from app.models.organization_member import OrganizationMember
    from app.models.user import User

    async with db_factory() as session:
        session.add_all([
            Organization(id=ORG_A, name="Shantiniketan Group", slug="shantiniketan"),
            Organization(id=ORG_B, name="SDR Group", slug="sdr"),
            OrganizationDomain(
                id="od-1", organization_id=ORG_A,
                domain="shantiniketan.intelliattend.app", is_primary=True,
            ),
            OrganizationDomain(
                id="od-2", organization_id=ORG_B,
                domain="sdr.intelliattend.app", is_primary=True,
            ),
        ])
        session.add_all([
            Institution(id=INST_CBSE, organization_id=ORG_A, unit_type="academic",
                        institution_type="college", name="Shantiniketan CBSE",
                        slug="shantiniketan-cbse", timezone="Asia/Kolkata", status="active"),
            Institution(id=INST_PRIMARY, organization_id=ORG_A, unit_type="academic",
                        institution_type="k12", name="Shantiniketan Primary",
                        slug="shantiniketan-primary", timezone="Asia/Kolkata", status="active"),
            Institution(id=INST_CENTRAL, organization_id=ORG_A, unit_type="central",
                        institution_type="central", name="Shantiniketan Head Office",
                        slug="shantiniketan-central", timezone="Asia/Kolkata", status="active"),
            Institution(id=INST_SDR, organization_id=ORG_B, unit_type="academic",
                        institution_type="k12", name="SDR Main",
                        slug="sdr-main", timezone="Asia/Kolkata", status="active"),
        ])
        session.add_all([
            User(id="u-cbse", institution_id=INST_CBSE, email="faculty@shantiniketan.edu",
                 name="Visiting Faculty", role="faculty", firebase_uid=UID,
                 auth_status="active", is_active=True),
            User(id="u-primary", institution_id=INST_PRIMARY, email="faculty@shantiniketan.edu",
                 name="Visiting Faculty", role="faculty", firebase_uid=UID,
                 auth_status="active", is_active=True),
            User(id="u-chairman-cbse", institution_id=INST_CBSE, email="chairman@shantiniketan.edu",
                 name="Chairman", role="admin", firebase_uid="uid-chairman",
                 auth_status="active", is_active=True),
            User(id="u-sdr", institution_id=INST_SDR, email="faculty@shantiniketan.edu",
                 name="Other Org", role="faculty", firebase_uid="uid-sdr",
                 auth_status="active", is_active=True),
            OrganizationMember(id="om-1", organization_id=ORG_A,
                               email="chairman@shantiniketan.edu", firebase_uid="uid-chairman",
                               org_role="org_owner", status="active"),
        ])
        await session.commit()


def _load_migration():
    path = BACKEND / "alembic" / "versions" / "qa0117_org_shell.py"
    spec = importlib.util.spec_from_file_location("qa0117_org_shell", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod, path.read_text(encoding="utf-8")


def test_migration_is_single_head_and_defensive():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(Config(str(BACKEND / "alembic.ini")))
    assert script.get_current_head() == "qa0122_institution_branding_profile"
    mod, source = _load_migration()
    assert mod.down_revision == "qa0116_voucher_capture_codes"
    for name in (
        "DROP INDEX IF EXISTS {name}",
        "idx_users_firebase_uid",
        "ix_users_firebase_uid",
        "ix_users_email",
        "ALTER TABLE users DROP CONSTRAINT IF EXISTS uq_users_email",
        "ix_users_tenant_email",
        "ix_users_tenant_firebase_uid",
        "ix_device_tokens_institution_token",
        "GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO {RUNTIME_ROLE}",
    ):
        assert name in source
    assert "DROP TABLE user_campuses" not in source
    assert "DROP POLICY" not in source


def test_org_slug_backfill_deduplicates():
    mod, _ = _load_migration()
    assert mod._org_slug("Shantiniketan CBSE", "inst-1") == "shantiniketan-cbse"
    assert mod._org_slug("", "INST_1") == "org-inst-1"
    assert mod._org_slug("!!!", "INST_2") == "org-inst-2"


async def test_org_orm_constraints(db_factory):
    from sqlalchemy.exc import IntegrityError

    from app.models.organization import Organization
    from app.models.organization_domain import OrganizationDomain
    from app.models.organization_member import OrganizationMember

    await _seed(db_factory)
    for model, kwargs in (
        (Organization, {"id": "dup", "name": "Dup", "slug": "shantiniketan"}),
        (OrganizationDomain, {"id": "dup-dom", "organization_id": ORG_A,
                                  "domain": "shantiniketan.intelliattend.app"}),
        (OrganizationMember, {"id": "dup-mem", "organization_id": ORG_A,
                                  "email": "CHAIRMAN@shantiniketan.edu", "org_role": "org_admin"}),
    ):
        with pytest.raises(IntegrityError):
            async with db_factory() as session:
                session.add(model(**kwargs))
                await session.commit()


# ── 2. Multi-unit user auth & switching ────────────────────────────────


def _client_for_uid(factory, uid: str, email: str):
    import app.core.authorization as authz
    import app.core.database as database
    import app.repositories.base_repository as base_repo

    app = FastAPI()

    @app.get("/probe")
    async def probe(ctx: AuthContext = Depends(authorize())):
        return {
            "institution_id": ctx.institution_id,
            "user_id": ctx.user_id,
            "organization_id": ctx.organization_id,
            "org_role": ctx.org_role,
        }

    async def _verify(_token):
        return {"uid": uid, "email": email}

    p1 = patch.object(authz, "_verify_firebase_token", _verify)
    p2 = patch.object(database, "get_session_factory", lambda: factory)
    p3 = patch.object(base_repo, "get_session_factory", lambda: factory)
    p1.start()
    p2.start()
    p3.start()
    return TestClient(app), (p1, p2, p3)


async def test_multi_unit_user_switches_with_header_and_is_host_isolated(db_factory):
    await _seed(db_factory)
    client, patches = _client_for_uid(db_factory, UID, "faculty@shantiniketan.edu")
    try:
        headers = {"Authorization": "Bearer test", "Host": "shantiniketan.intelliattend.app"}
        r = client.get("/probe", headers=headers)
        assert r.status_code == 200, r.text
        assert r.json()["institution_id"] == INST_CBSE  # deterministic academic default

        r = client.get("/probe", headers={**headers, "X-Institution-ID": INST_PRIMARY})
        assert r.status_code == 200, r.text
        assert r.json()["institution_id"] == INST_PRIMARY
        assert r.json()["user_id"] == "u-primary"
        assert r.json()["organization_id"] == ORG_A

        r = client.get("/probe", headers={**headers, "X-Institution-ID": INST_SDR})
        assert r.status_code == 403
        assert r.json()["detail"]["error_code"] == "TENANT_MISMATCH"

        # Institution host pins tenant: header for a sibling is refused.
        r = client.get("/probe", headers={
            "Authorization": "Bearer test",
            "Host": "shantiniketan-primary.intelliattend.app",
            "X-Institution-ID": INST_CBSE,
        })
        assert r.status_code == 403
        assert r.json()["detail"]["error_code"] == "TENANT_MISMATCH"

        # Cross-org subdomain is refused for this user.
        r = client.get("/probe", headers={"Authorization": "Bearer test", "Host": "sdr.intelliattend.app"})
        assert r.status_code == 403
        assert r.json()["detail"]["error_code"] == "TENANT_MISMATCH"
    finally:
        for p in reversed(patches):
            p.stop()


async def test_org_member_chairman_accesses_all_org_units_and_gets_linked_user(db_factory):
    from app.models.user import User

    await _seed(db_factory)
    client, patches = _client_for_uid(db_factory, "uid-chairman", "chairman@shantiniketan.edu")
    try:
        headers = {"Authorization": "Bearer test", "Host": "shantiniketan.intelliattend.app"}
        r = client.get("/probe", headers={**headers, "X-Institution-ID": INST_CENTRAL})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["institution_id"] == INST_CENTRAL
        assert body["organization_id"] == ORG_A
        assert body["org_role"] == "org_owner"
        assert body["user_id"]  # auto-provisioned tenant-owned users.id

        async with db_factory() as session:
            linked = (await session.execute(
                select(User).where(User.id == body["user_id"])
            )).scalar_one_or_none()
            assert linked is not None
            assert linked.institution_id == INST_CENTRAL
            assert linked.firebase_uid == "uid-chairman"

        r = client.get("/probe", headers={**headers, "X-Institution-ID": INST_SDR})
        assert r.status_code == 403
        assert r.json()["detail"]["error_code"] == "TENANT_MISMATCH"
    finally:
        for p in reversed(patches):
            p.stop()


async def test_host_resolution_precedence(db_factory):
    import app.core.database as database
    from app.core.tenancy.host import resolve_host

    await _seed(db_factory)
    with patch.object(database, "get_session_factory", lambda: db_factory):
        assert (await resolve_host("shantiniketan.intelliattend.app")).organization_id == ORG_A
        assert (await resolve_host("shantiniketan-cbse.intelliattend.app")).institution_id == INST_CBSE
        assert (await resolve_host("shantiniketan-cbse.intelliattend.app")).organization_id == ORG_A
        assert (await resolve_host("localhost:8000")).source == "none"


# ── 3. Central unit readiness carve-out ────────────────────────────────


async def test_central_unit_passes_readiness_without_academic_records(db_factory):
    from app.services import tenant_readiness

    await _seed(db_factory)
    async with db_factory() as session:
        central = await tenant_readiness.evaluate(session, INST_CENTRAL)
        academic = await tenant_readiness.evaluate(session, INST_PRIMARY)
        assert {s.key for s in central.steps if s.detail == "not required for central unit"} == {
            "structure", "time", "timetable", "smoke"
        }
        assert any(s.key == "structure" and not s.passed for s in academic.steps)


# ── 4. WS ticket redemption for multi-unit UID ─────────────────────────


async def test_ws_ticket_redemption_selects_correct_tenant_row(db_factory):
    import app.core.database as database
    from app.api.v1 import unified_ws

    await _seed(db_factory)
    import time

    ticket_body = {
        "v": 2, "exp": int(time.time()) + 120,
        "user_id": "u-cbse", "uid": UID, "role": "faculty", "purpose": "board",
        "tenant_id": INST_PRIMARY, "session_id": "sess-1",
    }
    fake_redis = MagicMock(getdel=AsyncMock(return_value=json.dumps(ticket_body)))
    import app.repositories.base_repository as base_repo

    with patch.object(database, "get_session_factory", lambda: db_factory), \
         patch.object(base_repo, "get_session_factory", lambda: db_factory), \
         patch("app.core.redis.redis_client", fake_redis):
        result = await unified_ws._redeem_ws_ticket("ticket-1")
    assert result is not None
    assert result["user_id"] == "u-primary"


# ── 5. Platform org endpoints (real HTTP, platform_admin gate) ─────────


def _platform_client(factory, *, is_platform: bool = True):
    import importlib

    import app.core.database as database
    import app.repositories.base_repository as base_repo

    platform_router = importlib.import_module("app.modules.platform.router")
    app = FastAPI()
    app.include_router(platform_router.router)

    async def _verify(_token):
        if is_platform:
            return {"uid": "uid-platform", "email": "ops@intelliattend.app", "platform_admin": True}
        return {"uid": UID, "email": "faculty@shantiniketan.edu"}

    patches = [
        patch("app.core.authorization._verify_firebase_token", _verify),
        patch.object(database, "get_session_factory", lambda: factory),
        patch.object(base_repo, "get_session_factory", lambda: factory),
        patch.object(platform_router, "get_session_factory", lambda: factory),
    ]
    for p in patches:
        p.start()
    return TestClient(app), patches


async def test_platform_organization_endpoints_http(db_factory):
    from app.models.platform_admin import PlatformAdmin

    await _seed(db_factory)
    async with db_factory() as session:
        session.add(PlatformAdmin(
            id="pa-1", email="ops@intelliattend.app", firebase_uid="uid-platform",
            name="Ops", status="active", mfa_enrolled=True,
        ))
        await session.commit()

    client, patches = _platform_client(db_factory, is_platform=True)
    try:
        h = {"Authorization": "Bearer test"}
        r = client.post("/api/v1/platform/organizations", json={"name": "Test Group", "slug": "test-group"}, headers=h)
        assert r.status_code == 201, r.text
        org_id = r.json()["id"]
        assert client.get("/api/v1/platform/organizations", headers=h).status_code == 200
        assert client.get(f"/api/v1/platform/organizations/{org_id}", headers=h).json()["slug"] == "test-group"

        for unit_type, inst_type, slug in (("academic", "k12", "test-academic"), ("central", "central", "test-central")):
            r = client.post(
                f"/api/v1/platform/organizations/{org_id}/institutions",
                json={"name": slug, "slug": slug, "unit_type": unit_type, "institution_type": inst_type},
                headers=h,
            )
            assert r.status_code == 201, r.text
            assert r.json()["unit_type"] == unit_type
            assert r.json()["organization_id"] == org_id

        r = client.post(
            f"/api/v1/platform/organizations/{org_id}/domains",
            json={"domain": "test-group.intelliattend.app", "is_primary": True}, headers=h,
        )
        assert r.status_code == 201, r.text
        domain_id = r.json()["id"]
        assert any(d["domain"] == "test-group.intelliattend.app"
                   for d in client.get(f"/api/v1/platform/organizations/{org_id}/domains", headers=h).json())
        assert client.delete(f"/api/v1/platform/organizations/{org_id}/domains/{domain_id}", headers=h).status_code == 200

        r = client.post(
            f"/api/v1/platform/organizations/{org_id}/members",
            json={"email": "cfo@test-group.edu", "org_role": "org_finance_viewer"}, headers=h,
        )
        assert r.status_code == 201, r.text
        member_id = r.json()["id"]
        assert len(client.get(f"/api/v1/platform/organizations/{org_id}/members", headers=h).json()) == 1
        r = client.patch(
            f"/api/v1/platform/organizations/{org_id}/members/{member_id}",
            json={"org_role": "org_admin"}, headers=h,
        )
        assert r.status_code == 200 and r.json()["org_role"] == "org_admin"
        assert client.delete(f"/api/v1/platform/organizations/{org_id}/members/{member_id}", headers=h).status_code == 200

        # Non-platform caller is refused by the authorize(platform_admin=True) gate.
        non_platform, np_patches = _platform_client(db_factory, is_platform=False)
        try:
            r = non_platform.post("/api/v1/platform/organizations", json={"name": "X", "slug": "x-group"}, headers=h)
            assert r.status_code == 403
        finally:
            for p in reversed(np_patches):
                p.stop()
    finally:
        for p in reversed(patches):
            p.stop()


# ── 6. org_finance_viewer & concurrent linking ─────────────────────────


async def test_org_finance_viewer_gets_explicit_403(db_factory):
    from app.models.organization_member import OrganizationMember

    await _seed(db_factory)
    async with db_factory() as session:
        session.add(OrganizationMember(
            id="om-fin", organization_id=ORG_A, email="cfo@shantiniketan.edu",
            firebase_uid="uid-cfo", org_role="org_finance_viewer", status="active",
        ))
        await session.commit()
    client, patches = _client_for_uid(db_factory, "uid-cfo", "cfo@shantiniketan.edu")
    try:
        r = client.get("/probe", headers={"Authorization": "Bearer test", "Host": "shantiniketan.intelliattend.app"})
        assert r.status_code == 403
        assert r.json()["detail"]["error_code"] == "ORG_OPERATIONAL_ACCESS_REQUIRED"
    finally:
        for p in reversed(patches):
            p.stop()


async def test_org_member_user_provisioning_survives_duplicate_insert_race(db_factory):
    from sqlalchemy.exc import IntegrityError

    from app.core.authorization import _ensure_org_member_user
    from app.models.organization_member import OrganizationMember
    from app.models.user import User

    await _seed(db_factory)
    async with db_factory() as session:
        member = (await session.execute(
            select(OrganizationMember).where(OrganizationMember.id == "om-1")
        )).scalar_one()

    results = []
    for _ in range(2):
        with patch("app.core.database.get_session_factory", lambda: db_factory):
            results.append(await _ensure_org_member_user(member, "uid-chairman", INST_CENTRAL))

    assert results[0].id == results[1].id

    # Simulate a concurrent winner: commit raises IntegrityError once, then the
    # re-fetch finds the winning row instead of 500ing.
    call_count = {"n": 0}

    class _RacingSession:
        def __init__(self, cm):
            self._cm = cm
            self._real = None

        def __getattr__(self, name):
            return getattr(self._real, name)

        async def __aenter__(self):
            self._real = await self._cm.__aenter__()
            return self

        async def __aexit__(self, *args):
            return await self._cm.__aexit__(*args)

        async def flush(self, *args, **kwargs):
            call_count["n"] += 1
            if call_count["n"] == 1:
                raise IntegrityError("INSERT", {}, Exception("UNIQUE constraint failed"))
            return await self._real.flush(*args, **kwargs)

    class _RacingFactory:
        def __call__(self):
            return _RacingSession(db_factory())

    with patch("app.core.database.get_session_factory", _RacingFactory):
        row = await _ensure_org_member_user(member, "uid-chairman", INST_CENTRAL)
    assert row.id == results[0].id
