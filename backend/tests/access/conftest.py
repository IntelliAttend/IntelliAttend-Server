"""Shared fixtures for access integration tests (real Postgres)."""

from __future__ import annotations

import os

import pytest

psycopg = pytest.importorskip("psycopg")


def _postgres_url() -> str | None:
    url = os.getenv("DATABASE_URL", "")
    if not url or url.startswith("sqlite"):
        return None
    for prefix in ("postgresql+asyncpg://", "postgresql+psycopg://", "postgresql+psycopg2://"):
        if url.startswith(prefix):
            return "postgresql://" + url[len(prefix):]
    return url


@pytest.fixture
async def pg_async_session():
    url = _postgres_url()
    if not url:
        pytest.skip("no PostgreSQL configured")

    from sqlalchemy import event
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    async_url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
    engine = create_async_engine(async_url)
    connection = await engine.connect()
    outer = await connection.begin()
    factory = async_sessionmaker(bind=connection, expire_on_commit=False)
    session = factory()
    await session.begin_nested()
    from sqlalchemy import text
    await session.execute(text("SET LOCAL app.current_platform = 'true'"))

    @event.listens_for(session.sync_session, "after_transaction_end")
    def _restart_savepoint(sess, transaction):
        if not transaction.nested and not sess.in_nested_transaction():
            sess.begin_nested()

    try:
        yield session
    finally:
        await session.close()
        await outer.rollback()
        await connection.close()
        await engine.dispose()


@pytest.fixture
def pg_session():
    url = _postgres_url()
    if not url:
        pytest.skip("no PostgreSQL configured")
    with psycopg.connect(url, autocommit=False) as conn:
        yield conn
        conn.rollback()


