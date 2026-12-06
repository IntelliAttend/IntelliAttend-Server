"""Add per-file SmartBoard visibility to resources.

Revision ID: 0119_resource_board_visibility
Revises: 3c722ea4859f
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0119_resource_board_visibility"
down_revision: str | Sequence[str] | None = "3c722ea4859f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "resources",
        sa.Column(
            "board_visible",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "resources",
        sa.Column("board_visible_updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_resources_board_visible",
        "resources",
        ["institution_id", "faculty_id", "board_visible"],
    )


def downgrade() -> None:
    op.drop_index("ix_resources_board_visible", table_name="resources")
    op.drop_column("resources", "board_visible_updated_at")
    op.drop_column("resources", "board_visible")
