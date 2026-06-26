"""Add board_drift_logs table for persistent clock drift monitoring.

Revision ID: 0003
Revises: 0002
Create Date: 2026-06-19
"""

import sqlalchemy as sa

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "board_drift_logs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("board_id", sa.String(128), nullable=False, index=True),
        sa.Column("room_id", sa.String(50), nullable=True, index=True),
        sa.Column("server_received_at_ms", sa.BigInteger(), nullable=False),
        sa.Column("board_timestamp_ms", sa.BigInteger(), nullable=False),
        sa.Column("drift_ms", sa.Integer(), nullable=False, index=True),
        sa.Column("uptime_seconds", sa.Integer(), nullable=True),
        sa.Column("app_version", sa.String(20), nullable=True),
        sa.Column("screen_state", sa.String(30), nullable=True),
        sa.Column("drift_detected", sa.Boolean(), nullable=False, server_default=sa.text("false"), index=True),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"), index=True),
        sa.ForeignKeyConstraint(["board_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_board_drift_logs_board_recorded", "board_drift_logs", ["board_id", "recorded_at"])
    op.create_index("ix_board_drift_logs_drift_detected_recorded", "board_drift_logs", ["drift_detected", "recorded_at"])


def downgrade() -> None:
    op.drop_index("ix_board_drift_logs_drift_detected_recorded", table_name="board_drift_logs")
    op.drop_index("ix_board_drift_logs_board_recorded", table_name="board_drift_logs")
    op.drop_table("board_drift_logs")
