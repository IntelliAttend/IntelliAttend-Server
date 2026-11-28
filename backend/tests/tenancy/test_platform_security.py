"""Stage A security proofs: Super Admin never sees tenant operational data."""

from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.models.base import Base
from app.modules.idcard_platform import service as idcard_service
from app.modules.platform import service as platform_service


async def _session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def _ctx():
    return SimpleNamespace(role="super_admin", user_id="pa_new", email="ops@x.com", institution_id=None)


@pytest.mark.asyncio
async def test_dashboard_has_no_tenant_operational_metrics():
    engine, factory = await _session()
    async with factory() as session:
        data = await platform_service.dashboard(session)
    for forbidden in (
        "users_total", "users_by_role", "sessions_today",
        "boards_online", "boards_total", "boards_dark",
    ):
        assert forbidden not in data
    assert "recent_activity" in data and "expiring" in data
    await engine.dispose()


@pytest.mark.asyncio
async def test_institution_views_expose_platform_metadata_only():
    engine, factory = await _session()
    async with factory() as session:
        await platform_service.create_institution(
            session, name="Garden School", slug="garden", timezone="Asia/Kolkata",
            plan="campus_core", reason="security test", actor_id="ops", actor_email="ops@x.com",
        )
        listed = await platform_service.list_institutions(session)
        detail = await platform_service.get_institution(session, "garden")
    assert "user_count" not in listed[0] and "board_count" not in listed[0]
    for forbidden in ("users_by_role", "sessions_today", "boards_total", "boards_online", "user_count"):
        assert forbidden not in detail
    assert detail["modules"] is not None
    await engine.dispose()


@pytest.mark.asyncio
async def test_tenant_user_roster_endpoint_removed():
    assert not hasattr(platform_service, "list_users")
    from app.modules.platform import router as platform_router

    paths = {route.path for route in platform_router.routes}
    assert "/api/v1/platform/institutions/{institution_id}/users" not in paths


@pytest.mark.asyncio
async def test_dedicated_authority_still_required_after_bootstrap_setup():
    engine, factory = await _session()
    async with factory() as session:
        from fastapi import HTTPException
        with pytest.raises(HTTPException) as exc:
            await idcard_service.require_idcard_platform_admin(session, _ctx())
        assert exc.value.status_code == 403
    await engine.dispose()


@pytest.mark.asyncio
async def test_new_platform_admin_bootstraps_idcard_role_and_audits_reason():
    engine, factory = await _session()
    ctx = _ctx()
    async with factory() as session:
        assert await idcard_service.active_role(session, ctx.user_id) is None
        await idcard_service.bootstrap_platform_admin(
            session, ctx=ctx, reason="first platform access"
        )
        role = await idcard_service.active_role(session, ctx.user_id)
        assert role is not None and role.status == "ACTIVE"
        audit = await idcard_service.list_audit(session, limit=10)
        boot = next((row for row in audit if row["action"] == "ID_CARD_PLATFORM_ADMIN_GRANTED"), None)
        assert boot is not None
        assert boot["detail"]["bootstrap"] is True
        assert boot["detail"]["reason"]
    await engine.dispose()


@pytest.mark.asyncio
async def test_support_session_requires_tenant_approval_and_is_metadata_only():
    from datetime import UTC, datetime, timedelta

    engine, factory = await _session()
    async with factory() as session:
        await platform_service.create_institution(
            session, name="Garden School", slug="garden", timezone="Asia/Kolkata",
            plan="campus_core", reason="support test", actor_id="ops", actor_email="ops@x.com",
        )
        req = await platform_service.open_support(
            session, institution_id="garden", reason="diagnose module toggle",
            actor_id="pa1", actor_email="ops@x.com",
        )
        assert req["status"] == "PENDING" and req["expires_at"] is None
        with pytest.raises(Exception):
            await platform_service.support_diagnostics(
                session, session_id=req["session_id"], actor_id="pa1"
            )
        approved = await platform_service.approve_support(
            session, session_id=req["session_id"], institution_id="garden",
            approved_by="tenant-admin", minutes=30
        )
        assert approved["status"] == "ACTIVE"
        diag = await platform_service.support_diagnostics(
            session, session_id=req["session_id"], actor_id="pa1"
        )
        assert diag["contains_tenant_records"] is False
        assert "students" not in diag and "cards" not in diag and "rfid" not in diag
        assert diag["entitlements"] is not None and diag["features"] is not None

        from app.models.support_session import PlatformSupportSession
        row = await session.get(PlatformSupportSession, req["session_id"])
        row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
        await session.commit()
        with pytest.raises(Exception):
            await platform_service.support_diagnostics(
                session, session_id=req["session_id"], actor_id="pa1"
            )
    await engine.dispose()


@pytest.mark.asyncio
async def test_api_client_secret_rotation_scopes_and_revocation():
    from app.models.institution_client import InstitutionClient

    engine, factory = await _session()
    async with factory() as session:
        await platform_service.create_institution(
            session, name="Garden School", slug="garden", timezone="Asia/Kolkata",
            plan="campus_core", reason="client test", actor_id="ops", actor_email="ops@x.com",
        )
        await platform_service.set_client(
            session, institution_id="garden", client_code="admin_web",
            enabled=True, priority=None, reason="client test",
            actor_id="ops", actor_email="ops@x.com",
        )
        rotated = await platform_service.rotate_client_secret(
            session, institution_id="garden", client_code="admin_web",
            reason="initial credential", actor_id="ops", actor_email="ops@x.com",
        )
        assert rotated["secret"] and len(rotated["secret"]) >= 32
        row = await session.get(InstitutionClient, ("garden", "admin_web"))
        assert row.secret_hash and rotated["secret"] not in row.secret_hash

        scoped = await platform_service.set_client_scopes(
            session, institution_id="garden", client_code="admin_web",
            scopes=["dashboard"], reason="limit functions",
            actor_id="ops", actor_email="ops@x.com",
        )
        assert scoped["scopes"] == ["dashboard"]
        with pytest.raises(Exception):
            await platform_service.set_client_scopes(
                session, institution_id="garden", client_code="admin_web",
                scopes=["not_a_function"], reason="bad scope",
                actor_id="ops", actor_email="ops@x.com",
            )

        revoked = await platform_service.revoke_client(
            session, institution_id="garden", client_code="admin_web",
            reason="device retired", actor_id="ops", actor_email="ops@x.com",
        )
        assert revoked["status"] == "REVOKED"
        assert row.secret_hash is None and row.revoked_at is not None
    await engine.dispose()


@pytest.mark.asyncio
async def test_platform_mutations_audit_reason():
    engine, factory = await _session()
    async with factory() as session:
        await platform_service.create_institution(
            session, name="Garden School", slug="garden", timezone="Asia/Kolkata",
            plan="campus_core", reason="onboard for security test",
            actor_id="ops", actor_email="ops@x.com",
        )
        rows = await platform_service.list_audit(session, institution_id="garden")
        created = next(row for row in rows if row["action"] == "TENANT_CREATED")
    assert created["detail"]["reason"] == "onboard for security test"
    assert created["reason"] == "onboard for security test"
    await engine.dispose()
