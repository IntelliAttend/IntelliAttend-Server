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
    """A connection to the migrated database, in a transaction.

    The transaction is rolled back at the end, so a test that writes
    leaves nothing behind.
    """
    url = _postgres_url()
    if not url:
        pytest.skip("no PostgreSQL configured (set DATABASE_URL to a postgres:// URL)")
    with psycopg.connect(url, autocommit=False) as conn:
        yield conn
        conn.rollback()
