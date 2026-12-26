"""Edge case #2: platform audit is immutable and commit-guarded.

Source assertions always run. PostgreSQL runtime assertions use a configured
DATABASE_URL and mutate only a rehearsal copy.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2]


def test_source_declares_audit_immutability_and_commit_guard():
    migration = (
        BACKEND / "alembic" / "versions" / "0117_platform_audit_immutability.py"
    ).read_text(encoding="utf-8")
    assert "BEFORE UPDATE OR DELETE ON platform_audit_events" in migration
    assert "REVOKE UPDATE, DELETE ON platform_audit_events" in migration

    hook = (BACKEND / "app" / "core" / "tenant_session.py").read_text(encoding="utf-8")
    assert "before_commit" in hook
    assert "PLATFORM_AUDIT_REQUIRED" in hook
    assert 'getattr(ctx, "status", "") != "platform"' in hook

    service = (BACKEND / "app" / "modules" / "platform" / "service.py").read_text(encoding="utf-8")
    assert "platform_audit_event_ids" in service


@pytest.mark.postgres
@pytest.mark.asyncio
async def test_postgres_audit_table_is_immutable():
    import asyncpg

    url = os.getenv("DATABASE_URL", "")
    if not url.startswith(("postgres://", "postgresql://")):
        pytest.skip("no PostgreSQL configured (set DATABASE_URL)")
    conn = await asyncpg.connect(url)
    try:
        async with conn.transaction():
            await conn.execute(
                """
                INSERT INTO platform_audit_events (id, actor_id, action)
                VALUES ('pa-immutability-probe', 'probe', 'PROBE')
                ON CONFLICT DO NOTHING
                """
            )
            with pytest.raises(asyncpg.exceptions.PostgresError):
                await conn.execute(
                    "UPDATE platform_audit_events SET action='HACK' WHERE id='pa-immutability-probe'"
                )
            with pytest.raises(asyncpg.exceptions.PostgresError):
                await conn.execute(
                    "DELETE FROM platform_audit_events WHERE id='pa-immutability-probe'"
                )
    finally:
        await conn.close()


@pytest.mark.postgres
@pytest.mark.asyncio
async def test_platform_mutation_requires_audit_in_same_transaction():
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    from app.core.tenancy.context import clear_tenant_context, set_platform_context
    from app.models.institution import Institution
    from app.modules.platform.service import record_audit

    url = os.getenv("DATABASE_URL", "")
    if not url.startswith(("postgres://", "postgresql://")):
        pytest.skip("no PostgreSQL configured (set DATABASE_URL)")
    engine = create_async_engine(url.replace("postgresql://", "postgresql+asyncpg://"))

    # Self-contained fixture: a fresh CI database has no tenant rows.
    import asyncpg

    seed = await asyncpg.connect(url)
    try:
        await seed.execute(
            "INSERT INTO organizations (id, name, slug, status) "
            "VALUES ('org_leak_a','Leak Group','leak-group','active') ON CONFLICT (id) DO NOTHING"
        )
        await seed.execute(
            "INSERT INTO institutions (id, organization_id, name, status, created_at, updated_at, slug, "
            "timezone, isolation_mode, legal_name, display_name, institution_type, country, "
            "fiscal_year_start_month, progression_rule, entitlement_version, unit_type) "
            "VALUES ('tenant_leak_a','org_leak_a','Leak Test','active',now(),now(),'leak-a','UTC','pool',"
            "'','','college','IN',7,'annual_grade',1,'academic') ON CONFLICT (id) DO NOTHING"
        )
    finally:
        await seed.close()

    set_platform_context(user_id="audit-probe")
    try:
        # Without an audit row the commit must be rejected.
        async with AsyncSession(engine, expire_on_commit=False) as session:
            row = await session.scalar(
                select(Institution).where(Institution.id == "tenant_leak_a")
            )
            row.name = "audit-probe-no-audit"
            with pytest.raises(RuntimeError, match="PLATFORM_AUDIT_REQUIRED"):
                await session.commit()
            await session.rollback()

        # With record_audit in the same transaction the commit succeeds.
        async with AsyncSession(engine, expire_on_commit=False) as session:
            row = await session.scalar(
                select(Institution).where(Institution.id == "tenant_leak_a")
            )
            original = row.name
            row.name = "audit-probe-with-audit"
            await record_audit(
                session, actor_id="audit-probe", actor_email=None,
                institution_id="tenant_leak_a", action="AUDIT_PROBE",
            )
            await session.commit()
            assert row.name == "audit-probe-with-audit"

        async with AsyncSession(engine, expire_on_commit=False) as session:
            row = await session.scalar(
                select(Institution).where(Institution.id == "tenant_leak_a")
            )
            row.name = original
            await record_audit(
                session, actor_id="audit-probe", actor_email=None,
                institution_id="tenant_leak_a", action="AUDIT_PROBE_RESTORE",
            )
            await session.commit()
    finally:
        clear_tenant_context()
        await engine.dispose()
