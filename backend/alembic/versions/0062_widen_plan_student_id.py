"""Widen hostel_plan_purchases.student_id to hold email-style student IDs.

Revision ID: qa0062_widen_plan_student_id
Revises: qa0061_hostel_joining_plans
Create Date: 2026-11-25

0061 created the column as varchar(36), matching UUID-style IDs. This tenant
uses email addresses as user IDs, so purchases failed on insert. The ORM model
was already varchar(128); this migration brings the live database in line.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0062_widen_plan_student_id"
down_revision = "qa0061_hostel_joining_plans"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "hostel_plan_purchases",
        "student_id",
        existing_type=sa.String(36),
        type_=sa.String(128),
        existing_nullable=False,
    )


def downgrade() -> None:
    # Refuse to shrink if any stored id would be truncated.
    conn = op.get_bind()
    too_long = conn.execute(
        sa.text("SELECT count(*) FROM hostel_plan_purchases WHERE length(student_id) > 36")
    ).scalar_one()
    if too_long:
        raise RuntimeError(
            f"Cannot downgrade: {too_long} purchase(s) have student_id longer than 36 chars."
        )
    op.alter_column(
        "hostel_plan_purchases",
        "student_id",
        existing_type=sa.String(128),
        type_=sa.String(36),
        existing_nullable=False,
    )
