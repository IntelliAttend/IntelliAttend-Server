"""Admission quota + academic term placement.

- ``admissions.quota`` — institution-configured reservation/category basis,
  a separate dimension from admission type and service.
- ``admissions.term_id`` — the actual academic term (year/semester) the
  application belongs to, resolved from the institution's configured terms.

Revision ID: m4a9b2c3d4e5
Revises: l3f7a9c2e8b4
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "m4a9b2c3d4e5"
down_revision = "l3f7a9c2e8b4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text(
        """
        ALTER TABLE public.admissions
            ADD COLUMN IF NOT EXISTS quota character varying(30),
            ADD COLUMN IF NOT EXISTS term_id character varying(40)
        """
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_admissions_quota "
        "ON public.admissions (institution_id, quota)"
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_admissions_term "
        "ON public.admissions (institution_id, term_id)"
    ))


def downgrade() -> None:
    op.execute(sa.text("DROP INDEX IF EXISTS public.ix_admissions_term"))
    op.execute(sa.text("DROP INDEX IF EXISTS public.ix_admissions_quota"))
    op.execute(sa.text(
        """
        ALTER TABLE public.admissions
            DROP COLUMN IF EXISTS term_id,
            DROP COLUMN IF EXISTS quota
        """
    ))
