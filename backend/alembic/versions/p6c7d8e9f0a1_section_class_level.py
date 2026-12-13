"""Sections carry the institution's own class level, not an intake batch.

Revision ID: p6c7d8e9f0a1
Revises: n5b9c3d4e5f6
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "p6c7d8e9f0a1"
down_revision = "n5b9c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text(
        """
        ALTER TABLE public.sections
            ADD COLUMN IF NOT EXISTS class_level character varying(60)
        """
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_sections_institution_class_level "
        "ON public.sections (institution_id, class_level)"
    ))


def downgrade() -> None:
    op.execute(sa.text("DROP INDEX IF EXISTS public.ix_sections_institution_class_level"))
    op.execute(sa.text("ALTER TABLE public.sections DROP COLUMN IF EXISTS class_level"))
