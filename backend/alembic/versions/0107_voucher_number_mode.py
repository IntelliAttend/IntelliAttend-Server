"""Voucher number mode setting (AUTO / MANUAL) in accounts_settings.

Revision ID: qa0107_voucher_number_mode
Revises: qa0106_users_role_portal
Create Date: 2026-12-16
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0107_voucher_number_mode"
down_revision = "qa0106_users_role_portal"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "accounts_settings",
        sa.Column(
            "voucher_number_mode",
            sa.String(20),
            nullable=False,
            server_default="AUTO",
        ),
    )
    op.create_check_constraint(
        "ck_accounts_settings_voucher_number_mode",
        "accounts_settings",
        "voucher_number_mode IN ('AUTO', 'MANUAL')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_accounts_settings_voucher_number_mode",
        "accounts_settings",
        type_="check",
    )
    op.drop_column("accounts_settings", "voucher_number_mode")
