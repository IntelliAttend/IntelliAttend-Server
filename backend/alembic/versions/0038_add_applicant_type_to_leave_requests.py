"""Add applicant_type to leave_requests

Revision ID: 0038
Revises: 0037
Create Date: 2026-08-29
"""

import sqlalchemy as sa

from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "leave_requests",
        sa.Column("applicant_type", sa.String(10), nullable=False, server_default="faculty"),
    )


def downgrade() -> None:
    op.drop_column("leave_requests", "applicant_type")
