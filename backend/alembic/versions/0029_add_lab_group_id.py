"""add lab_group_id to timetable_slots

Revision ID: 0029_add_lab_group_id
Revises: 0026
Create Date: 2026-08-16
"""

import sqlalchemy as sa

from alembic import op

revision = "0029_add_lab_group_id"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "timetable_slots",
        sa.Column("lab_group_id", sa.String(36), nullable=True),
    )
    op.create_index(
        "ix_timetable_slots_lab_group",
        "timetable_slots",
        ["lab_group_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_timetable_slots_lab_group", table_name="timetable_slots")
    op.drop_column("timetable_slots", "lab_group_id")
