"""Link timetable overrides to leave substitutions.

Revision ID: 0121_substitution_overrides
Revises: 0120_merge_heads
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0121_substitution_overrides"
down_revision: str | Sequence[str] | None = "0120_merge_heads"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "timetable_entry_overrides",
        sa.Column("original_faculty_id", sa.String(128), nullable=True),
    )
    op.add_column(
        "timetable_entry_overrides",
        sa.Column("leave_request_id", sa.String(36), nullable=True),
    )
    op.add_column(
        "timetable_entry_overrides",
        sa.Column(
            "status",
            sa.String(20),
            nullable=False,
            server_default="active",
        ),
    )
    op.create_index(
        "ix_timetable_entry_overrides_leave",
        "timetable_entry_overrides",
        ["leave_request_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_timetable_entry_overrides_leave",
        table_name="timetable_entry_overrides",
    )
    op.drop_column("timetable_entry_overrides", "status")
    op.drop_column("timetable_entry_overrides", "leave_request_id")
    op.drop_column("timetable_entry_overrides", "original_faculty_id")
