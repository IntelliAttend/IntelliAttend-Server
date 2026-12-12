"""Admissions and students carry the institution-defined class level.

Revision ID: q7e8f9a0b1c2
Revises: p6c7d8e9f0a1
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "q7e8f9a0b1c2"
down_revision = "p6c7d8e9f0a1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("admissions", "student_profiles"):
        op.execute(sa.text(
            f"ALTER TABLE public.{table} "
            "ADD COLUMN IF NOT EXISTS class_level character varying(60)"
        ))
        op.execute(sa.text(
            f"CREATE INDEX IF NOT EXISTS ix_{table}_institution_class_level "
            f"ON public.{table} (institution_id, class_level)"
        ))


def downgrade() -> None:
    for table in ("admissions", "student_profiles"):
        op.execute(sa.text(
            f"DROP INDEX IF EXISTS public.ix_{table}_institution_class_level"
        ))
        op.execute(sa.text(f"ALTER TABLE public.{table} DROP COLUMN IF EXISTS class_level"))
