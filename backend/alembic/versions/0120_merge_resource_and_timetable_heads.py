"""Merge the resource-visibility and timetable-version heads.

Revision ID: 0120_merge_heads
Revises: 0119_resource_board_visibility, b7e3f1a94c20
"""

from typing import Sequence, Union

revision: str = "0120_merge_heads"
down_revision: str | Sequence[str] | None = (
    "0119_resource_board_visibility",
    "b7e3f1a94c20",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """No schema change: this revision only joins two heads."""


def downgrade() -> None:
    """No schema change: this revision only joins two heads."""
