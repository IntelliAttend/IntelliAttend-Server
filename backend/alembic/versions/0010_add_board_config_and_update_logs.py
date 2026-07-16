"""Add board_configs and board_update_logs tables.

Revision ID: 0010
Revises: edace3c6f24d
Create Date: 2026-06-28
"""
from alembic import op
import sqlalchemy as sa


revision = "0010"
down_revision = "edace3c6f24d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ── board_configs (feature flags, UI overrides, force_update) ──────
    op.create_table(
        "board_configs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("board_id", sa.String(128), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True),
        sa.Column("config_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("flags", sa.JSON(), nullable=True),
        sa.Column("ui_overrides", sa.JSON(), nullable=True),
        sa.Column("force_update", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    # ── board_update_logs (version tracking per board) ─────────────────
    op.create_table(
        "board_update_logs",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("board_id", sa.String(128), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("current_version", sa.String(20), nullable=False),
        sa.Column("previous_version", sa.String(20), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'completed'")),
        sa.Column("stable_startups", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("rollback_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("board_update_logs")
    op.drop_table("board_configs")
