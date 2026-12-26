"""Five-gate onboarding tables: source invariants and adversarial DB proof.

Source assertions always run. The PostgreSQL runtime assertion uses a properly
configured ``DATABASE_URL`` (plain postgresql://, not the asyncpg driver URL)
and rolls its probe rows back, so it never mutates the local development data.
In the current offline/SQLite architecture run it is skipped; live trigger
proof is reserved for P1-T6's scratch-DB bootstrap.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from sqlalchemy import DateTime, inspect

BACKEND = Path(__file__).resolve().parents[2]
MIGRATION = BACKEND / "alembic" / "versions" / "c4d8e9f1a2b3_onboarding_gate_records.py"
BOOTSTRAP = BACKEND / "schema" / "bootstrap.sql"

TABLES = ("tenant_onboarding_records", "tenant_handovers")


def _migration() -> str:
    return MIGRATION.read_text(encoding="utf-8")


def _bootstrap() -> str:
    return BOOTSTRAP.read_text(encoding="utf-8")


def _bootstrap_block() -> str:
    """Only the appended five-gate block, not legacy 15k-line DDL."""
    src = _bootstrap()
    marker = "-- Five-Gate Onboarding:"
    assert marker in src
    return src[src.index(marker):]


def test_models_register_both_tables():
    from app.models import TenantHandover, TenantOnboardingRecord  # noqa: F401

    metadata = TenantOnboardingRecord.metadata
    assert {t.name for t in metadata.tables.values()} >= set(TABLES)


def test_model_columns_are_typed_and_have_no_secret_fields():
    from app.models import TenantHandover, TenantOnboardingRecord

    record_cols = {c.name: c for c in inspect(TenantOnboardingRecord).columns}
    assert set(record_cols) == {
        "id", "institution_id", "version", "supersedes_id",
        "payload_json", "payload_sha256", "attestation_json", "created_at",
    }
    assert record_cols["version"].nullable is False
    assert record_cols["payload_json"].nullable is False
    assert record_cols["attestation_json"].nullable is False

    handover_cols = {c.name: c for c in inspect(TenantHandover).columns}
    assert set(handover_cols) == {
        "id", "institution_id", "operator_user_id", "firebase_uid",
        "operator_email", "onboarding_record_id", "payload_sha256_ref",
        "handed_over_by", "delivered_at",
    }
    assert not {c for c in handover_cols if "password" in c or "hash" in c or c == "updated_at"}

    for col in (record_cols["created_at"], handover_cols["delivered_at"]):
        assert isinstance(col.type, DateTime)
        assert col.type.timezone is True


@pytest.mark.parametrize("table,column", [
    ("tenant_onboarding_records", "created_at"),
    ("tenant_handovers", "delivered_at"),
])
def test_no_naive_timestamp_in_revision_or_bootstrap(table: str, column: str):
    assert "timestamp without time zone" not in _migration()
    block = _bootstrap_block()
    assert "timestamp without time zone" not in block
    assert f"{column} timestamp with time zone" in block
    assert table in block


def test_revision_and_bootstrap_declare_both_tables_and_constraints():
    migration = _migration()
    bootstrap = _bootstrap()
    for table in TABLES:
        assert table in migration
        assert f"public.{table}" in bootstrap
    assert "c4d8e9f1a2b3" in migration
    assert "version >= 1" in migration
    assert "length(payload_sha256) = 64" in migration
    assert "length(payload_sha256_ref) = 64" in migration
    # The revision expresses it through SQLAlchemy; the snapshot has SQL text.
    assert 'ondelete="RESTRICT"' in migration
    assert "ON DELETE RESTRICT" in bootstrap
    assert "UNIQUE (institution_id, version)" in bootstrap
    assert "UNIQUE (institution_id)" in bootstrap


def test_rls_policies_and_grants_are_declared():
    for src in (_migration(), _bootstrap()):
        assert "ENABLE ROW LEVEL SECURITY" in src
        assert "FORCE ROW LEVEL SECURITY" in src
        assert "tenant_isolation" in src
        assert "platform_admin_insert" in src
        assert "current_setting('app.current_platform', true) = 'true'" in src
        assert "institution_id::text = current_setting('app.current_institution_id', true)" in src
        assert "GRANT SELECT, INSERT" in src
        assert "REVOKE UPDATE, DELETE" in src
        assert "IF EXISTS (SELECT 1 FROM pg_roles" in src


def test_append_only_triggers_are_declared():
    for src in (_migration(), _bootstrap()):
        assert "prevent_onboarding_mutation" in src
        assert "BEFORE UPDATE OR DELETE" in src
    assert "trg_tenant_onboarding_record_immutable" in _bootstrap()
    assert "trg_tenant_handover_immutable" in _bootstrap()


@pytest.mark.postgres
@pytest.mark.asyncio
async def test_postgres_rejects_update_and_delete_on_both_tables():
    import asyncpg

    url = os.getenv("DATABASE_URL", "")
    if not url.startswith(("postgres://", "postgresql://")):
        pytest.skip("no PostgreSQL configured (plain postgresql:// DATABASE_URL required)")

    conn = await asyncpg.connect(url)
    try:
        await conn.execute("BEGIN")
        await conn.execute("SET LOCAL session_replication_role = replica")
        await conn.execute(
            "INSERT INTO organizations (id, name, slug, status) "
            "VALUES ('org_onb_probe','Fixture','onb-probe-group','active') ON CONFLICT (id) DO NOTHING"
        )
        await conn.execute(
            "INSERT INTO institutions (id, organization_id, name, status, created_at, updated_at, slug, "
            "timezone, isolation_mode, legal_name, display_name, institution_type, country, "
            "fiscal_year_start_month, progression_rule, entitlement_version) "
            "VALUES ('onb-probe-inst','org_onb_probe','Fixture','active',now(),now(),'onb-probe-inst',"
            "'UTC','pool','','','college','IN',7,'annual_grade',1) "
            "ON CONFLICT (id) DO NOTHING"
        )
        await conn.execute(
            "INSERT INTO tenant_onboarding_records "
            "(id, institution_id, version, payload_json, payload_sha256, attestation_json) "
            "VALUES ('onb-probe-record','onb-probe-inst',1,'{}'::jsonb,"
            "repeat('a',64),'{}'::jsonb) ON CONFLICT (id) DO NOTHING"
        )
        await conn.execute(
            "INSERT INTO tenant_handovers "
            "(id, institution_id, operator_user_id, firebase_uid, operator_email, "
            "onboarding_record_id, payload_sha256_ref, handed_over_by, delivered_at) "
            "VALUES ('onb-probe-handover','onb-probe-inst','probe-user','probe-uid',"
            "'probe@test.edu','onb-probe-record',repeat('b',64),'probe',now()) "
            "ON CONFLICT (id) DO NOTHING"
        )
        # Triggers were disabled only for seeding. Restore them before the
        # illegal writes, otherwise the assertions would prove nothing.
        await conn.execute("SET LOCAL session_replication_role = origin")

        illegal = (
            "UPDATE tenant_onboarding_records SET version=2 WHERE id='onb-probe-record'",
            "DELETE FROM tenant_onboarding_records WHERE id='onb-probe-record'",
            "UPDATE tenant_handovers SET operator_email='hack@test.edu' WHERE id='onb-probe-handover'",
            "DELETE FROM tenant_handovers WHERE id='onb-probe-handover'",
        )
        for statement in illegal:
            await conn.execute("SAVEPOINT illegal_probe")
            with pytest.raises(asyncpg.exceptions.PostgresError) as exc:
                await conn.execute(statement)
            assert "ONBOARDING_ROW_IMMUTABLE" in str(exc.value)
            await conn.execute("ROLLBACK TO SAVEPOINT illegal_probe")
            await conn.execute("RELEASE SAVEPOINT illegal_probe")
    finally:
        await conn.execute("ROLLBACK")
        await conn.close()


@pytest.mark.postgres
@pytest.mark.asyncio
async def test_postgres_constraints_reject_bad_rows():
    import asyncpg

    url = os.getenv("DATABASE_URL", "")
    if not url.startswith(("postgres://", "postgresql://")):
        pytest.skip("no PostgreSQL configured (plain postgresql:// DATABASE_URL required)")

    conn = await asyncpg.connect(url)
    try:
        await conn.execute("BEGIN")
        await conn.execute(
            "INSERT INTO organizations (id, name, slug, status) "
            "VALUES ('org_onb_ck','Fixture','onb-ck-group','active') ON CONFLICT (id) DO NOTHING"
        )
        await conn.execute(
            "INSERT INTO institutions (id, organization_id, name, status, created_at, updated_at, slug, "
            "timezone, isolation_mode, legal_name, display_name, institution_type, country, "
            "fiscal_year_start_month, progression_rule, entitlement_version) "
            "VALUES ('onb-ck-inst','org_onb_ck','Fixture','active',now(),now(),'onb-ck-inst',"
            "'UTC','pool','','','college','IN',7,'annual_grade',1) "
            "ON CONFLICT (id) DO NOTHING"
        )
        good = (
            "INSERT INTO tenant_onboarding_records "
            "(id, institution_id, version, payload_json, payload_sha256, attestation_json) "
            "VALUES ('onb-ck-record','onb-ck-inst',1,'{}'::jsonb,repeat('a',64),'{}'::jsonb)"
        )
        bad_statements = (
            "INSERT INTO tenant_onboarding_records "
            "(id, institution_id, version, payload_json, payload_sha256, attestation_json) "
            "VALUES ('onb-ck-v0','onb-ck-inst',0,'{}'::jsonb,repeat('a',64),'{}'::jsonb)",
            "INSERT INTO tenant_onboarding_records "
            "(id, institution_id, version, payload_json, payload_sha256, attestation_json) "
            "VALUES ('onb-ck-badsha','onb-ck-inst',2,'{}'::jsonb,'short','{}'::jsonb)",
        )
        await conn.execute(good)
        bad_statements += (
            "INSERT INTO tenant_onboarding_records "
            "(id, institution_id, version, payload_json, payload_sha256, attestation_json) "
            "VALUES ('onb-ck-dup','onb-ck-inst',1,'{}'::jsonb,repeat('a',64),'{}'::jsonb)",
        )
        for statement in bad_statements:
            await conn.execute("SAVEPOINT constraint_probe")
            with pytest.raises(asyncpg.exceptions.PostgresError):
                await conn.execute(statement)
            await conn.execute("ROLLBACK TO SAVEPOINT constraint_probe")
            await conn.execute("RELEASE SAVEPOINT constraint_probe")

        handover = (
            "INSERT INTO tenant_handovers "
            "(id, institution_id, operator_user_id, firebase_uid, operator_email, "
            "onboarding_record_id, payload_sha256_ref, handed_over_by, delivered_at) "
            "VALUES ('onb-ck-handover','onb-ck-inst','u','uid','ck@test.edu',"
            "'onb-ck-record',repeat('b',64),'probe',now())"
        )
        await conn.execute(handover)
        with pytest.raises(asyncpg.exceptions.PostgresError):
            await conn.execute(
                "INSERT INTO tenant_handovers "
                "(id, institution_id, operator_user_id, firebase_uid, operator_email, "
                "onboarding_record_id, payload_sha256_ref, handed_over_by, delivered_at) "
                "VALUES ('onb-ck-handover-dup','onb-ck-inst','u2','uid2','ck2@test.edu',"
                "'onb-ck-record',repeat('b',64),'probe',now())"
            )
    finally:
        await conn.execute("ROLLBACK")
        await conn.close()


@pytest.mark.postgres
@pytest.mark.asyncio
async def test_postgres_force_rls_tenant_isolation_and_platform_write():
    import asyncpg

    url = os.getenv("DATABASE_URL", "")
    app_url = os.getenv("APP_DATABASE_URL", "")
    if not url.startswith(("postgres://", "postgresql://")):
        pytest.skip("no PostgreSQL configured (plain postgresql:// DATABASE_URL required)")
    if not app_url.startswith(("postgres://", "postgresql://")):
        pytest.skip("no APP_DATABASE_URL configured for the non-superuser role")

    owner = await asyncpg.connect(url)
    app = await asyncpg.connect(app_url)
    try:
        await owner.execute("BEGIN")
        for tenant in ("onb-rls-a", "onb-rls-b"):
            await owner.execute(
                "INSERT INTO organizations (id, name, slug, status) "
                "VALUES ($1,'Fixture',$2,'active') ON CONFLICT (id) DO NOTHING",
                f"org_{tenant}", f"org-{tenant}",
            )
            await owner.execute(
                "INSERT INTO institutions (id, organization_id, name, status, created_at, updated_at, slug, "
                "timezone, isolation_mode, legal_name, display_name, institution_type, country, "
                "fiscal_year_start_month, progression_rule, entitlement_version) "
                "VALUES ($1,$2,'Fixture','active',now(),now(),$1,"
                "'UTC','pool','','','college','IN',7,'annual_grade',1) "
                "ON CONFLICT (id) DO NOTHING",
                tenant, f"org_{tenant}",
            )
            await owner.execute(
                "INSERT INTO tenant_onboarding_records "
                "(id, institution_id, version, payload_json, payload_sha256, attestation_json) "
                "VALUES ($1,$2,1,'{}'::jsonb,repeat('a',64),'{}'::jsonb) ON CONFLICT DO NOTHING",
                f"{tenant}-record", tenant,
            )
            await owner.execute(
                "INSERT INTO tenant_handovers "
                "(id, institution_id, operator_user_id, firebase_uid, operator_email, "
                "onboarding_record_id, payload_sha256_ref, handed_over_by, delivered_at) "
                "VALUES ($1,$2,'u','uid','rls@test.edu',$3,repeat('b',64),'probe',now()) "
                "ON CONFLICT DO NOTHING",
                f"{tenant}-handover", tenant, f"{tenant}-record",
            )
        # A tenant with a record but no handover, so the platform INSERT path
        # can prove it may write without violating UNIQUE(institution_id).
        await owner.execute(
            "INSERT INTO organizations (id, name, slug, status) "
            "VALUES ('org_onb_rls_platform','Fixture','org-onb-rls-platform','active') ON CONFLICT (id) DO NOTHING"
        )
        await owner.execute(
            "INSERT INTO institutions (id, organization_id, name, status, created_at, updated_at, slug, "
            "timezone, isolation_mode, legal_name, display_name, institution_type, country, "
            "fiscal_year_start_month, progression_rule, entitlement_version) "
            "VALUES ('onb-rls-platform','org_onb_rls_platform','Fixture','active',now(),now(),'onb-rls-platform',"
            "'UTC','pool','','','college','IN',7,'annual_grade',1) "
            "ON CONFLICT (id) DO NOTHING"
        )
        await owner.execute(
            "INSERT INTO tenant_onboarding_records "
            "(id, institution_id, version, payload_json, payload_sha256, attestation_json) "
            "VALUES ('onb-rls-platform-record','onb-rls-platform',1,'{}'::jsonb,"
            "repeat('a',64),'{}'::jsonb) ON CONFLICT DO NOTHING"
        )
        # The app-role connection is separate; owner rows must be committed
        # before FORCE RLS assertions can see them.
        await owner.execute("COMMIT")

        await app.execute("BEGIN")
        await app.execute("SET LOCAL app.current_platform = 'false'")
        await app.execute("SET LOCAL app.current_institution_id = 'onb-rls-a'")
        a_records = await app.fetch("SELECT id FROM public.tenant_onboarding_records")
        a_handovers = await app.fetch("SELECT id FROM public.tenant_handovers")
        assert {r["id"] for r in a_records} == {"onb-rls-a-record"}
        assert {r["id"] for r in a_handovers} == {"onb-rls-a-handover"}

        await app.execute("SAVEPOINT tenant_insert_probe")
        with pytest.raises(asyncpg.exceptions.PostgresError):
            await app.execute(
                "INSERT INTO tenant_onboarding_records "
                "(id, institution_id, version, payload_json, payload_sha256, attestation_json) "
                "VALUES ('onb-rls-tenant-insert','onb-rls-a',1,'{}'::jsonb,"
                "repeat('a',64),'{}'::jsonb)"
            )
        await app.execute("ROLLBACK TO SAVEPOINT tenant_insert_probe")
        await app.execute("RELEASE SAVEPOINT tenant_insert_probe")

        await app.execute("SET LOCAL app.current_platform = 'true'")
        platform_records = await app.fetch("SELECT id FROM public.tenant_onboarding_records")
        assert "onb-rls-b-record" in {r["id"] for r in platform_records}
        await app.execute(
            "INSERT INTO tenant_onboarding_records "
            "(id, institution_id, version, payload_json, payload_sha256, attestation_json) "
            "VALUES ('onb-rls-platform-v2','onb-rls-platform',2,'{}'::jsonb,"
            "repeat('a',64),'{}'::jsonb)"
        )
        await app.execute(
            "INSERT INTO tenant_handovers "
            "(id, institution_id, operator_user_id, firebase_uid, operator_email, "
            "onboarding_record_id, payload_sha256_ref, handed_over_by, delivered_at) "
            "VALUES ('onb-rls-platform-handover','onb-rls-platform','u','uid','rls@test.edu',"
            "'onb-rls-platform-v2',repeat('b',64),'probe',now())"
        )
    finally:
        await app.execute("ROLLBACK")
        await app.close()
        await owner.close()
