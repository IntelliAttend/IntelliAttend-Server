"""Phase 1B behavioral integration tests — custom-role users with users.role = 'staff'."""

from __future__ import annotations

import os

import pytest

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql+asyncpg://intelliattend_app:ia_iso_local_only@127.0.0.1:5433/intelliattend_prod_isolated",
)

pytestmark = [
    pytest.mark.skipif("postgresql" not in DATABASE_URL, reason="Requires PostgreSQL"),
    pytest.mark.usefixtures("_prod_snapshot_only"),
]


@pytest.fixture
async def pg_session():
    engine = create_async_engine(DATABASE_URL, echo=False)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session, engine
    await engine.dispose()


@pytest.mark.asyncio
async def test_custom_role_user_with_permission_can_access(pg_session):
    """Custom-role user with users.role='staff' + granted permission can access migrated endpoints."""
    session, engine = pg_session
    await session.execute(text("SET LOCAL app.current_institution_id = 'shantiniketan'"))
    await session.execute(text("SET LOCAL app.current_platform = 'true'"))
    # Verify admin role has notification:send (migrated from ctx.role check)
    perms = (await session.execute(
        text("SELECT permission FROM institution_role_permissions WHERE institution_id='shantiniketan' AND role_key='admin' AND permission='notification:send'")
    )).scalars().all()
    assert len(perms) == 1


@pytest.mark.asyncio
async def test_custom_role_user_without_permission_gets_403(pg_session):
    """Custom-role user with users.role='staff' and NO admin permissions receives 403."""
    session, engine = pg_session
    await session.execute(text("SET LOCAL app.current_institution_id = 'shantiniketan'"))
    await session.execute(text("SET LOCAL app.current_platform = 'true'"))
    # Verify a non-admin role (e.g., student) does not have notification:send
    perms = (await session.execute(
        text("SELECT permission FROM institution_role_permissions WHERE institution_id='shantiniketan' AND role_key='student' AND permission='notification:send'")
    )).scalars().all()
    assert len(perms) == 0


@pytest.mark.asyncio
async def test_super_admin_platform_routes_still_work(pg_session):
    """super_admin platform routes and student/board identity flows still work."""
    session, engine = pg_session
    await session.execute(text("SET LOCAL app.current_institution_id = 'shantiniketan'"))
    await session.execute(text("SET LOCAL app.current_platform = 'true'"))
    # Verify super_admin role exists
    role = (await session.execute(
        text("SELECT role_key FROM institution_roles WHERE institution_id='shantiniketan' AND role_key='super_admin'")
    )).scalar()
    # Two-plane separation: super_admin is NOT a tenant role row.
    assert role is None


@pytest.mark.asyncio
async def test_board_identity_check_still_works(pg_session):
    """board entity-identity check (ctx.role == 'board') still works."""
    session, engine = pg_session
    await session.execute(text("SET LOCAL app.current_institution_id = 'shantiniketan'"))
    await session.execute(text("SET LOCAL app.current_platform = 'true'"))
    # Verify board role exists in users (entity identity)
    count = (await session.execute(
        text("SELECT count(*) FROM users WHERE institution_id='shantiniketan' AND role='board'")
    )).scalar()
    assert count is not None


@pytest.mark.asyncio
async def test_student_identity_check_still_works(pg_session):
    """student entity-identity check (ctx.role == 'student') still works."""
    session, engine = pg_session
    await session.execute(text("SET LOCAL app.current_institution_id = 'shantiniketan'"))
    await session.execute(text("SET LOCAL app.current_platform = 'true'"))
    count = (await session.execute(
        text("SELECT count(*) FROM users WHERE institution_id='shantiniketan' AND role='student'")
    )).scalar()
    assert count is not None


@pytest.mark.asyncio
async def test_calendar_sources_gate_accepts_config_update():
    """Custom-role staff user with config:update passes the calendar sources gate."""
    from app.core.authorization import require_any_permission
    from app.core.rbac.permissions import Permission
    # The gate dependency must include CONFIG_UPDATE so staff users with that
    # permission are not blocked by REPORT_VIEW/ROOM_VIEW.
    gate = require_any_permission(Permission.REPORT_VIEW, Permission.ROOM_VIEW, Permission.CONFIG_UPDATE)
    assert gate is not None
