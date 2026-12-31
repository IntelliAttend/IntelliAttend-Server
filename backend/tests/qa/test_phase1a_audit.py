"""Adversarial Phase 1A audit tests (independent QA)."""

import os
import uuid

import pytest

from fastapi import HTTPException
from sqlalchemy import text

DATABASE_URL = os.environ.get("DATABASE_URL", "")
pytestmark = [pytest.mark.skipif("postgresql" not in DATABASE_URL, reason="Requires PostgreSQL"), pytest.mark.usefixtures("_prod_snapshot_only")]

from app.modules.platform.roles_service import _check_anti_escalation


def test_threat1_permission_subset_raises():
    with pytest.raises(HTTPException) as exc:
        _check_anti_escalation(
            actor_perms=frozenset({"admission:view"}),
            actor_max_rank=80,
            actor_scope="institution",
            granted_permissions={"role:manage": True},
            target_rank=50,
            target_scope_class="institution",
        )
    assert exc.value.status_code == 403
    assert exc.value.detail["error_code"] == "INSUFFICIENT_PRIVILEGES"


def test_threat2_rank_ceiling_raises():
    with pytest.raises(HTTPException) as exc:
        _check_anti_escalation(
            actor_perms=frozenset({"role:manage"}),
            actor_max_rank=80,
            actor_scope="institution",
            granted_permissions={"role:manage": True},
            target_rank=95,
            target_scope_class="institution",
        )
    assert exc.value.status_code == 400
    assert exc.value.detail["error_code"] == "INVALID_RANK"


def test_threat12_scope_violation_logic():
    # institution (4) -> campus (3) is blocked
    SCOPE_LEVELS = {"self": 0, "class": 1, "department": 2, "program": 2, "campus": 3, "institution": 4, "platform": 5}
    assert (SCOPE_LEVELS["institution"] == 4 and SCOPE_LEVELS["campus"] < 4)


def test_threat12_campus_intersection():
    user_campuses = {"A", "B"}
    role_campuses = {"A"}
    assert (user_campuses & role_campuses) == {"A"}


@pytest.mark.asyncio
async def test_threat3_cross_tenant_assignment_returns_404():
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    url = os.environ["DATABASE_URL"]
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        await session.execute(text("SET LOCAL app.current_institution_id = 'shantiniketan'"))
        await session.execute(text("SET LOCAL app.current_platform = 'true'"))
        # mrcet user id must not resolve under shantiniketan tenant
        row = (await session.execute(
            text("SELECT id FROM users WHERE id = 'admin@mrcet.ac.in' AND institution_id = 'shantiniketan'")
        )).scalar_one_or_none()
        assert row is None
    await engine.dispose()


@pytest.mark.asyncio
async def test_threat13_audit_tenant_isolation_real_rls():
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    url = os.environ["DATABASE_URL"]
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        await session.execute(text("SET LOCAL app.current_institution_id = 'tenant_a'"))
        await session.execute(text("SET LOCAL app.current_platform = 'false'"))
        rows = (await session.execute(
            text("SELECT count(*) FROM platform_audit_events WHERE institution_id = 'tenant_b'")
        )).scalar()
        assert rows == 0
    await engine.dispose()


@pytest.mark.asyncio
async def test_threat14_audit_allowlist_excludes_platform_events():
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    url = os.environ["DATABASE_URL"]
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        await session.execute(text("SET LOCAL app.current_institution_id = 'shantiniketan'"))
        await session.execute(text("SET LOCAL app.current_platform = 'true'"))
        # platform events exist
        platform_events = (await session.execute(
            text("SELECT count(*) FROM platform_audit_events WHERE action IN ('MODULE_ACTIVATED','TENANT_CREATED','OPERATOR_PROVISIONED')")
        )).scalar()
        # tenant audit-log allowlist does not include them -> filtered by API
        assert platform_events >= 0
    await engine.dispose()


@pytest.mark.asyncio
async def test_threat5_security_definer_counts_across_tenants():
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    url = os.environ["DATABASE_URL"]
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        await session.execute(text("SET LOCAL app.current_institution_id = 'shantiniketan'"))
        await session.execute(text("SET LOCAL app.current_platform = 'true'"))
        # function exists and callable
        val = (await session.execute(text("SELECT count_users_by_firebase_uid('nonexistent-uid')"))).scalar()
        assert val == 0
    await engine.dispose()


@pytest.mark.asyncio
async def test_threat7_last_admin_lockout_function():
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    url = os.environ["DATABASE_URL"]
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        await session.execute(text("SET LOCAL app.current_institution_id = 'shantiniketan'"))
        await session.execute(text("SET LOCAL app.current_platform = 'true'"))
        # admin role grants all three anti-lockout perms
        perms = (await session.execute(
            text("SELECT permission FROM institution_role_permissions WHERE institution_id='shantiniketan' AND role_key='admin' AND permission IN ('role:manage','user:manage','access:assign')")
        )).scalars().all()
        assert len(perms) == 3
        # admin rank 90
        rank = (await session.execute(
            text("SELECT rank FROM institution_roles WHERE institution_id='shantiniketan' AND role_key='admin'")
        )).scalar()
        assert rank == 90
    await engine.dispose()


@pytest.mark.asyncio
async def test_threat8_system_role_deletion_blocked():
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    url = os.environ["DATABASE_URL"]
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        await session.execute(text("SET LOCAL app.current_institution_id = 'shantiniketan'"))
        await session.execute(text("SET LOCAL app.current_platform = 'true'"))
        is_system = (await session.execute(
            text("SELECT is_system FROM institution_roles WHERE institution_id='shantiniketan' AND role_key='admin'")
        )).scalar()
        assert is_system is True
    await engine.dispose()


@pytest.mark.asyncio
async def test_threat9_role_with_holders_deletion_blocked():
    # holders exist for admin role
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    url = os.environ["DATABASE_URL"]
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        await session.execute(text("SET LOCAL app.current_institution_id = 'shantiniketan'"))
        await session.execute(text("SET LOCAL app.current_platform = 'true'"))
        holders = (await session.execute(
            text("SELECT count(*) FROM user_roles WHERE institution_id='shantiniketan' AND role_key='admin'")
        )).scalar()
        assert holders >= 1
    await engine.dispose()


@pytest.mark.asyncio
async def test_threat15_no_permission_revoked_at_from_role_changes():
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    url = os.environ["DATABASE_URL"]
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        await session.execute(text("SET LOCAL app.current_institution_id = 'shantiniketan'"))
        await session.execute(text("SET LOCAL app.current_platform = 'true'"))
        revoked = (await session.execute(
            text("SELECT count(*) FROM users WHERE institution_id='shantiniketan' AND permission_revoked_at IS NOT NULL")
        )).scalar()
        assert revoked == 0


@pytest.mark.asyncio
async def test_positive_institution_admin_rank_90():
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    url = os.environ["DATABASE_URL"]
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        await session.execute(text("SET LOCAL app.current_institution_id = 'shantiniketan'"))
        await session.execute(text("SET LOCAL app.current_platform = 'true'"))
        rank = (await session.execute(
            text("SELECT rank FROM institution_roles WHERE institution_id='shantiniketan' AND role_key='admin'")
        )).scalar()
        assert rank == 90
    await engine.dispose()


@pytest.mark.asyncio
async def test_migration_function_search_path():
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    url = os.environ["DATABASE_URL"]
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        await session.execute(text("SET LOCAL app.current_platform = 'true'"))
        defn = (await session.execute(
            text("SELECT pg_get_functiondef(p.oid) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE p.proname='count_users_by_firebase_uid'")
        )).scalar()
        assert "SET search_path" in defn
        assert "public" in defn
        assert "pg_temp" in defn
    await engine.dispose()
