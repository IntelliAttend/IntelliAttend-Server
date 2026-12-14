"""Create timetable_versions and link calendar_declarations to it.

The hardened snapshot shipped the timetable-version endpoints and the
``calendar_declarations.timetable_version_id`` column, but not the referenced
table, so those endpoints would fail on a clean database. This revision adds
the table with tenant isolation (FORCE RLS + policy + app-role grants), the
indexes declared on the model, and the missing FK with ON DELETE SET NULL.

All DDL is guarded so the revision is safe to re-run against a database where
part of the structure was already applied (for example staging's manual column).
"""

from typing import Sequence, Union

revision: str = "b7e3f1a94c20"
down_revision: str | Sequence[str] | None = "9d4e7a1c2b30"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_UP = """
CREATE TABLE IF NOT EXISTS public.timetable_versions (
    id character varying(64) NOT NULL,
    institution_id character varying(20) NOT NULL,
    section_id character varying(50) NOT NULL,
    term_id character varying(64),
    grid_id character varying(64),
    status character varying(20) DEFAULT 'draft'::character varying NOT NULL,
    version_no integer DEFAULT 1 NOT NULL,
    effective_from date,
    source_version_id character varying(64),
    created_by character varying(128),
    published_by character varying(128),
    published_at timestamp with time zone,
    notes text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT pk_timetable_versions PRIMARY KEY (id),
    CONSTRAINT uq_timetable_versions_section_term_version UNIQUE (section_id, term_id, version_no),
    CONSTRAINT ck_timetable_versions_status CHECK (status IN ('draft', 'published', 'retired')),
    CONSTRAINT fk_timetable_versions_institution FOREIGN KEY (institution_id)
        REFERENCES public.institutions (id) ON DELETE CASCADE,
    CONSTRAINT fk_timetable_versions_section FOREIGN KEY (section_id)
        REFERENCES public.sections (id) ON DELETE CASCADE,
    CONSTRAINT fk_timetable_versions_term FOREIGN KEY (term_id)
        REFERENCES public.academic_terms (id) ON DELETE SET NULL,
    CONSTRAINT fk_timetable_versions_grid FOREIGN KEY (grid_id)
        REFERENCES public.period_grids (id) ON DELETE SET NULL,
    CONSTRAINT fk_timetable_versions_source FOREIGN KEY (source_version_id)
        REFERENCES public.timetable_versions (id) ON DELETE SET NULL,
    CONSTRAINT fk_timetable_versions_created_by FOREIGN KEY (created_by)
        REFERENCES public.users (id) ON DELETE SET NULL,
    CONSTRAINT fk_timetable_versions_published_by FOREIGN KEY (published_by)
        REFERENCES public.users (id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS ix_timetable_versions_section
    ON public.timetable_versions (section_id, status);
CREATE INDEX IF NOT EXISTS ix_timetable_versions_institution
    ON public.timetable_versions (institution_id);

ALTER TABLE public.timetable_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.timetable_versions FORCE ROW LEVEL SECURITY;

DO $policy$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policy
        WHERE polrelid = 'public.timetable_versions'::regclass
          AND polname = 'tenant_isolation'
    ) THEN
        CREATE POLICY tenant_isolation ON public.timetable_versions
            USING (
                (current_setting('app.current_platform', true) = 'true')
                OR (institution_id::text = current_setting('app.current_institution_id', true))
            );
    END IF;
END
$policy$;

DO $grant$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'intelliattend_app') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.timetable_versions TO intelliattend_app;
    END IF;
END
$grant$;

ALTER TABLE public.calendar_declarations
    ADD COLUMN IF NOT EXISTS timetable_version_id character varying(64);
CREATE INDEX IF NOT EXISTS ix_calendar_declarations_timetable_version
    ON public.calendar_declarations (timetable_version_id);

DO $fk$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'fk_calendar_declarations_timetable_version'
    ) THEN
        ALTER TABLE public.calendar_declarations
            ADD CONSTRAINT fk_calendar_declarations_timetable_version
            FOREIGN KEY (timetable_version_id)
            REFERENCES public.timetable_versions (id) ON DELETE SET NULL;
    END IF;
END
$fk$;
"""


def upgrade() -> None:
    import sqlalchemy as sa

    from alembic import op

    op.execute(sa.text(_UP))


def downgrade() -> None:
    import sqlalchemy as sa

    from alembic import op

    op.execute(
        sa.text(
            "ALTER TABLE public.calendar_declarations "
            "DROP CONSTRAINT IF EXISTS fk_calendar_declarations_timetable_version"
        )
    )
    op.execute(sa.text("DROP TABLE IF EXISTS public.timetable_versions"))
