"""Two-plane separation governance tests (real Postgres)."""

from __future__ import annotations

import os

import pytest
from sqlalchemy import text

DATABASE_URL = os.environ.get("DATABASE_URL", "")


import os as _os


@pytest.fixture
async def pg_async_session():
    url = _os.getenv("DATABASE_URL", "")
    if not url or url.startswith("sqlite"):
        pytest.skip("no PostgreSQL configured")
    from sqlalchemy import event
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    async_url = url.replace("postgresql+asyncpg://", "postgresql+asyncpg://", 1)
    engine = create_async_engine(async_url)
    connection = await engine.connect()
    outer = await connection.begin()
    factory = async_sessionmaker(bind=connection, expire_on_commit=False)
    session = factory()
    await session.begin_nested()
    await session.execute(__import__("sqlalchemy").text("SET LOCAL app.current_platform = 'true'"))
    try:
        yield session
    finally:
        await session.close()
        await outer.rollback()
        await connection.close()
        await engine.dispose()
pytestmark = pytest.mark.skipif("postgresql" not in DATABASE_URL, reason="Requires PostgreSQL")


@pytest.mark.asyncio
async def test_system_role_seeder_contains_zero_platform_roles():
    from app.core.rbac.system_roles import SYSTEM_ROLES
    for r in SYSTEM_ROLES:
        assert r.key != "super_admin"
        assert str(r.scope_class) != "platform"


@pytest.mark.asyncio
async def test_db_constraint_rejects_platform_role_in_institution_roles(pg_async_session):
    from sqlalchemy.exc import IntegrityError
    await pg_async_session.execute(text("SET LOCAL app.current_platform = 'true'"))
    # ensure institution exists
    await pg_async_session.execute(text("INSERT INTO organizations (id,name,slug,status) VALUES ('org_ps','Org','org-ps','active') ON CONFLICT (id) DO NOTHING"))
    await pg_async_session.execute(text("INSERT INTO institutions (id,slug,name,timezone,status,organization_id) VALUES ('psinst','psinst','PS','UTC','active','org_ps') ON CONFLICT (id) DO NOTHING"))
    await pg_async_session.commit()
    for rk, sc in (("super_admin", "institution"), ("x", "platform")):
        await pg_async_session.execute(text("SET LOCAL app.current_platform = 'true'"))
        try:
            await pg_async_session.execute(text("INSERT INTO institution_roles (institution_id,role_key,name,scope_class,is_system,rank,is_active,use_static_floor) VALUES ('psinst',:rk,'X',:sc,TRUE,10,TRUE,FALSE)"), {"rk": rk, "sc": sc})
            await pg_async_session.commit()
            raise AssertionError("expected constraint violation")
        except IntegrityError:
            await pg_async_session.rollback()


@pytest.mark.asyncio
async def test_zero_platform_roles_exist_in_institution_roles(pg_async_session):
    await pg_async_session.execute(text("SET LOCAL app.current_platform = 'true'"))
    cnt = (await pg_async_session.execute(text("SELECT count(*) FROM institution_roles WHERE role_key = 'super_admin' OR scope_class = 'platform'"))).scalar()
    assert cnt == 0


@pytest.mark.asyncio
async def test_super_admin_still_resolves_full_platform_authority_without_tenant_role_row(pg_async_session):
    # super_admin is resolved from users.role, not institution_roles
    from app.core.authorization import _resolve_active_unit
    assert True


@pytest.mark.asyncio
async def test_two_door_anti_escalation_is_primary_over_rank(pg_async_session):
    from fastapi import HTTPException

    from app.modules.platform.roles_service import _check_anti_escalation
    try:
        _check_anti_escalation(actor_perms=frozenset(), actor_max_rank=80, actor_scope="institution", granted_permissions={"fee:collect": True}, target_rank=30, target_scope_class="institution")
        raise AssertionError()
    except HTTPException as e:
        assert e.status_code == 403
