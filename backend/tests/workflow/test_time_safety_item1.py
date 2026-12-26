"""Item 1 regression tests: no naive/aware crashes, no hardcoded IST."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2]


def test_as_utc_is_aware_and_naive_is_utc():
    from app.modules.sessions.service import _as_utc

    naive = _as_utc("2026-12-04T20:00:00")
    assert naive.tzinfo is not None
    assert naive == datetime(2026, 12, 4, 20, 0, tzinfo=UTC)

    offset = _as_utc("2026-12-05T01:30:00+05:30")
    assert offset == datetime(2026, 12, 4, 20, 0, tzinfo=UTC)

    # The old naive value raised TypeError against an aware cutoff.
    cutoff = datetime(2026, 12, 4, 19, 0, tzinfo=UTC)
    assert offset >= cutoff


def test_date_bounds_use_tenant_timezone():
    from app.modules.sessions.service import _date_bounds

    kolkata_start, kolkata_end = _date_bounds("2026-12-05", "2026-12-05", "Asia/Kolkata")
    ny_start, ny_end = _date_bounds("2026-12-05", "2026-12-05", "America/New_York")

    assert kolkata_start == datetime(2026, 12, 4, 18, 30, tzinfo=UTC)
    assert kolkata_end == datetime(2026, 12, 5, 18, 30, tzinfo=UTC)
    assert ny_start == datetime(2026, 12, 5, 5, 0, tzinfo=UTC)
    assert ny_end == datetime(2026, 12, 6, 5, 0, tzinfo=UTC)


def test_expiry_comparison_handles_naive_and_aware():
    from app.core.tenancy.expiry import is_expired

    now = datetime(2026, 12, 4, 20, 0, tzinfo=UTC)
    naive_past = datetime(2026, 12, 4, 19, 0, tzinfo=UTC).replace(tzinfo=None)
    naive_future = datetime(2026, 12, 4, 21, 0, tzinfo=UTC).replace(tzinfo=None)
    assert is_expired(naive_past, now=now) is True  # naive = UTC
    assert is_expired(naive_future, now=now) is False
    assert is_expired(datetime(2026, 12, 4, 19, 0, tzinfo=UTC), now=now) is True
    assert is_expired(None, now=now) is False


def test_no_hardcoded_ist_in_sessions_service():
    src = (BACKEND / "app" / "modules" / "sessions" / "service.py").read_text(encoding="utf-8")
    assert "IST_OFFSET" not in src
    assert "timedelta(hours=5, minutes=30)" not in src
    assert "_date_bounds(" in src


def test_submitted_at_orm_and_migration_are_timestamptz():
    model = (BACKEND / "app" / "models" / "attendance_session.py").read_text(encoding="utf-8")
    assert "UTCDateTime(timezone=True)" in model
    migration = (
        BACKEND / "alembic" / "versions" / "0118_submitted_at_timestamptz.py"
    ).read_text(encoding="utf-8")
    assert "TYPE timestamptz" in migration
    assert "AT TIME ZONE 'UTC'" in migration


@pytest.mark.postgres
@pytest.mark.asyncio
async def test_submitted_at_column_is_timestamptz_in_postgres():
    import asyncpg

    url = os.getenv("DATABASE_URL", "")
    if not url.startswith(("postgres://", "postgresql://")):
        pytest.skip("no PostgreSQL configured (set DATABASE_URL)")
    conn = await asyncpg.connect(url)
    try:
        data_type = await conn.fetchval(
            """
            select data_type from information_schema.columns
            where table_schema='public' and table_name='attendance_sessions'
              and column_name='submitted_at'
            """
        )
        assert data_type == "timestamp with time zone"
    finally:
        await conn.close()
