"""Add version column to attendance_sessions.

Revision ID: 0007
Revises: 0788e73a2cb7
Create Date: 2026-06-23
"""
from alembic import op
import sqlalchemy as sa


revision = "0007"
down_revision = "0788e73a2cb7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "attendance_sessions",
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )


def downgrade() -> None:
    op.drop_column("attendance_sessions", "version")
