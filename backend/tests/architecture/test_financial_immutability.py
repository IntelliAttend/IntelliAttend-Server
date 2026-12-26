"""F2: financial rows are immutable by database law, not by convention.

Source assertions always run. Runtime assertions run only when a PostgreSQL
DATABASE_URL is configured, and are fully rolled back.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

MIGRATION = (
    Path(__file__).resolve().parents[2]
    / "alembic"
    / "versions"
    / "0112_financial_immutability.py"
)
TABLES = (
    "fee_agreement_lines",
    "fee_receipts",
    "fee_adjustments",
    "fee_refunds",
)


def _source() -> str:
    return MIGRATION.read_text(encoding="utf-8")


def test_migration_uses_jsonb_allowlist_not_column_denylist():
    src = _source()
    assert "to_jsonb(NEW) - mutable" in src
    assert "to_jsonb(OLD) - mutable" in src
    assert "IS DISTINCT FROM" in src
    assert "NEW.amount IS DISTINCT FROM OLD.amount" not in src
    assert "NEW.student_id IS DISTINCT FROM OLD.student_id" not in src


def test_migration_revokes_delete_and_agreement_line_update():
    src = _source()
    assert "REVOKE DELETE" in src
    assert "REVOKE UPDATE ON fee_agreement_lines" in src
    assert "BEFORE UPDATE OR DELETE ON {table}" in src
    for table in TABLES:
        assert f'"{table}"' in src


def test_migration_declares_future_column_immutability():
    # The allowlist must be per-table and contain only lifecycle columns.
    src = _source()
    assert "WHEN 'fee_receipts' THEN ARRAY['cancelled_at','cancelled_by','remarks']" in src
    assert "WHEN 'fee_adjustments' THEN ARRAY['approved_at','approved_by','reason']" in src
    assert "status','workflow_instance_id','paid_at','paid_by','updated_at" in src
    assert "ELSE ARRAY[]::text[]" in src


pytestmark = pytest.mark.postgres


async def _connection():
    import asyncpg

    url = os.getenv("DATABASE_URL", "")
    if not url.startswith(("postgres://", "postgresql://")):
        pytest.skip("no PostgreSQL configured (set DATABASE_URL)")
    return await asyncpg.connect(url)


@pytest.mark.asyncio
async def test_triggers_reject_immutable_mutations_but_allow_lifecycle():
    import asyncpg

    conn = await _connection()
    try:
        # Contract: trigger function uses JSONB allowlist.
        definition = await conn.fetchval(
            "select prosrc from pg_proc where proname='prevent_financial_mutation'"
        )
        assert definition is not None
        assert "to_jsonb(NEW) - mutable" in definition

        for table in TABLES:
            count = await conn.fetchval(
                "select count(*) from pg_trigger "
                "where tgname='trg_financial_immutable' "
                "and tgrelid=$1::regclass and not tgisinternal",
                table,
            )
            assert count == 1, f"{table} must have the immutability trigger"

        # The PG CI database is rebuilt from the schema snapshot and has no
        # data. Seed minimal rows so the trigger statements actually touch a
        # row. FK checks are disabled only for this seed; triggers are restored
        # before the illegal-update assertions below.
        async with conn.transaction():
            await conn.execute("SET LOCAL session_replication_role = replica")
            await conn.execute(
                "INSERT INTO organizations (id, name, slug, status) "
                "VALUES ('org_fin_inst','Fixture','fin-group','active') ON CONFLICT (id) DO NOTHING"
            )
            await conn.execute(
                "INSERT INTO institutions (id, organization_id, name, status, created_at, updated_at, slug, "
                "timezone, isolation_mode, legal_name, display_name, institution_type, country, "
                "fiscal_year_start_month, progression_rule, entitlement_version) "
                "VALUES ('fin-inst','org_fin_inst','Fixture','active',now(),now(),'fin-inst','UTC','pool',"
                "'','','college','IN',7,'annual_grade',1) ON CONFLICT (id) DO NOTHING"
            )
            await conn.execute(
                "INSERT INTO users (id, institution_id, email, role, name, is_active, "
                "created_at, updated_at, is_test_account) "
                "VALUES ('fin-stu','fin-inst','fin@test.edu','student','Fixture Student',true,"
                "now(),now(),true) ON CONFLICT (id) DO NOTHING"
            )
            await conn.execute(
                "INSERT INTO fee_receipts (id, institution_id, student_id, number, amount, "
                "mode, received_at, created_at, currency_code) "
                "VALUES ('fin-r1','fin-inst','fin-stu','FIN-1',100,'cash',now(),now(),'INR') "
                "ON CONFLICT (id) DO NOTHING"
            )
            await conn.execute(
                "INSERT INTO fee_adjustments (id, institution_id, student_id, kind, amount, "
                "created_at, currency_code) "
                "VALUES ('fin-a1','fin-inst','fin-stu','discount',10,now(),'INR') "
                "ON CONFLICT (id) DO NOTHING"
            )
            await conn.execute(
                "INSERT INTO fee_agreement_lines (id, institution_id, agreement_id, head_id, "
                "agreed_amount, created_at, currency_code) "
                "VALUES ('fin-l1','fin-inst','fin-agr','fin-head',100,now(),'INR') "
                "ON CONFLICT (id) DO NOTHING"
            )

        # Each rejected statement gets its own savepoint so the outer
        # transaction stays usable for the legal-update assertions.
        illegal = (
            "UPDATE fee_receipts SET amount = amount + 1",
            "DELETE FROM fee_receipts",
            "UPDATE fee_agreement_lines SET agreed_amount = 1",
            "UPDATE fee_adjustments SET amount = amount + 1",
        )
        for sql in illegal:
            with pytest.raises(asyncpg.exceptions.PostgresError):
                async with conn.transaction():
                    await conn.execute(sql)

        # Legal lifecycle updates must pass (rolled back by the transaction).
        async with conn.transaction():
            await conn.execute(
                "UPDATE fee_receipts SET remarks = coalesce(remarks,'') || '[test]' "
                "WHERE id = 'fin-r1'"
            )
            await conn.execute(
                "UPDATE fee_adjustments SET reason = '[test]' WHERE id = 'fin-a1'"
            )
            await conn.execute(
                "UPDATE fee_refunds SET status = 'approved' WHERE id = 'fin-f1'"
            )
    finally:
        await conn.close()
