"""Add section_id to board_profiles for timetable resolution.

Revision ID: 0095_board_profile_section
Revises: 0094_timetable_entry_overrides
Create Date: 2026-12-02
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0095_board_profile_section"
down_revision: str | None = "0094_timetable_entry_overrides"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Prod lineage already has this column/FK; stay idempotent so the 0091 -> head
    # rehearsal and production cutover cannot fail on DuplicateColumn.
    op.execute(
        sa.text(
            "ALTER TABLE board_profiles ADD COLUMN IF NOT EXISTS section_id VARCHAR(50) "
            "REFERENCES sections(id) ON DELETE SET NULL"
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_board_profiles_section ON board_profiles (section_id)"
        )
    )


def downgrade() -> None:
    op.drop_index("ix_board_profiles_section", table_name="board_profiles")
    op.drop_column("board_profiles", "section_id")
