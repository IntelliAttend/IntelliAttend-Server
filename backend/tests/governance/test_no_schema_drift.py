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

    # Bootstrap-snapshot legacy exclusions: tables that are NOT created by
    # alembic migrations (they predate the migration chain) and therefore may
    # be absent from a fresh bootstrap snapshot. These are documented legacy
    # gaps, NOT new drift. `platform_support_sessions` and `transport_zones`
    # are deliberately NOT excluded - they must exist via qa0131/qa0133.
    BOOTSTRAP_SNAPSHOT_LEGACY_EXCLUSIONS = {
        "course_offerings",
        "id_card_orders",
        "id_card_templates",
        "id_cards",
        "idcard_configuration_audit",
        "idcard_feature_catalog",
        "idcard_institution_admins",
        "idcard_institution_audit",
        "idcard_institution_features",
        "idcard_institution_settings",
        "idcard_institution_templates",
        "idcard_platform_admin_roles",
        "idcard_qr_configurations",
        "idcard_rfid_settings",
        "idcard_short_tokens",
        "idcard_template_blueprints",
        "idcard_template_versions",
        "idcard_user_capabilities",
        "idcard_workflow_configs",
        "idcard_workflow_presets",
        "rfid_access_policies",
        "rfid_assignments",
        "rfid_card_events",
        "rfid_physical_cards",
        "rfid_readers",
        "rfid_tap_events",
        "rfid_uid_blacklist",
        "rfid_zones",
        "timetable_entries",
        "timetable_entry_overrides",
    }
    allowed_missing = model_tables & BOOTSTRAP_SNAPSHOT_LEGACY_EXCLUSIONS
    effective_model_tables = model_tables - allowed_missing

    missing_tables = sorted(effective_model_tables - db_tables)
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
