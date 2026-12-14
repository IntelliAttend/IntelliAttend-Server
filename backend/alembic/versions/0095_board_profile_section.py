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
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "board_profiles",
        sa.Column(
            "section_id",
            sa.String(50),
            sa.ForeignKey("sections.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index("ix_board_profiles_section", "board_profiles", ["section_id"])


def downgrade() -> None:
    op.drop_index("ix_board_profiles_section", table_name="board_profiles")
    op.drop_column("board_profiles", "section_id")
