"""add board_id to attendance_sessions for server-restart recovery

Revision ID: 0030_add_board_id_to_sessions
Revises: 0029_add_lab_group_id
Create Date: 2026-08-18
"""

import sqlalchemy as sa

from alembic import op

revision = "0030_add_board_id_to_sessions"
down_revision = "0029_add_lab_group_id"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "attendance_sessions",
        sa.Column("board_id", sa.String(128), nullable=True),
    )
    op.create_index(
        "ix_sessions_board_id",
        "attendance_sessions",
        ["board_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_sessions_board_id", table_name="attendance_sessions")
    op.drop_column("attendance_sessions", "board_id")
