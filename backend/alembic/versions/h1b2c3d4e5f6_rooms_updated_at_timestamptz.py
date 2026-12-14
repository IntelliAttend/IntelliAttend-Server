"""rooms.updated_at -> timestamptz.

The ORM model declared a naive DateTime while services write aware UTC
datetimes; asyncpg rejects aware values bound to TIMESTAMP WITHOUT TIME
ZONE parameters, so room creation/update failed on PostgreSQL (sqlite
masked it). Existing naive values were written as UTC wall times, hence
the USING clause interprets them as UTC.

Revision ID: h1b2c3d4e5f6
Revises: g0a1b2c3d4e5
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "h1b2c3d4e5f6"
down_revision = "g0a1b2c3d4e5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE public.rooms "
        "ALTER COLUMN updated_at TYPE timestamp with time zone "
        "USING updated_at AT TIME ZONE 'UTC';"
    ))


def downgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE public.rooms "
        "ALTER COLUMN updated_at TYPE timestamp without time zone "
        "USING updated_at AT TIME ZONE 'UTC';"
    ))
