"""Merge the foundation (0118) and school-dev (ca61a44890bd) Alembic heads.

Both branches changed only data/schema guarded by their own migrations; this
revision joins them so a single ``alembic upgrade head`` reaches a linear tip.
"""

from typing import Sequence, Union

revision: str = "3c722ea4859f"
down_revision: str | Sequence[str] | None = (
    "0118_submitted_at_timestamptz",
    "ca61a44890bd",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """No schema change: this revision only joins two heads."""


def downgrade() -> None:
    """No schema change: this revision only joins two heads."""
