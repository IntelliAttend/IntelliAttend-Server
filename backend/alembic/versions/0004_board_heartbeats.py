"""Add board_heartbeats table for persistent heartbeat history.

Revision ID: 0004
Revises: 0003
Create Date: 2026-06-19
"""

import sqlalchemy as sa

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "board_heartbeats",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("board_id", sa.String(128), nullable=False, index=True),
        sa.Column("screen_state", sa.String(30), nullable=True),
        sa.Column("uptime_seconds", sa.Integer(), nullable=True),
        sa.Column("app_version", sa.String(20), nullable=True),
        sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"), index=True),
        sa.ForeignKeyConstraint(["board_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_board_heartbeats_board_recorded", "board_heartbeats", ["board_id", "last_heartbeat_at"])


def downgrade() -> None:
    op.drop_index("ix_board_heartbeats_board_recorded", table_name="board_heartbeats")
    op.drop_table("board_heartbeats")
