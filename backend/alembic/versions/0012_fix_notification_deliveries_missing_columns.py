"""Fix notification_deliveries — add missing columns.

Migration 0008 was applied from an older revision that did not include
the channels, acknowledged, read, dismissed, and related columns.

Revision ID: 0012
Revises: 0011
Create Date: 2026-06-28
"""
from alembic import op
import sqlalchemy as sa


revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("notification_deliveries", sa.Column("channels", sa.JSON(), nullable=True))
    op.add_column("notification_deliveries", sa.Column("acknowledged", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("notification_deliveries", sa.Column("acknowledged_at", sa.DateTime(), nullable=True))
    op.add_column("notification_deliveries", sa.Column("read", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("notification_deliveries", sa.Column("read_at", sa.DateTime(), nullable=True))
    op.add_column("notification_deliveries", sa.Column("dismissed", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("notification_deliveries", sa.Column("dismissed_at", sa.DateTime(), nullable=True))
    op.add_column("notification_deliveries", sa.Column("first_delivered_at", sa.DateTime(), nullable=True))
    op.add_column("notification_deliveries", sa.Column("error", sa.Text(), nullable=True))

    op.create_check_constraint(
        "ck_deliveries_ws_status",
        "notification_deliveries",
        "ws_status IN ('pending','delivered','failed')",
    )
    op.create_check_constraint(
        "ck_deliveries_fcm_status",
        "notification_deliveries",
        "fcm_status IN ('pending','delivered','failed')",
    )
    op.create_check_constraint(
        "ck_deliveries_board_status",
        "notification_deliveries",
        "board_status IN ('pending','delivered','failed')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_deliveries_board_status", "notification_deliveries")
    op.drop_constraint("ck_deliveries_fcm_status", "notification_deliveries")
    op.drop_constraint("ck_deliveries_ws_status", "notification_deliveries")
    op.drop_column("notification_deliveries", "error")
    op.drop_column("notification_deliveries", "first_delivered_at")
    op.drop_column("notification_deliveries", "dismissed_at")
    op.drop_column("notification_deliveries", "dismissed")
    op.drop_column("notification_deliveries", "read_at")
    op.drop_column("notification_deliveries", "read")
    op.drop_column("notification_deliveries", "acknowledged_at")
    op.drop_column("notification_deliveries", "acknowledged")
    op.drop_column("notification_deliveries", "channels")
