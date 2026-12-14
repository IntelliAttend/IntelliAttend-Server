"""Artifacts timestamps to TIMESTAMPTZ.

``0092_artifacts`` declared ``artifacts.created_at``/``expires_at`` as naive
``timestamp`` while the service writes timezone-aware values, which asyncpg
rejects. This forward revision converts both columns to ``timestamp with time
zone`` without editing the historical migration.

``artifact_usage`` has no timestamp columns (institution_id, user_id, kind,
bytes, count), so nothing there needs converting; the guard below keeps the
revision correct if such a column is ever added.

Revision ID: d5e1f2a3b4c6
Revises: c4d8e9f1a2b3
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "d5e1f2a3b4c6"
down_revision = "c4d8e9f1a2b3"
branch_labels = None
depends_on = None

_UP = """
DO $tz$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'artifacts'
          AND column_name = 'created_at' AND data_type = 'timestamp without time zone'
    ) THEN
        ALTER TABLE public.artifacts
            ALTER COLUMN created_at TYPE timestamp with time zone
            USING created_at AT TIME ZONE 'UTC';
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'artifacts'
          AND column_name = 'expires_at' AND data_type = 'timestamp without time zone'
    ) THEN
        ALTER TABLE public.artifacts
            ALTER COLUMN expires_at TYPE timestamp with time zone
            USING expires_at AT TIME ZONE 'UTC';
    END IF;
END
$tz$;
"""

_DOWN = """
DO $tz$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'artifacts'
          AND column_name = 'created_at' AND data_type = 'timestamp with time zone'
    ) THEN
        ALTER TABLE public.artifacts
            ALTER COLUMN created_at TYPE timestamp without time zone
            USING created_at AT TIME ZONE 'UTC';
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = 'artifacts'
          AND column_name = 'expires_at' AND data_type = 'timestamp with time zone'
    ) THEN
        ALTER TABLE public.artifacts
            ALTER COLUMN expires_at TYPE timestamp without time zone
            USING expires_at AT TIME ZONE 'UTC';
    END IF;
END
$tz$;
"""


def upgrade() -> None:
    op.execute(sa.text(_UP))


def downgrade() -> None:
    op.execute(sa.text(_DOWN))
