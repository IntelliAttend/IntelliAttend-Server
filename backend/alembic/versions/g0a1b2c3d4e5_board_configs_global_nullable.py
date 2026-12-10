"""Allow global (institution-less) board_config rows again.

Migration 0110 blanket-set ``institution_id NOT NULL`` on every tenant
table including ``board_configs`` — but the global firmware manifest row
legitimately has ``institution_id IS NULL`` (and ``board_id IS NULL``).
Every global manifest write since then failed on PostgreSQL with a
not-null violation; boards were unknowingly served by the latest.json
filesystem fallback. The ORM model already declares the column nullable;
this restores the database to match.

Revision ID: g0a1b2c3d4e5
Revises: f9c0d1e2f3a4
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "g0a1b2c3d4e5"
down_revision = "f9c0d1e2f3a4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE public.board_configs ALTER COLUMN institution_id DROP NOT NULL;"
    ))


def downgrade() -> None:
    # Re-imposing NOT NULL would fail while global rows exist; delete them
    # is destructive, so downgrade intentionally refuses to guess.
    raise RuntimeError(
        "Downgrading board_configs.institution_id to NOT NULL would fail "
        "while global manifest rows exist; restore from backup instead."
    )
