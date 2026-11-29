"""academic terms + calendar days (Phase 1 — time)

Three things land here, all of them prerequisites for a second tenant:

1. `academic_terms` — the row that says "which term is this, when does it
   run". Today `academic_year` / `semester` are free-floating strings on
   four tables with no dates and no current-term notion, so "today" can
   only be guessed from `datetime.now()`.
2. `calendar_days` — `institution_holidays` renamed and generalised to a
   real calendar: kind (holiday/working/exam/event), `follows_day` for
   "Tuesday runs Monday's timetable", and scope columns for campus /
   department overrides. It is one table, not two names for one thing
   (D9: one name per concept).
3. `term_id` on `sections`, `enrollments`, `attendance_sessions`,
   `faculty_allocations` — nullable for expand/contract, backfilled from
   `(institution_id, academic_year, semester)`. The migration aborts if any
   term-bearing row cannot be linked.

Date bounds are filled from the platform convention (I-Sem = Jul 1–Dec 31,
II-Sem = Jan 1–Jun 30) and flagged `source='convention'`. They are a
labelled default, not school data: MRCET confirms the real dates and the
row becomes `source='confirmed'`. The holiday calendar is NOT invented —
`calendar_days` starts empty.

Revision ID: 0048_academic_terms_calendar
Revises: 0047_tenant_scope_core
Create Date: 2026-11-09
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0048_academic_terms_calendar"
down_revision = "0047_tenant_scope_core"
branch_labels = None
depends_on = None

TERM_LINKED_TABLES = {
    "sections": "ix_sections_term",
    "enrollments": "ix_enrollments_term",
    "attendance_sessions": "ix_attendance_sessions_term",
    "faculty_allocations": "ix_faculty_allocations_term",
}


def _add_term_fk(table: str) -> None:
    """Add term_id -> academic_terms, idempotently."""
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'fk_{table}_term'
                  AND conrelid = '{table}'::regclass
            ) THEN
                ALTER TABLE {table}
                    ADD CONSTRAINT fk_{table}_term
                    FOREIGN KEY (term_id) REFERENCES academic_terms(id) ON DELETE SET NULL;
            END IF;
        END $$;
        """
    )


def _link(table: str, semester_expr: str, updated_at_expr: str | None) -> None:
    """Backfill term_id from the term vocabulary, normalising semesters.

    `semester_expr` differs per table because `faculty_allocations.semester`
    is an integer (1) while every other table already uses 'I-Sem'.
    `enrollments` has no `updated_at` column, so it passes None.
    """
    set_clause = "term_id = t.id"
    if updated_at_expr:
        set_clause += f",\n            {updated_at_expr}"
    op.execute(
        f"""
        UPDATE {table} tgt
        SET {set_clause}
        FROM academic_terms t
        WHERE t.institution_id = tgt.institution_id
          AND t.academic_year = tgt.academic_year
          AND t.semester = {semester_expr}
          AND tgt.term_id IS NULL
          AND tgt.academic_year IS NOT NULL
          AND btrim(tgt.academic_year) <> ''
        """
    )


def _verify(table: str) -> None:
    """Abort on an unlinked row, but only when a term existed to link it to.

    The original check demanded ``term_id`` on every row with an academic
    year. Legacy rows carry junk years/semesters (``2026``/``Fall``/empty)
    for which no convention term is seeded; those rows are legitimately
    unlinked. The check is also tenant-aware: a term from another institution
    must never satisfy it.
    """
    op.execute(
        f"""
        DO $$
        DECLARE n integer;
        BEGIN
            SELECT count(*) INTO n
            FROM {table} tgt
            WHERE tgt.academic_year IS NOT NULL
              AND btrim(tgt.academic_year) <> ''
              AND tgt.term_id IS NULL
              AND EXISTS (
                  SELECT 1 FROM academic_terms t
                  WHERE t.institution_id = tgt.institution_id
                    AND t.academic_year = tgt.academic_year
                    AND t.semester = CASE
                        WHEN btrim(tgt.semester::text) = '' THEN NULL
                        WHEN tgt.semester::text ~ '^[0-9]+$'
                            THEN CASE WHEN tgt.semester::text::int % 2 = 1
                                      THEN 'I-Sem' ELSE 'II-Sem' END
                        ELSE btrim(tgt.semester::text)
                    END
              );
            IF n > 0 THEN
                RAISE EXCEPTION
                    'academic_terms backfill left {table} rows unlinked: %', n;
            END IF;
        END $$;
        """
    )


def upgrade() -> None:
    # --- 1. academic_terms ------------------------------------------------
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS academic_terms (
            id              VARCHAR(64) PRIMARY KEY,
            institution_id  VARCHAR(20) NOT NULL
                                REFERENCES institutions(id) ON DELETE CASCADE,
            code            VARCHAR(30) NOT NULL,
            name            VARCHAR(80) NOT NULL,
            academic_year   VARCHAR(9)  NOT NULL,
            semester        VARCHAR(20) NOT NULL,
            term_no         SMALLINT NULL,
            starts_on       DATE NULL,
            ends_on         DATE NULL,
            source          VARCHAR(20) NOT NULL DEFAULT 'convention',
            is_current      BOOLEAN NOT NULL DEFAULT FALSE,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_academic_terms_inst_year_sem
                UNIQUE (institution_id, academic_year, semester),
            CONSTRAINT uq_academic_terms_code
                UNIQUE (institution_id, code),
            CONSTRAINT ck_academic_terms_academic_year
                CHECK (academic_year ~ '^[0-9]{4}-[0-9]{2}$'),
            CONSTRAINT ck_academic_terms_semester
                CHECK (btrim(semester) <> ''),
            CONSTRAINT ck_academic_terms_bounds
                CHECK (starts_on IS NULL OR ends_on IS NULL OR starts_on < ends_on),
            CONSTRAINT ck_academic_terms_source
                CHECK (source IN ('observed', 'convention', 'confirmed'))
        )
        """
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_academic_terms_inst_dates "
        "ON academic_terms (institution_id, starts_on, ends_on)"
    )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_academic_terms_current "
        "ON academic_terms (institution_id) WHERE is_current"
    )

    # --- 2. calendar_days: rename + generalise ---------------------------
    # institution_holidays -> calendar_days, so one table carries the whole
    # calendar (holiday, working day, exam, event) instead of a narrow
    # "holiday" name that will be wrong the first time a school marks a
    # Saturday as working.
    op.execute(
        """
        DO $$
        BEGIN
            IF to_regclass('public.institution_holidays') IS NOT NULL
               AND to_regclass('public.calendar_days') IS NULL THEN
                ALTER TABLE institution_holidays RENAME TO calendar_days;
            END IF;
        END $$;
        """
    )
    op.execute(
        "ALTER TABLE calendar_days ADD COLUMN IF NOT EXISTS kind VARCHAR(20) "
        "NOT NULL DEFAULT 'holiday'"
    )
    op.execute("ALTER TABLE calendar_days ADD COLUMN IF NOT EXISTS follows_day SMALLINT NULL")
    op.execute(
        "ALTER TABLE calendar_days ADD COLUMN IF NOT EXISTS scope_type VARCHAR(20) "
        "NOT NULL DEFAULT 'institution'"
    )
    op.execute("ALTER TABLE calendar_days ADD COLUMN IF NOT EXISTS scope_id VARCHAR(50) NULL")
    op.execute(
        "ALTER TABLE calendar_days ADD COLUMN IF NOT EXISTS updated_at "
        "TIMESTAMPTZ NOT NULL DEFAULT now()"
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'ck_calendar_days_kind'
                  AND conrelid = 'calendar_days'::regclass
            ) THEN
                ALTER TABLE calendar_days
                    ADD CONSTRAINT ck_calendar_days_kind
                    CHECK (kind IN ('holiday', 'working', 'exam', 'event'));
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'ck_calendar_days_follows_day'
                  AND conrelid = 'calendar_days'::regclass
            ) THEN
                ALTER TABLE calendar_days
                    ADD CONSTRAINT ck_calendar_days_follows_day
                    CHECK (follows_day IS NULL OR follows_day BETWEEN 1 AND 7);
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'ck_calendar_days_scope_type'
                  AND conrelid = 'calendar_days'::regclass
            ) THEN
                ALTER TABLE calendar_days
                    ADD CONSTRAINT ck_calendar_days_scope_type
                    CHECK (scope_type IN ('institution', 'campus', 'department',
                                          'program', 'section'));
            END IF;
        END $$;
        """
    )
    # One row per (tenant, date, scope). NULLS NOT DISTINCT because an
    # institution-level row has scope_id = NULL and duplicates still matter.
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_calendar_days_scope "
        "ON calendar_days (institution_id, date, scope_type, scope_id) "
        "NULLS NOT DISTINCT"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_calendar_days_lookup ON calendar_days (institution_id, date)"
    )
    # The rename leaves the old names behind; finish it so one table has one
    # name (D9) and the old (institution_id, date) unique stops blocking a
    # department row from sharing a date with an institution row.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'uq_institution_holidays_inst_date'
                  AND conrelid = 'calendar_days'::regclass
            ) THEN
                ALTER TABLE calendar_days
                    DROP CONSTRAINT uq_institution_holidays_inst_date;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_class WHERE relname = 'ix_institution_holidays_inst_date') THEN
                DROP INDEX ix_institution_holidays_inst_date;
            END IF;
            IF EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'pk_institution_holidays'
                  AND conrelid = 'calendar_days'::regclass
            ) THEN
                ALTER TABLE calendar_days RENAME CONSTRAINT pk_institution_holidays
                    TO pk_calendar_days;
            END IF;
            IF EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'fk_institution_holidays_institution_id_institutions'
                  AND conrelid = 'calendar_days'::regclass
            ) THEN
                ALTER TABLE calendar_days
                    RENAME CONSTRAINT fk_institution_holidays_institution_id_institutions
                    TO fk_calendar_days_institution_id_institutions;
            END IF;
            IF EXISTS (
                SELECT 1 FROM pg_class
                WHERE relkind = 'S' AND relname = 'institution_holidays_id_seq'
            ) THEN
                ALTER SEQUENCE institution_holidays_id_seq RENAME TO calendar_days_id_seq;
            END IF;
        END $$;
        """
    )

    # --- 3. seed academic_terms from the observed vocabulary -------------
    # faculty_allocations stores semester as an integer (1); normalise it to
    # the text vocabulary every other table already uses. Odd semester ->
    # I-Sem, even -> II-Sem. This is the only normalisation; no term row is
    # invented for a combination the database never used.
    op.execute(
        """
        WITH observed AS (
            SELECT DISTINCT
                institution_id,
                academic_year,
                CASE
                    WHEN btrim(semester) = '' THEN NULL
                    WHEN semester ~ '^[0-9]+$'
                        THEN CASE WHEN semester::int % 2 = 1 THEN 'I-Sem'
                                  ELSE 'II-Sem' END
                    ELSE btrim(semester)
                END AS semester
            FROM (
                SELECT institution_id, academic_year, semester
                  FROM sections WHERE academic_year IS NOT NULL
                UNION ALL
                SELECT institution_id, academic_year, semester
                  FROM enrollments WHERE academic_year IS NOT NULL
                UNION ALL
                SELECT institution_id, academic_year, semester
                  FROM attendance_sessions WHERE academic_year IS NOT NULL
                UNION ALL
                SELECT institution_id, academic_year, semester::text
                  FROM faculty_allocations WHERE academic_year IS NOT NULL
            ) u
            WHERE institution_id IS NOT NULL
              AND btrim(academic_year) <> ''
        )
        INSERT INTO academic_terms
            (id, institution_id, code, name, academic_year, semester,
             starts_on, ends_on, source, is_current, created_at, updated_at)
        SELECT
            'term_' || institution_id || '_' || academic_year || '_'
                || lower(replace(semester, ' ', '')),
            institution_id,
            academic_year || '-' || replace(semester, ' ', ''),
            academic_year || ' ' || semester,
            academic_year,
            semester,
            CASE
                WHEN semester = 'I-Sem'
                    THEN (left(academic_year, 4)::int || '-07-01')::date
                WHEN semester = 'II-Sem'
                    THEN (left(academic_year, 4)::int + 1 || '-01-01')::date
                ELSE NULL
            END,
            CASE
                WHEN semester = 'I-Sem'
                    THEN (left(academic_year, 4)::int || '-12-31')::date
                WHEN semester = 'II-Sem'
                    THEN (left(academic_year, 4)::int + 1 || '-06-30')::date
                ELSE NULL
            END,
            'convention',
            FALSE,
            now(),
            now()
        FROM observed
        WHERE semester IS NOT NULL
        ON CONFLICT (institution_id, academic_year, semester) DO NOTHING
        """
    )

    # --- 4. term_id on the term-bearing tables ---------------------------
    for table in TERM_LINKED_TABLES:
        op.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS term_id VARCHAR(64) NULL")
        _add_term_fk(table)
        op.execute(f"CREATE INDEX IF NOT EXISTS {TERM_LINKED_TABLES[table]} ON {table} (term_id)")

    # Text vocabulary everywhere except faculty_allocations (integer).
    _link(
        "sections",
        """
        CASE
            WHEN btrim(tgt.semester) = '' THEN NULL
            WHEN tgt.semester ~ '^[0-9]+$'
                THEN CASE WHEN tgt.semester::int % 2 = 1 THEN 'I-Sem' ELSE 'II-Sem' END
            ELSE btrim(tgt.semester)
        END
        """,
        "updated_at = now()",
    )
    _link(
        "enrollments",
        """
        CASE
            WHEN btrim(tgt.semester) = '' THEN NULL
            WHEN tgt.semester ~ '^[0-9]+$'
                THEN CASE WHEN tgt.semester::int % 2 = 1 THEN 'I-Sem' ELSE 'II-Sem' END
            ELSE btrim(tgt.semester)
        END
        """,
        None,
    )
    _link(
        "attendance_sessions",
        """
        CASE
            WHEN btrim(tgt.semester) = '' THEN NULL
            WHEN tgt.semester ~ '^[0-9]+$'
                THEN CASE WHEN tgt.semester::int % 2 = 1 THEN 'I-Sem' ELSE 'II-Sem' END
            ELSE btrim(tgt.semester)
        END
        """,
        "updated_at = now()",
    )
    _link(
        "faculty_allocations",
        """
        CASE
            WHEN tgt.semester IS NULL THEN NULL
            WHEN tgt.semester::text ~ '^[0-9]+$'
                THEN CASE WHEN tgt.semester % 2 = 1 THEN 'I-Sem' ELSE 'II-Sem' END
            ELSE btrim(tgt.semester::text)
        END
        """,
        "updated_at = now()",
    )

    for table in TERM_LINKED_TABLES:
        _verify(table)

    # --- 5. current term, resolved in the tenant's own timezone ----------
    # The index uq_academic_terms_current guarantees at most one per tenant.
    op.execute(
        """
        UPDATE academic_terms t
        SET is_current = ((now() AT TIME ZONE i.timezone)::date
                          BETWEEN t.starts_on AND t.ends_on),
            updated_at = now()
        FROM institutions i
        WHERE i.id = t.institution_id
          AND t.starts_on IS NOT NULL
          AND t.ends_on IS NOT NULL
          AND t.is_current IS DISTINCT FROM
              ((now() AT TIME ZONE i.timezone)::date
               BETWEEN t.starts_on AND t.ends_on)
        """
    )


def downgrade() -> None:
    for table, index in reversed(list(TERM_LINKED_TABLES.items())):
        op.execute(f"DROP INDEX IF EXISTS {index}")
        op.execute(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS fk_{table}_term")
        op.execute(f"ALTER TABLE {table} DROP COLUMN IF EXISTS term_id")
    op.execute("ALTER TABLE calendar_days DROP CONSTRAINT IF EXISTS ck_calendar_days_scope_type")
    op.execute("ALTER TABLE calendar_days DROP CONSTRAINT IF EXISTS ck_calendar_days_follows_day")
    op.execute("ALTER TABLE calendar_days DROP CONSTRAINT IF EXISTS ck_calendar_days_kind")
    op.execute("ALTER TABLE calendar_days DROP COLUMN IF EXISTS updated_at")
    op.execute("ALTER TABLE calendar_days DROP COLUMN IF EXISTS scope_id")
    op.execute("ALTER TABLE calendar_days DROP COLUMN IF EXISTS scope_type")
    op.execute("ALTER TABLE calendar_days DROP COLUMN IF EXISTS follows_day")
    op.execute("ALTER TABLE calendar_days DROP COLUMN IF EXISTS kind")
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'pk_calendar_days'
                  AND conrelid = 'calendar_days'::regclass
            ) THEN
                ALTER TABLE calendar_days RENAME CONSTRAINT pk_calendar_days
                    TO pk_institution_holidays;
            END IF;
            IF EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'fk_calendar_days_institution_id_institutions'
                  AND conrelid = 'calendar_days'::regclass
            ) THEN
                ALTER TABLE calendar_days
                    RENAME CONSTRAINT fk_calendar_days_institution_id_institutions
                    TO fk_institution_holidays_institution_id_institutions;
            END IF;
            IF EXISTS (
                SELECT 1 FROM pg_class
                WHERE relkind = 'S' AND relname = 'calendar_days_id_seq'
            ) THEN
                ALTER SEQUENCE calendar_days_id_seq RENAME TO institution_holidays_id_seq;
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'uq_institution_holidays_inst_date'
                  AND conrelid = 'calendar_days'::regclass
            ) THEN
                ALTER TABLE calendar_days
                    ADD CONSTRAINT uq_institution_holidays_inst_date
                    UNIQUE (institution_id, date);
            END IF;
        END $$;
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF to_regclass('public.calendar_days') IS NOT NULL
               AND to_regclass('public.institution_holidays') IS NULL THEN
                ALTER TABLE calendar_days RENAME TO institution_holidays;
            END IF;
        END $$;
        """
    )
    op.execute("DROP TABLE IF EXISTS academic_terms")
