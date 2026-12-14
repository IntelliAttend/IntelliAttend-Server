"""Join the ID-card stage5 line with the current school-dev head.

``0119_merge_heads`` joined ``0070_id_card_template_design`` with
``3c722ea4859f``, but school-dev moved on afterwards (0069..0118, ending at
``s9a0b1c2d3e4``). After merging origin/school-dev into this branch the
graph had two heads again, which breaks ``alembic upgrade head`` in the
staging deploy. This no-op revision joins ``0119_merge_heads`` with
``s9a0b1c2d3e4`` so a single linear tip remains.
"""

from typing import Sequence, Union

revision: str = "0120_merge_idcard_schooldev_current"
down_revision: str | Sequence[str] | None = (
    "0119_merge_heads",
    "s9a0b1c2d3e4",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """No schema change: this revision only joins two heads."""


def downgrade() -> None:
    """No schema change: this revision only joins two heads."""
