"""create leave_requests table

Revision ID: 0034_create_leave_requests
Revises: 0033_add_whatsapp_group_mappings
Create Date: 2026-08-26

"""

import sqlalchemy as sa

from alembic import op

revision = "0034_create_leave_requests"
down_revision = "0033_add_whatsapp_group_mappings"
branch_labels = None
depends_on = None

TABLE_NAME = "leave_requests"


def upgrade() -> None:
    op.create_table(
        TABLE_NAME,
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column(
            "faculty_id",
            sa.String(128),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("leave_type", sa.String(10), nullable=False),
        sa.Column("from_date", sa.Date(), nullable=False),
        sa.Column("to_date", sa.Date(), nullable=False),
        sa.Column("days", sa.Integer(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("substitute_faculty_id", sa.String(128), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("reviewed_by", sa.String(128), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_comment", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint(
            "leave_type IN ('CL', 'SL', 'EL', 'OD')",
            name="ck_leave_requests_type",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'cancelled')",
            name="ck_leave_requests_status",
        ),
        sa.CheckConstraint("from_date <= to_date", name="ck_leave_requests_dates"),
    )
    op.create_index(
        "ix_leave_requests_faculty",
        TABLE_NAME,
        ["faculty_id"],
    )
    op.create_index(
        "ix_leave_requests_status",
        TABLE_NAME,
        ["status"],
    )


def downgrade() -> None:
    op.drop_index("ix_leave_requests_status", table_name=TABLE_NAME)
    op.drop_index("ix_leave_requests_faculty", table_name=TABLE_NAME)
    op.drop_table(TABLE_NAME)
