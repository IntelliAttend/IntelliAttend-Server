"""Timetable entry overrides (date-specific changes).

Revision ID: 0094_timetable_entry_overrides
Revises: 0093_calendar_timetable_link
Create Date: 2026-12-02
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0094_timetable_entry_overrides"
down_revision: str | None = "0093_calendar_timetable_link"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "timetable_entry_overrides",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("entry_id", sa.Integer(), sa.ForeignKey("timetable_entries.id", ondelete="CASCADE"), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("faculty_id", sa.String(128), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("room_id", sa.String(50), sa.ForeignKey("rooms.id", ondelete="SET NULL"), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(128), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_timetable_entry_overrides_entry_date", "timetable_entry_overrides", ["entry_id", "date"])


def downgrade() -> None:
    op.drop_index("ix_timetable_entry_overrides_entry_date", table_name="timetable_entry_overrides")
    op.drop_table("timetable_entry_overrides")
