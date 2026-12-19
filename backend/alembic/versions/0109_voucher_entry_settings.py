"""Voucher entry rules in accounts_settings (numbering, dates, modes, validations).

Revision ID: qa0109_voucher_entry_settings
Revises: qa0108_institution_logo
Create Date: 2026-12-16

All new columns default to the behaviour that existed before this
migration (prefixes PV/RV/CV/JV/DN/CN, sequence start 1, manual override
allowed, future dates blocked, no period lock, no negative-balance or
duplicate-reference enforcement, no mandatory-field requirements, heads
not restricted). ``print_voucher_after_save`` defaults to true so the
entry form starts with "Print voucher after save" checked.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0109_voucher_entry_settings"
down_revision = "qa0108_institution_logo"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "accounts_settings",
        sa.Column(
            "voucher_prefixes",
            sa.JSON(),
            nullable=False,
            server_default='{"PAYMENT": "PV", "RECEIPT": "RV", "CONTRA": "CV", "JOURNAL": "JV", "DEBIT_NOTE": "DN", "CREDIT_NOTE": "CN"}',
        ),
    )
    op.add_column(
        "accounts_settings",
        sa.Column("voucher_sequence_start", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "accounts_settings",
        sa.Column("allow_manual_override", sa.Boolean(), nullable=False, server_default="true"),
    )
    op.add_column(
        "accounts_settings",
        sa.Column("allow_future_dates", sa.Boolean(), nullable=False, server_default="false"),
    )
    op.add_column(
        "accounts_settings",
        sa.Column("period_lock_date", sa.Date(), nullable=True),
    )
    op.add_column(
        "accounts_settings",
        sa.Column("payment_mode_defs", sa.JSON(), nullable=True),
    )
    op.add_column(
        "accounts_settings",
        sa.Column("negative_balance_action", sa.String(20), nullable=False, server_default="ALLOW"),
    )
    op.add_column(
        "accounts_settings",
        sa.Column(
            "duplicate_reference_behavior", sa.String(20), nullable=False, server_default="OFF"
        ),
    )
    op.add_column(
        "accounts_settings",
        sa.Column("require_reference_no", sa.String(20), nullable=False, server_default="OFF"),
    )
    op.add_column(
        "accounts_settings",
        sa.Column("require_narration", sa.String(20), nullable=False, server_default="OFF"),
    )
    op.add_column(
        "accounts_settings",
        sa.Column("require_attachment", sa.String(20), nullable=False, server_default="OFF"),
    )
    op.add_column(
        "accounts_settings",
        sa.Column("print_voucher_after_save", sa.Boolean(), nullable=False, server_default="true"),
    )
    op.add_column(
        "accounts_settings",
        sa.Column(
            "restrict_heads_to_admins", sa.Boolean(), nullable=False, server_default="false"
        ),
    )
    op.create_check_constraint(
        "ck_accounts_settings_seq_start",
        "accounts_settings",
        "voucher_sequence_start >= 1",
    )
    op.create_check_constraint(
        "ck_accounts_settings_negative_balance",
        "accounts_settings",
        "negative_balance_action IN ('ALLOW', 'WARN', 'BLOCK')",
    )
    op.create_check_constraint(
        "ck_accounts_settings_duplicate_reference",
        "accounts_settings",
        "duplicate_reference_behavior IN ('OFF', 'WARN', 'BLOCK')",
    )
    op.create_check_constraint(
        "ck_accounts_settings_require_reference",
        "accounts_settings",
        "require_reference_no IN ('OFF', 'ALL', 'NON_CASH')",
    )
    op.create_check_constraint(
        "ck_accounts_settings_require_narration",
        "accounts_settings",
        "require_narration IN ('OFF', 'ALL', 'NON_CASH')",
    )
    op.create_check_constraint(
        "ck_accounts_settings_require_attachment",
        "accounts_settings",
        "require_attachment IN ('OFF', 'ALL', 'NON_CASH')",
    )


def downgrade() -> None:
    for name in (
        "ck_accounts_settings_require_attachment",
        "ck_accounts_settings_require_narration",
        "ck_accounts_settings_require_reference",
        "ck_accounts_settings_duplicate_reference",
        "ck_accounts_settings_negative_balance",
        "ck_accounts_settings_seq_start",
    ):
        op.drop_constraint(name, "accounts_settings", type_="check")
    for column in (
        "restrict_heads_to_admins",
        "print_voucher_after_save",
        "require_attachment",
        "require_narration",
        "require_reference_no",
        "duplicate_reference_behavior",
        "negative_balance_action",
        "payment_mode_defs",
        "period_lock_date",
        "allow_future_dates",
        "allow_manual_override",
        "voucher_sequence_start",
        "voucher_prefixes",
    ):
        op.drop_column("accounts_settings", column)
