"""The stale-board sweep runs without a request context, once per live tenant."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.services.board_runtime import BoardRuntime


@pytest.fixture
async def runtime_db(monkeypatch):
    from app.models.base import Base
    from app.models.board_heartbeat import BoardHeartbeat
    from app.models.institution import Institution

    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(
            Base.metadata.create_all,
            tables=[Institution.__table__, BoardHeartbeat.__table__],
        )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        for tenant_id, status in (("live-a", "active"), ("suspended-b", "suspended")):
            db.add(
                Institution(
                    id=tenant_id,
                    name=tenant_id,
                    slug=tenant_id,
                    timezone="UTC",
                    status=status,
                )
            )
        stale = datetime.now(UTC) - timedelta(minutes=40)
        db.add(
            BoardHeartbeat(
                institution_id="live-a", board_id="board-a", last_heartbeat_at=stale
            )
        )
        db.add(
            BoardHeartbeat(
                institution_id="suspended-b", board_id="board-b", last_heartbeat_at=stale
            )
        )
        await db.commit()

    monkeypatch.setattr("app.core.database.get_session_factory", lambda: factory)
    monkeypatch.setattr(
        BoardRuntime, "_board_is_alive", lambda self, board_id: _false()
    )
    yield engine
    await engine.dispose()


async def _false():
    return False


@pytest.mark.asyncio
async def test_stale_board_sweep_scopes_each_tenant_without_request_context(runtime_db, monkeypatch):
    from app.core.tenancy.context import clear_tenant_context, get_tenant_context
    from app.services import board_runtime

    # The global test fixture installs a tenant context; the real supervisor
    # has none, so reproduce that explicitly.
    clear_tenant_context()
    assert get_tenant_context() is None

    async def _end_session(*args, **kwargs):
        return None

    monkeypatch.setattr(
        "app.services.session_engine.session_engine.end_session", _end_session
    )
    monkeypatch.setattr(
        "app.services.runtime_state_store.runtime_state_store.get_board_binding",
        lambda bid: _none(),
    )

    stale = await BoardRuntime().check_stale_boards()
    assert stale == ["board-a"]


async def _none():
    return None
