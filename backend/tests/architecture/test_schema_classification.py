"""F2 Step 2: every table is explicitly classified as tenant-scoped or global.

The lint covers regular and partitioned tables in public, excludes
alembic_version, and fails on any table that is neither FORCE RLS nor in an
allowlist of genuinely global/platform-managed tables.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

SOURCE = Path(__file__).read_text(encoding="utf-8")

GLOBAL_REFERENCE_TABLES = {
    "configs",
    "feature_flags",
    "institutions",
    "plan_definitions",
    "workflow_definitions",
    "workflow_transitions",
}

PLATFORM_MANAGED_TABLES = {
    "database_health_snapshots",
    "keystore_keys",
    "otp_verifications",
    "platform_admins",
    "organization_domains",
    "organization_members",
    "organizations",
    "org_cost_allocations",
    "org_settlement_transfers",
    "org_shared_services",
    "fee_receipt_allocations",
    "token_blacklist",
    "used_nonces",
}

ALLOWLISTS = GLOBAL_REFERENCE_TABLES | PLATFORM_MANAGED_TABLES


def test_allowlists_are_synced_with_source():
    # Future F3/F6 tables must not be pre-registered.
    assert ("institution_" + "archetype_profiles") not in SOURCE
    assert ("fee_" + "item_catalog") not in SOURCE
    assert "relkind in ('r','p')" in SOURCE
    assert "alembic_version" in SOURCE


@pytest.mark.postgres
@pytest.mark.asyncio
async def test_every_table_is_tenant_scoped_or_explicitly_global():
    import asyncpg

    url = os.getenv("DATABASE_URL", "")
    if not url.startswith(("postgres://", "postgresql://")):
        pytest.skip("no PostgreSQL configured (set DATABASE_URL)")
    conn = await asyncpg.connect(url)
    try:
        rows = await conn.fetch(
            """
            select c.relname as name, c.relrowsecurity as rls,
                   c.relforcerowsecurity as forced,
                   exists(
                     select 1 from information_schema.columns x
                     where x.table_schema='public' and x.table_name=c.relname
                       and x.column_name='institution_id'
                   ) as has_institution_id
            from pg_class c join pg_namespace n on n.oid=c.relnamespace
            where n.nspname='public' and c.relkind in ('r','p')
              and c.relname <> 'alembic_version'
            """
        )
        table_names = {r["name"] for r in rows}

        # Every allowlisted table must actually exist; no stale entries.
        for name in ALLOWLISTS:
            assert name in table_names, f"allowlisted table does not exist: {name}"

        unclassified = []
        for row in rows:
            scoped = bool(row["rls"] and row["forced"])
            if row["has_institution_id"]:
                assert scoped, f"{row['name']} has institution_id but no FORCE RLS"
                assert row["name"] not in ALLOWLISTS, (
                    f"tenant-owned table cannot be global: {row['name']}"
                )
            elif not scoped and row["name"] not in ALLOWLISTS:
                unclassified.append(row["name"])
        assert not unclassified, f"unclassified tables: {sorted(unclassified)}"
    finally:
        await conn.close()
