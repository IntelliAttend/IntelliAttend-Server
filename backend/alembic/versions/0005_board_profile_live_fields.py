"""Add live status columns to board_profiles: last_heartbeat_at, last_telemetry_at, app_version, screen_state.

Revision ID: 0005
Revises: 0004
Create Date: 2026-06-19
"""

from alembic import op
import sqlalchemy as sa


revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("board_profiles", sa.Column("last_heartbeat_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("board_profiles", sa.Column("last_telemetry_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("board_profiles", sa.Column("app_version", sa.String(20), nullable=True))
    op.add_column("board_profiles", sa.Column("screen_state", sa.String(30), nullable=True))


def downgrade() -> None:
    op.drop_column("board_profiles", "screen_state")
    op.drop_column("board_profiles", "app_version")
    op.drop_column("board_profiles", "last_telemetry_at")
    op.drop_column("board_profiles", "last_heartbeat_at")
