"""E4.1: every off-service bypass goes through one lifecycle gate."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.tenancy.errors import TenantSuspendedError

BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture
async def lifecycle_db():
    from app.models.base import Base
    from app.models.institution import Institution

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=[Institution.__table__])
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        for tenant_id, status in (
            ("inst-active", "active"),
            ("inst-config", "configuring"),
            ("inst-susp", "suspended"),
            ("inst-exit", "exiting"),
            ("inst-arch", "archived"),
        ):
            db.add(
                Institution(
                    id=tenant_id,
                    name=tenant_id,
                    slug=tenant_id,
                    timezone="Asia/Kolkata",
                    status=status,
                )
            )
        await db.commit()
        yield db, factory
    await engine.dispose()


@pytest.mark.asyncio
async def test_gate_allows_active_and_pre_live_but_blocks_off_service(lifecycle_db):
    from app.core.tenancy.lifecycle_gate import assert_tenant_live, live_tenant_ids

    db, _ = lifecycle_db
    assert await assert_tenant_live("inst-active", session=db) == "active"
    assert await assert_tenant_live("inst-config", session=db) == "configuring"

    for tenant_id in ("inst-susp", "inst-exit", "inst-arch", "inst-missing", ""):
        with pytest.raises(TenantSuspendedError):
            await assert_tenant_live(tenant_id, session=db)

    with pytest.raises(TenantSuspendedError):
        await assert_tenant_live("inst-config", session=db, allow_pre_live=False)

    assert await live_tenant_ids(db) == frozenset({"inst-active", "inst-config"})


@pytest.mark.asyncio
async def test_websocket_binding_rejects_off_service_tenant(lifecycle_db, monkeypatch):
    from app.core.tenancy import websocket_auth
    from app.core.tenancy.context import clear_tenant_context, get_tenant_context

    _, factory = lifecycle_db

    async def suspended_user(user_id, session=None):
        return "inst-susp"

    async def active_user(user_id, session=None):
        return "inst-active"

    monkeypatch.setattr(websocket_auth, "user_tenant", suspended_user)
    monkeypatch.setattr("app.core.database.get_session_factory", lambda: factory)

    with pytest.raises(TenantSuspendedError):
        await websocket_auth.bind_tenant_context("board-user", role="smartboard")

    monkeypatch.setattr(websocket_auth, "user_tenant", active_user)
    try:
        tenant = await websocket_auth.bind_tenant_context("board-user", role="smartboard")
        assert tenant == "inst-active"
        ctx = get_tenant_context()
        assert ctx is not None and ctx.status == "active"
    finally:
        clear_tenant_context()


def test_every_known_bypass_uses_the_shared_gate():
    files = {
        "app/core/authorization.py": ("assert_tenant_live", "TENANT_SUSPENDED"),
        "app/core/tenancy/websocket_auth.py": ("assert_tenant_live", "status=status"),
        "app/services/auth_service.py": ("assert_tenant_live",),
        "app/services/transport_service.py": ("assert_tenant_live",),
        "app/api/v1/device.py": ("assert_tenant_live",),
        "app/services/admin/accountable_device_service.py": ("assert_tenant_live",),
        "app/services/session_engine.py": ("live_tenant_ids",),
        "app/services/board_runtime.py": ("live_tenant_ids",),
        "app/modules/media_push/service.py": ("live_tenant_ids",),
    }
    for relative, needles in files.items():
        src = (BACKEND / relative).read_text(encoding="utf-8")
        for needle in needles:
            assert needle in src, f"{relative} missing {needle}"

    auth_src = (BACKEND / "app" / "services" / "auth_service.py").read_text(encoding="utf-8")
    assert "tenant status check failed in check_auth_status" not in auth_src
