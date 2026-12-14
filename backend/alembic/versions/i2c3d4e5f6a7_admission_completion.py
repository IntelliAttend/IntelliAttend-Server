"""Admissions completion: section capacity + document verification.

- ``sections.capacity`` — sanctioned strength per section (NULL = unlimited).
  Enrolment enforces it; the seat matrix reports against it.
- ``student_documents.verified_at/by`` — document-verification checklist
  stamps. Approval requires the mandatory documents present *and* verified.

Revision ID: i2c3d4e5f6a7
Revises: h1b2c3d4e5f6
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "i2c3d4e5f6a7"
down_revision = "h1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE public.sections ADD COLUMN IF NOT EXISTS capacity integer;"
    ))
    op.execute(sa.text(
        "ALTER TABLE public.student_documents "
        "ADD COLUMN IF NOT EXISTS verified_at timestamp with time zone, "
        "ADD COLUMN IF NOT EXISTS verified_by character varying(128);"
    ))


def downgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE public.student_documents "
        "DROP COLUMN IF EXISTS verified_by, DROP COLUMN IF EXISTS verified_at;"
    ))
    op.execute(sa.text(
        "ALTER TABLE public.sections DROP COLUMN IF EXISTS capacity;"
    ))
