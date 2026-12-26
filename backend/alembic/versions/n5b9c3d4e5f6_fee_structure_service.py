"""Fee structures may be scoped to an admission service.

A school can run one structure for DayScholar and another for Residential,
each with its own discount lines. ``service`` is null for institution-wide
structures, which still apply to every service.

Revision ID: n5b9c3d4e5f6
Revises: m4a9b2c3d4e5
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "n5b9c3d4e5f6"
down_revision = "m4a9b2c3d4e5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text(
        """
        ALTER TABLE public.fee_structures
            ADD COLUMN IF NOT EXISTS service character varying(20)
        """
    ))
    op.execute(sa.text(
        "CREATE INDEX IF NOT EXISTS ix_fee_structures_service "
        "ON public.fee_structures (institution_id, service)"
    ))


def downgrade() -> None:
    op.execute(sa.text("DROP INDEX IF EXISTS public.ix_fee_structures_service"))
    op.execute(sa.text(
        "ALTER TABLE public.fee_structures DROP COLUMN IF EXISTS service"
    ))
