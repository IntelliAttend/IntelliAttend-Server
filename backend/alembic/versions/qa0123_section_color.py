"""Add per-section accent colour used by the section allotment board."""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "qa0123_section_color"
down_revision = "qa0122_admission_filter_indexes"
branch_labels = None
depends_on = None

_UP = """
ALTER TABLE public.sections
    ADD COLUMN IF NOT EXISTS color character varying(20);
"""

_DOWN = """
ALTER TABLE public.sections DROP COLUMN IF EXISTS color;
"""


def upgrade() -> None:
    op.execute(sa.text(_UP))


def downgrade() -> None:
    op.execute(sa.text(_DOWN))
