"""ATTENDANCE-010: DB-level timetable slot integrity.

Revision ID: w1b2c3d4e5f6
Revises: v1b2c3d4e5f6
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "w1b2c3d4e5f6"
down_revision = "v1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_timetable_section_day_start",
        "timetable_slots",
        ["institution_id", "section_id", "day_of_week", "start_time"],
    )
    op.create_check_constraint(
        "ck_timetable_end_after_start",
        "timetable_slots",
        "end_time > start_time",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_timetable_end_after_start", "timetable_slots", type_="check"
    )
    op.drop_constraint(
        "uq_timetable_section_day_start", "timetable_slots", type_="unique"
    )
