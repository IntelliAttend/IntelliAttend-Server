"""Reset registration flag for board IASB-4208.

Revision ID: 0011
Revises: 0010
Create Date: 2026-06-28
"""
from alembic import op


revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE board_profiles SET status = 'reset' WHERE user_id = 'IASB-4208' AND status = 'active'"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE board_profiles SET status = 'active' WHERE user_id = 'IASB-4208' AND status = 'reset'"
    )
