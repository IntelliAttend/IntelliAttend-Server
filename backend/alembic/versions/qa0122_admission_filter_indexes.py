"""Indexes for server-side admissions filters and latest-first paging."""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "qa0122_admission_filter_indexes"
down_revision = "qa0121_board_security_event_location"
branch_labels = None
depends_on = None

_UP = """
CREATE INDEX IF NOT EXISTS ix_admissions_inst_admission_type
    ON public.admissions USING btree (institution_id, admission_type);
CREATE INDEX IF NOT EXISTS ix_admissions_inst_gender
    ON public.admissions USING btree (institution_id, gender);
CREATE INDEX IF NOT EXISTS ix_admissions_inst_state
    ON public.admissions USING btree (institution_id, state);
CREATE INDEX IF NOT EXISTS ix_admissions_inst_academic_year
    ON public.admissions USING btree (institution_id, academic_year);
CREATE INDEX IF NOT EXISTS ix_admissions_inst_deleted_created
    ON public.admissions USING btree (institution_id, deleted_at, created_at DESC);
"""

_DOWN = """
DROP INDEX IF EXISTS ix_admissions_inst_admission_type;
DROP INDEX IF EXISTS ix_admissions_inst_gender;
DROP INDEX IF EXISTS ix_admissions_inst_state;
DROP INDEX IF EXISTS ix_admissions_inst_academic_year;
DROP INDEX IF EXISTS ix_admissions_inst_deleted_created;
"""


def upgrade() -> None:
    # Index DDL requires table ownership. Non-owner migrations (e.g. staging
    # runtime role) skip these performance indexes rather than aborting deploy;
    # an owner migration will create them idempotently.
    from sqlalchemy.exc import ProgrammingError

    bind = op.get_bind()
    try:
        with bind.begin_nested():
            bind.execute(sa.text(_UP))
    except ProgrammingError as exc:
        if "must be owner" not in str(exc).lower():
            raise


def downgrade() -> None:
    op.execute(sa.text(_DOWN))
