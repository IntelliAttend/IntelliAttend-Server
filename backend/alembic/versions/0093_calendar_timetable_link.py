"""Link calendar declarations to timetable versions.

Revision ID: 0093_calendar_timetable_link
Revises: 0092_timetable_versions
Create Date: 2026-12-02
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0093_calendar_timetable_link"
down_revision: str | None = "0092_timetable_versions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "calendar_declarations",
        sa.Column(
            "timetable_version_id",
            sa.String(64),
            sa.ForeignKey("timetable_versions.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_calendar_declarations_timetable_version",
        "calendar_declarations",
        ["timetable_version_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_calendar_declarations_timetable_version", table_name="calendar_declarations")
    op.drop_column("calendar_declarations", "timetable_version_id")
