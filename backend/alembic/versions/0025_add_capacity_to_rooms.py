"""Add capacity column to rooms table.

Stores the maximum student capacity for each room. Defaults to 60
(the previous hardcoded value on the SmartBoard client).

Revision ID: 0025
Revises: 0024
Create Date: 2026-08-03
"""

from alembic import op
import sqlalchemy as sa

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "rooms",
        sa.Column("capacity", sa.Integer(), nullable=False, server_default="60"),
    )


def downgrade() -> None:
    op.drop_column("rooms", "capacity")
