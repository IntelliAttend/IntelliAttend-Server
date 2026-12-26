"""Configured Payment To parties in accounts_settings.

Revision ID: qa0110_payment_parties
Revises: qa0109_voucher_entry_settings
Create Date: 2026-12-16

Adds the settings-managed list of payees that Voucher Entry offers in the
"Payment To" dropdown (teachers, vendors, staff, ...). Defaults to an empty
list, so the dropdown keeps working exactly as before (history-only
suggestions plus free text) until an admin configures parties.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0110_payment_parties"
down_revision = "qa0109_voucher_entry_settings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "accounts_settings",
        sa.Column("payment_parties", sa.JSON(), nullable=False, server_default="[]"),
    )


def downgrade() -> None:
    op.drop_column("accounts_settings", "payment_parties")
