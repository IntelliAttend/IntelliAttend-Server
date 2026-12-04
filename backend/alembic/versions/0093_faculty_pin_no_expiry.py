"""Make faculty PINs persistent until faculty changes them.

Revision ID: 0093_faculty_pin_no_expiry
Revises: 0092_artifacts

Faculty PINs no longer expire by TTL. The expires_at column is kept nullable
for compatibility and historical rows are cleared.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "0093_faculty_pin_no_expiry"
down_revision: str | None = "0092_artifacts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "faculty_pins",
        "expires_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=True,
    )
    op.execute("UPDATE faculty_pins SET expires_at = NULL")


def downgrade() -> None:
    op.execute(
        "UPDATE faculty_pins SET expires_at = NOW() + INTERVAL '72 hours' WHERE expires_at IS NULL"
    )
    op.alter_column(
        "faculty_pins",
        "expires_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
    )
