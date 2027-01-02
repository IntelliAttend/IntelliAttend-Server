"""Governance: no schema drift between SQLAlchemy models and migrated DB.

When INTELLIATTEND_TEST_POSTGRES=1 is set (and DATABASE_URL points at a
migrated PostgreSQL database), this test introspects the live schema and fails
if any table or column declared in ``Base.metadata`` is missing from the DB.
"""

from __future__ import annotations

import os

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("INTELLIATTEND_TEST_POSTGRES") != "1",
    reason="Requires INTELLIATTEND_TEST_POSTGRES=1 and a migrated PostgreSQL DB",
)


def test_no_missing_tables_or_columns() -> None:
    url = os.environ.get("DATABASE_URL", "")
    if not url.startswith("postgres"):
        pytest.skip("DATABASE_URL must point at PostgreSQL")

    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

    from sqlalchemy import create_engine, inspect

    from app.core.config import settings  # noqa: F401
    from app.models import Base

    sync_url = url.replace("+asyncpg", "+psycopg2").replace("+aiosqlite", "")
    engine = create_engine(sync_url)
    insp = inspect(engine)

    db_tables = set(insp.get_table_names(schema="public"))
    model_tables = set(Base.metadata.tables.keys())

    missing_tables = sorted(model_tables - db_tables)
    assert not missing_tables, f"Missing tables: {missing_tables}"

    missing_columns: list[str] = []
    for tname, table in Base.metadata.tables.items():
        if tname not in db_tables:
            continue
        db_cols = {c["name"] for c in insp.get_columns(tname, schema="public")}
        for col in table.columns:
            if col.name not in db_cols:
                missing_columns.append(f"{tname}.{col.name}")
    assert not missing_columns, f"Missing columns: {missing_columns}"

    engine.dispose()
