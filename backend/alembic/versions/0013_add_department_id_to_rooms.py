"""Add department_id column to rooms table.

Revision ID: 0013
Revises: 0012
Create Date: 2026-06-29
"""
from alembic import op
import sqlalchemy as sa


revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("rooms", sa.Column("department_id", sa.String(20), sa.ForeignKey("departments.id", ondelete="SET NULL"), nullable=True))


def downgrade() -> None:
    op.drop_column("rooms", "department_id")
