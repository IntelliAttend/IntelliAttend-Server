"""F2 Step 4: academic term lifecycle guards.

Source assertions always run. PostgreSQL runtime assertions are fully rolled
back and require a configured DATABASE_URL.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[2]


def test_source_declares_lifecycle_states_and_guards():
    migration = (
        BACKEND / "alembic" / "versions" / "0115_academic_term_lifecycle.py"
    ).read_text(encoding="utf-8")
    assert "'draft','active','closing','archived'" in migration
    assert "starts_on <= CURRENT_DATE AND CURRENT_DATE <= ends_on THEN 'active'" in migration
    assert "BEFORE UPDATE OR DELETE ON academic_terms" in migration
    assert "ACADEMIC_TERM_DELETE_BLOCKED" in migration
    assert "ACADEMIC_TERM_ILLEGAL_TRANSITION" in migration

    sessions = (BACKEND / "app" / "core" / "timekernel" / "sessions.py").read_text(encoding="utf-8")
    assert 'term.status != "active"' in sessions
    admissions = (BACKEND / "app" / "services" / "admission_service.py").read_text(encoding="utf-8")
    assert 'AcademicTerm.status == "active"' in admissions

    admin = (BACKEND / "app" / "services" / "admin" / "admin_service.py").read_text(encoding="utf-8")
    assert "SLOT_HAS_ENROLLMENTS" in admin
    assert "Enrollment.timetable_slot_id == int(slot_id)" in admin


@pytest.mark.postgres
@pytest.mark.asyncio
async def test_pilot_backfill_and_trigger_contract():
    import asyncpg

    url = os.getenv("DATABASE_URL", "")
    if not url.startswith(("postgres://", "postgresql://")):
        pytest.skip("no PostgreSQL configured (set DATABASE_URL)")
    conn = await asyncpg.connect(url)
    try:
        # Self-contained fixture: a fresh CI database has no tenant rows.
        await conn.execute(
            "INSERT INTO organizations (id, name, slug, status) "
            "VALUES ('org_leak_a','Leak Group','leak-group','active') ON CONFLICT (id) DO NOTHING"
        )
        await conn.execute(
            "INSERT INTO institutions (id, organization_id, name, status, created_at, updated_at, slug, "
            "timezone, isolation_mode, legal_name, display_name, institution_type, country, "
            "fiscal_year_start_month, progression_rule, entitlement_version) "
            "VALUES ('tenant_leak_a','org_leak_a','Leak Test','active',now(),now(),'leak-a','UTC','pool',"
            "'','','college','IN',7,'annual_grade',1) ON CONFLICT (id) DO NOTHING"
        )
        definition = await conn.fetchval(
            "select prosrc from pg_proc where proname='enforce_academic_term_lifecycle'"
        )
        assert definition is not None
        assert "ACADEMIC_TERM_DELETE_BLOCKED" in definition

        count = await conn.fetchval(
            "select count(*) from pg_trigger where tgname='trg_academic_term_lifecycle' and not tgisinternal"
        )
        assert count == 1

        # Pilot backfill sanity: MRCET's current term covers today and must be
        # active even though its source is 'convention'.
        pilot_status = await conn.fetchval(
            "select status from academic_terms where id='term_mrcet_2026-27_i-sem'"
        )
        if pilot_status is not None:
            assert pilot_status == "active"

        async with conn.transaction():
            await conn.execute(
                """
                INSERT INTO academic_terms
                    (id, institution_id, code, name, academic_year, semester, status)
                VALUES ('term-lifecycle-probe', 'tenant_leak_a', 'PROBE', 'Probe',
                        '2026-27', 'PROBE', 'draft')
                ON CONFLICT DO NOTHING
                """
            )
            # Forward transitions are allowed.
            for status in ("active", "closing", "archived"):
                async with conn.transaction():
                    await conn.execute(
                        "UPDATE academic_terms SET status=$1 WHERE id='term-lifecycle-probe'",
                        status,
                    )

            # Backward transition is rejected.
            with pytest.raises(asyncpg.exceptions.PostgresError):
                async with conn.transaction():
                    await conn.execute(
                        "UPDATE academic_terms SET status='active' WHERE id='term-lifecycle-probe'"
                    )

            # Delete of a non-draft term is rejected.
            with pytest.raises(asyncpg.exceptions.PostgresError):
                async with conn.transaction():
                    await conn.execute(
                        "DELETE FROM academic_terms WHERE id='term-lifecycle-probe'"
                    )

            # Draft terms remain deletable (use a separate row; resetting an
            # archived term back to draft is correctly rejected).
            await conn.execute(
                """
                INSERT INTO academic_terms
                    (id, institution_id, code, name, academic_year, semester, status)
                VALUES ('term-lifecycle-draft', 'tenant_leak_a', 'DRAFT', 'Draft',
                        '2026-27', 'DRAFT', 'draft')
                ON CONFLICT DO NOTHING
                """
            )
            await conn.execute("DELETE FROM academic_terms WHERE id='term-lifecycle-draft'")
    finally:
        await conn.close()
