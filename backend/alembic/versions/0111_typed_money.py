"""F2: typed money for fee tables.

Float amounts are replaced with NUMERIC(14,2) and every money-bearing table
gets an explicit ISO currency code. Values are cast, not discarded.

Revision ID: 0111_typed_money
Revises: 0110_tenant_scope_hardening
"""

import sqlalchemy as sa

from alembic import op

revision = "0111_typed_money"
down_revision = "0110_tenant_scope_hardening"
branch_labels = None
depends_on = None

MONEY_COLUMNS = {
    "fee_adjustments": "amount",
    "fee_agreement_lines": "agreed_amount",
    "fee_agreements": "agreed_total",
    "fee_instalments": "amount",
    "fee_receipts": "amount",
    "fee_refunds": "amount",
    "fee_structure_lines": "amount",
}


def upgrade() -> None:
    for table, column in MONEY_COLUMNS.items():
        op.add_column(
            table,
            sa.Column(
                "currency_code",
                sa.String(length=3),
                nullable=False,
                server_default="INR",
            ),
        )
        op.alter_column(
            table,
            column,
            existing_type=sa.Float(),
            type_=sa.Numeric(14, 2),
            existing_nullable=True,
            postgresql_using=f"{column}::numeric(14,2)",
        )


def downgrade() -> None:
    for table, column in MONEY_COLUMNS.items():
        op.alter_column(
            table,
            column,
            existing_type=sa.Numeric(14, 2),
            type_=sa.Float(),
            existing_nullable=True,
            postgresql_using=f"{column}::double precision",
        )
        op.drop_column(table, "currency_code")
