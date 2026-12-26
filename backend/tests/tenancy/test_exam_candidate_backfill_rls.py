"""PostgreSQL RLS and trigger compatibility for the Phase 2 candidate tables.

These are the checks SQLite cannot make: row-level security is a PostgreSQL
feature, and the two new tables only get their tenant guard and triggers when
migration ``0098`` runs against PostgreSQL.

They run against the migrated database the backfill targets, and are read-only
except for a single aborted insert that proves the selection-validation trigger
fires. Every write stays inside a transaction that is rolled back.

    INTELLIATTEND_TEST_POSTGRES=1 \
      DATABASE_URL=postgresql+asyncpg://... \
      python -m pytest tests/tenancy/test_exam_candidate_backfill_rls.py -m postgres

Without the flag the tests skip, because the default suite runs on SQLite.
"""

from __future__ import annotations

import os

import pytest

psycopg = pytest.importorskip("psycopg")

pytestmark = pytest.mark.postgres

TABLES = ("exam_paper_groups", "exam_final_paper_selections")
#: The same non-bypassing runtime role the tenant-leak test uses.
RUNTIME_ROLE = "intelliattend_app"


def _postgres_url() -> str | None:
    url = os.getenv("DATABASE_URL", "")
    if not url or url.startswith("sqlite"):
        return None
    for prefix in (
        "postgresql+asyncpg://",
        "postgresql+psycopg://",
        "postgresql+psycopg2://",
    ):
        if url.startswith(prefix):
            return "postgresql://" + url[len(prefix) :]
    return url


@pytest.fixture
def pg():
    url = _postgres_url()
    if not url:
        pytest.skip("no PostgreSQL configured (set DATABASE_URL to a postgres:// URL)")
    with psycopg.connect(url, autocommit=True) as conn:
        yield conn


@pytest.fixture
def runtime_role(pg):
    """The non-superuser role the application connects as.

    A superuser bypasses row-level security by definition, so the isolation
    probes must run as this role - otherwise they would pass no matter what
    the policy said.
    """
    pg.execute(
        "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '"
        + RUNTIME_ROLE
        + "') THEN CREATE ROLE "
        + RUNTIME_ROLE
        + " NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE; END IF; END $$;"
    )
    pg.execute(
        f"ALTER ROLE {RUNTIME_ROLE} NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE"
    )
    pg.execute(f"GRANT USAGE ON SCHEMA public TO {RUNTIME_ROLE}")
    pg.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {RUNTIME_ROLE}"
    )
    pg.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {RUNTIME_ROLE}")
    current_user = pg.execute("SELECT current_user").fetchone()[0]
    pg.execute(f"GRANT {RUNTIME_ROLE} TO {current_user}")
    return RUNTIME_ROLE


def _count(conn) -> int:
    return conn.execute("SELECT count(*) FROM exam_paper_groups").fetchone()[0]


def _set(conn, name: str, value: str) -> None:
    conn.execute("SELECT set_config(%s, %s, true)", (name, value))


# ── Structure ──────────────────────────────────────────────────────────────


def test_both_candidate_tables_force_row_level_security(pg) -> None:
    rows = pg.execute(
        "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
        "WHERE relname = ANY(%s)",
        (list(TABLES),),
    ).fetchall()
    assert {r[0] for r in rows} == set(TABLES)
    for name, enabled, forced in rows:
        assert enabled, f"{name} does not have row-level security enabled"
        assert forced, f"{name} does not FORCE row-level security"


def test_tenant_isolation_policy_is_present(pg) -> None:
    rows = pg.execute(
        "SELECT tablename, cmd FROM pg_policies WHERE tablename = ANY(%s) "
        "AND policyname = 'tenant_isolation'",
        (list(TABLES),),
    ).fetchall()
    assert {r[0] for r in rows} == set(TABLES)
    assert all(cmd == "ALL" for _name, cmd in rows)


def test_candidate_guards_and_functions_exist(pg) -> None:
    triggers = {
        r[0]
        for r in pg.execute(
            "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgname IN "
            "('trg_exam_final_selection_validate_version',"
            " 'trg_exam_papers_guard_final_selection')"
        ).fetchall()
    }
    assert triggers == {
        "trg_exam_final_selection_validate_version",
        "trg_exam_papers_guard_final_selection",
    }
    functions = {
        r[0]
        for r in pg.execute(
            "SELECT proname FROM pg_proc WHERE proname IN "
            "('exam_final_selection_validate_version',"
            " 'exam_paper_guard_final_selection')"
        ).fetchall()
    }
    assert functions == {
        "exam_final_selection_validate_version",
        "exam_paper_guard_final_selection",
    }


# ── Runtime behaviour ──────────────────────────────────────────────────────


def test_unset_tenant_sees_no_candidate_groups(pg, runtime_role) -> None:
    """No tenant means no rows. Fail closed."""
    with pg.transaction():
        pg.execute(f"SET LOCAL ROLE {runtime_role}")
        _set(pg, "app.current_institution_id", "")
        assert _count(pg) == 0


def test_a_tenant_sees_only_its_own_candidate_groups(pg, runtime_role) -> None:
    with pg.transaction():
        pg.execute(f"SET LOCAL ROLE {runtime_role}")

        _set(pg, "app.current_institution_id", "no-such-tenant")
        other = _count(pg)

        _set(pg, "app.current_institution_id", "mrcet")
        scoped = _count(pg)
        tenants = {
            r[0]
            for r in pg.execute(
                "SELECT DISTINCT institution_id FROM exam_paper_groups"
            ).fetchall()
        }

        _set(pg, "app.current_platform", "true")
        platform = _count(pg)

        assert other == 0, "another tenant must see none of these groups"
        assert tenants <= {"mrcet"}, "the scoped read must return one tenant only"
        assert scoped <= platform
        if platform:
            assert scoped > 0, "the owning tenant must see its own groups"


def test_validation_trigger_rejects_a_draft_version(pg) -> None:
    """A final selection may only reference a submitted or locked version."""

    # A submission whose paper also has a draft version: the DSA shape.
    row = pg.execute(
        "SELECT s.id, s.institution_id, s.paper_id, s.assignment_id, "
        "       s.submitted_by, p.group_id, p.examination_id, p.subject_name, "
        "       p.subject_code, v.id AS draft_version_id "
        "FROM exam_paper_submissions s "
        "JOIN exam_papers p ON p.id = s.paper_id "
        "JOIN exam_paper_versions v ON v.paper_id = s.paper_id "
        "     AND v.status = 'draft' AND v.id <> s.version_id "
        "WHERE p.group_id IS NOT NULL "
        "LIMIT 1"
    ).fetchone()
    if row is None:
        pytest.skip("no submitted paper with a sibling draft version to probe")

    (
        submission_id,
        institution_id,
        paper_id,
        assignment_id,
        faculty_user_id,
        group_id,
        examination_id,
        subject_name,
        subject_code,
        draft_version_id,
    ) = row

    with pg.transaction():
        _set(pg, "app.current_platform", "true")
        with pytest.raises(psycopg.errors.CheckViolation):
            pg.execute(
                "INSERT INTO exam_final_paper_selections ("
                "id, institution_id, group_id, examination_id, subject_name, "
                "subject_code, paper_id, version_id, submission_id, assignment_id, "
                "faculty_user_id, selected_by, selected_at"
                ") VALUES ("
                "'probe-selection', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now()"
                ")",
                (
                    institution_id,
                    group_id,
                    examination_id,
                    subject_name,
                    subject_code,
                    paper_id,
                    draft_version_id,
                    submission_id,
                    assignment_id,
                    faculty_user_id,
                    faculty_user_id,
                ),
            )
