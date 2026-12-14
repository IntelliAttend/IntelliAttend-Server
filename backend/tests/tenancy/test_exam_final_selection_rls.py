"""PostgreSQL guarantees for final-paper selection.

The plain SQLite suite proves the service contract; these tests prove the
database backstops that only PostgreSQL enforces:

* one *active* selection per candidate group (partial unique index),
* a selection may only reference a submitted/locked version,
* the selected final paper cannot be archived while it is the active choice.

Every write stays inside the ``pg_session`` transaction, which the shared
fixture rolls back, so the working database is never changed.

    INTELLIATTEND_TEST_POSTGRES=1 \
      DATABASE_URL=postgresql+asyncpg://... \
      python -m pytest tests/tenancy/test_exam_final_selection_rls.py -m postgres
"""

from __future__ import annotations

import pytest

psycopg = pytest.importorskip("psycopg")

pytestmark = pytest.mark.postgres

#: The same non-bypassing runtime role the tenant-leak test uses.
RUNTIME_ROLE = "intelliattend_app"


@pytest.fixture
def runtime_role(pg_session):
    """Run the RLS probe as a role that cannot bypass row-level security."""

    pg_session.execute(
        "DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '"
        + RUNTIME_ROLE
        + "') THEN CREATE ROLE "
        + RUNTIME_ROLE
        + " NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE; END IF; END $$;"
    )
    pg_session.execute(
        f"ALTER ROLE {RUNTIME_ROLE} NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE"
    )
    pg_session.execute(f"GRANT USAGE ON SCHEMA public TO {RUNTIME_ROLE}")
    pg_session.execute(
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {RUNTIME_ROLE}"
    )
    current_user = pg_session.execute("SELECT current_user").fetchone()[0]
    pg_session.execute(f"GRANT {RUNTIME_ROLE} TO {current_user}")
    return RUNTIME_ROLE

_SELECTABLE = """
SELECT s.id, s.institution_id, s.paper_id, s.version_id, s.assignment_id,
       s.submitted_by, a.faculty_user_id,
       p.group_id, p.examination_id, p.subject_name, p.subject_code,
       d.id AS draft_version_id
FROM exam_paper_submissions s
JOIN exam_papers p ON p.id = s.paper_id
JOIN exam_paper_versions v ON v.id = s.version_id
JOIN exam_paper_assignments a ON a.id = s.assignment_id
LEFT JOIN exam_paper_versions d
       ON d.paper_id = s.paper_id AND d.status = 'draft' AND d.id <> s.version_id
WHERE p.group_id IS NOT NULL
  AND v.status IN ('submitted', 'locked')
  AND s.assignment_id IS NOT NULL
ORDER BY p.paper_code
LIMIT 1
"""

#: Same shape, but only a paper that really has a sibling draft version.
_SELECTABLE_WITH_DRAFT = """
SELECT s.id, s.institution_id, s.paper_id, s.version_id, s.assignment_id,
       s.submitted_by, a.faculty_user_id,
       p.group_id, p.examination_id, p.subject_name, p.subject_code,
       d.id AS draft_version_id
FROM exam_paper_submissions s
JOIN exam_papers p ON p.id = s.paper_id
JOIN exam_paper_versions v ON v.id = s.version_id
JOIN exam_paper_assignments a ON a.id = s.assignment_id
JOIN exam_paper_versions d
       ON d.paper_id = s.paper_id AND d.status = 'draft' AND d.id <> s.version_id
WHERE p.group_id IS NOT NULL
  AND v.status IN ('submitted', 'locked')
  AND s.assignment_id IS NOT NULL
ORDER BY p.paper_code
LIMIT 1
"""


def _selectable(pg, *, require_draft: bool = False):
    row = pg.execute(
        _SELECTABLE_WITH_DRAFT if require_draft else _SELECTABLE
    ).fetchone()
    if row is None:
        pytest.skip("no submitted paper with a candidate group to probe")
    keys = [
        "submission_id",
        "institution_id",
        "paper_id",
        "version_id",
        "assignment_id",
        "submitted_by",
        "faculty_user_id",
        "group_id",
        "examination_id",
        "subject_name",
        "subject_code",
        "draft_version_id",
    ]
    return dict(zip(keys, row))


def _prepare(pg, row) -> None:
    """Make the probe paper selectable inside this (rolled-back) transaction.

    Some live papers are in Trash, which the validation trigger correctly
    refuses. The probe only needs a structurally valid paper, so it revives
    the row for the duration of the test; the fixture rolls everything back.
    """

    pg.execute("SELECT set_config('app.current_platform', 'true', true)")
    pg.execute(
        "UPDATE exam_papers SET deleted_at = NULL, status = 'locked' WHERE id = %s",
        (row["paper_id"],),
    )


def _insert(pg, row, *, selection_id: str, version_id: str | None = None) -> None:
    pg.execute("SELECT set_config('app.current_platform', 'true', true)")
    pg.execute(
        "INSERT INTO exam_final_paper_selections ("
        "id, institution_id, group_id, examination_id, subject_name, subject_code, "
        "paper_id, version_id, submission_id, assignment_id, faculty_user_id, "
        "selected_by, selected_at"
        ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())",
        (
            selection_id,
            row["institution_id"],
            row["group_id"],
            row["examination_id"],
            row["subject_name"],
            row["subject_code"],
            row["paper_id"],
            version_id or row["version_id"],
            row["submission_id"],
            row["assignment_id"],
            row["faculty_user_id"],
            row["submitted_by"],
        ),
    )


def _count_active(pg, group_id: str) -> int:
    return pg.execute(
        "SELECT count(*) FROM exam_final_paper_selections "
        "WHERE group_id = %s AND superseded_at IS NULL",
        (group_id,),
    ).fetchone()[0]


def test_one_active_selection_per_group_is_enforced(pg_session) -> None:
    row = _selectable(pg_session)
    _prepare(pg_session, row)
    _insert(pg_session, row, selection_id="probe-selection-a")
    assert _count_active(pg_session, row["group_id"]) == 1
    with pytest.raises(psycopg.errors.UniqueViolation):
        _insert(pg_session, row, selection_id="probe-selection-b")


def test_a_draft_version_cannot_be_selected(pg_session) -> None:
    row = _selectable(pg_session, require_draft=True)
    _prepare(pg_session, row)
    with pytest.raises(psycopg.errors.CheckViolation):
        _insert(
            pg_session,
            row,
            selection_id="probe-selection-draft",
            version_id=row["draft_version_id"],
        )


def test_the_selected_final_paper_cannot_be_archived(pg_session) -> None:
    row = _selectable(pg_session)
    _prepare(pg_session, row)
    _insert(pg_session, row, selection_id="probe-selection-c")
    with pytest.raises(psycopg.errors.CheckViolation):
        pg_session.execute(
            "UPDATE exam_papers SET status = 'archived' WHERE id = %s",
            (row["paper_id"],),
        )


def test_the_current_selection_index_is_partial(pg_session) -> None:
    row = pg_session.execute(
        "SELECT indexdef FROM pg_indexes "
        "WHERE tablename = 'exam_final_paper_selections' "
        "AND indexname = 'uq_exam_final_paper_selections_current'"
    ).fetchone()
    assert row is not None, "the current-selection unique index is missing"
    assert "superseded_at IS NULL" in row[0]


def test_selections_are_tenant_scoped(pg_session, runtime_role) -> None:
    """The selection table carries the same forced tenant policy as the rest."""

    row = _selectable(pg_session)
    _prepare(pg_session, row)
    _insert(pg_session, row, selection_id="probe-selection-scope")

    pg_session.execute(f"SET LOCAL ROLE {runtime_role}")
    pg_session.execute("SELECT set_config('app.current_platform', 'false', true)")

    pg_session.execute(
        "SELECT set_config('app.current_institution_id', %s, true)",
        (row["institution_id"],),
    )
    assert (
        pg_session.execute(
            "SELECT count(*) FROM exam_final_paper_selections"
        ).fetchone()[0]
        == 1
    )

    pg_session.execute(
        "SELECT set_config('app.current_institution_id', 'no-such-tenant', true)"
    )
    assert (
        pg_session.execute(
            "SELECT count(*) FROM exam_final_paper_selections"
        ).fetchone()[0]
        == 0
    )

    pg_session.execute("SELECT set_config('app.current_institution_id', '', true)")
    assert (
        pg_session.execute(
            "SELECT count(*) FROM exam_final_paper_selections"
        ).fetchone()[0]
        == 0
    )

    pg_session.execute("SELECT set_config('app.current_platform', 'true', true)")
    assert (
        pg_session.execute(
            "SELECT count(*) FROM exam_final_paper_selections"
        ).fetchone()[0]
        == 1
    )
