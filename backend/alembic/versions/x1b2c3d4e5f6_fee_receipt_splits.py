"""Add head-wise split allocations to fee receipts.

Revision ID: x1b2c3d4e5f6
Revises: qa0116_voucher_capture_codes
"""

from __future__ import annotations

from alembic import op

revision = "x1b2c3d4e5f6"
down_revision = "qa0116_voucher_capture_codes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE fee_receipts
          ADD COLUMN IF NOT EXISTS split_allocations JSONB,
          ADD COLUMN IF NOT EXISTS account_id VARCHAR(36);
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE fee_receipts DROP COLUMN IF EXISTS split_allocations, DROP COLUMN IF EXISTS account_id;")
