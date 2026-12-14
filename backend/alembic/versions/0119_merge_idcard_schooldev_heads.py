"""Merge the ID-card stage5 head and the school-dev/foundation head.

Both branches were merged at code level (a3ec505b) but each kept its own
Alembic head: ``0070_id_card_template_design`` (this branch) and
``3c722ea4859f`` (school-dev + foundation). This no-op revision joins them
so a single ``alembic upgrade head`` reaches one linear tip and applies the
school-dev schema the merged code now expects (e.g.
``users.permission_revoked_at`` from ``0074_permission_revocation``).
"""

from typing import Sequence, Union

revision: str = "0119_merge_heads"
down_revision: str | Sequence[str] | None = (
    "0070_id_card_template_design",
    "3c722ea4859f",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """No schema change: this revision only joins two heads."""


def downgrade() -> None:
    """No schema change: this revision only joins two heads."""
