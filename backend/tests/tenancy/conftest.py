"""A real PostgreSQL for the tenancy tests.

Several of these tests are about behaviour that SQLite does not have at
all — row-level security, session variables, CHECK constraints. They skip
themselves when no PostgreSQL is reachable, so the suite still runs on a
laptop with only SQLite.

    INTELLIATTEND_TEST_POSTGRES=1 DATABASE_URL=postgresql://... \
        python -m pytest tests/tenancy
"""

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
            return "postgresql://" + url[len(prefix) :]
    return url


@pytest.fixture
def pg_session():
    """A raw connection to the migrated database, in a transaction.

    Used by the SQL-level RLS tests. The transaction is rolled back at the
    end, so a test that writes leaves nothing behind.
    """
    url = _postgres_url()
    if not url:
        pytest.skip("no PostgreSQL configured (set DATABASE_URL to a postgres:// URL)")
    with psycopg.connect(url, autocommit=False) as conn:
        yield conn
        conn.rollback()


@pytest.fixture
async def pg_async_session():
    """An async SQLAlchemy session, for tests that use ORM models.

    The access-resolution tests add ORM objects and call ``await flush()``;
    a raw psycopg connection cannot do that. This fixture gives them a real
    AsyncSession on the same PostgreSQL database and rolls it back at the
    end so the rehearsal database stays clean.
    """
    url = _postgres_url()
    if not url:
        pytest.skip("no PostgreSQL configured (set DATABASE_URL to a postgres:// URL)")

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    async_url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
    engine = create_async_engine(async_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session
        await session.rollback()
    await engine.dispose()
