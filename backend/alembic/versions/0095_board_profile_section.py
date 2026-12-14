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
    # Idempotent: the id-card branch already added section_id (+FK) to
    # board_profiles before this branch merged in, so guard both objects.
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {c["name"] for c in inspector.get_columns("board_profiles")}
    if "section_id" not in columns:
        op.add_column(
            "board_profiles",
            sa.Column(
                "section_id",
                sa.String(50),
                sa.ForeignKey("sections.id", ondelete="SET NULL"),
                nullable=True,
            ),
        )
    indexes = {i["name"] for i in inspector.get_indexes("board_profiles")}
    if "ix_board_profiles_section" not in indexes:
        op.create_index("ix_board_profiles_section", "board_profiles", ["section_id"])


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    indexes = {i["name"] for i in inspector.get_indexes("board_profiles")}
    if "ix_board_profiles_section" in indexes:
        op.drop_index("ix_board_profiles_section", table_name="board_profiles")
    columns = {c["name"] for c in inspector.get_columns("board_profiles")}
    if "section_id" in columns:
        op.drop_column("board_profiles", "section_id")
