"""create institution_holidays table

Revision ID: 0039_create_institution_holidays
Revises: 0038_add_applicant_type_to_leave_requests
Create Date: 2026-09-13

"""

import sqlalchemy as sa

from alembic import op

revision = "0039_create_institution_holidays"
down_revision = "0038_add_applicant_type_to_leave_requests"
branch_labels = None
depends_on = None

TABLE_NAME = "institution_holidays"


def upgrade() -> None:
    op.create_table(
        TABLE_NAME,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "institution_id",
            sa.String(20),
            sa.ForeignKey("institutions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint(
            "institution_id", "date", name="uq_institution_holidays_inst_date"
        ),
    )
    op.create_index(
        "ix_institution_holidays_inst_date",
        TABLE_NAME,
        ["institution_id", "date"],
    )


def downgrade() -> None:
    op.drop_index("ix_institution_holidays_inst_date", table_name=TABLE_NAME)
    op.drop_table(TABLE_NAME)
