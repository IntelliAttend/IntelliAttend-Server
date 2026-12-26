"""Payee Type master for Voucher Entry (Accounts → Voucher Settings).

Revision ID: qa0111_payee_types
Revises: qa0110_payment_parties
Create Date: 2026-12-16

Creates the tenant-scoped ``payee_types`` master (Teacher, Vendor, ...) used
by the Voucher Entry "Payee Type" dropdown and links payment vouchers to it
through ``vouchers.payee_type_id``. Rows are soft-deleted so historical
vouchers keep their category. RLS mirrors every other tenant table.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0111_payee_types"
down_revision = "qa0110_payment_parties"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "payee_types",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("description", sa.String(300), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("display_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_by", sa.String(128), nullable=True),
        sa.Column("updated_by", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_payee_types_institution_id", "payee_types", ["institution_id"])
    op.create_index(
        "ix_payee_types_scope_order", "payee_types", ["institution_id", "display_order"]
    )
    op.create_index(
        "uq_payee_types_scope_code",
        "payee_types",
        ["institution_id", "code"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "uq_payee_types_scope_name",
        "payee_types",
        ["institution_id", "name"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )

    op.execute(
        """
        ALTER TABLE payee_types ENABLE ROW LEVEL SECURITY;
        DROP POLICY IF EXISTS tenant_isolation ON payee_types;
        CREATE POLICY tenant_isolation ON payee_types
            FOR ALL
            USING (
                current_setting('app.current_user_role', true) = 'super_admin'
                OR institution_id = current_setting('app.current_institution_id', true)
            )
            WITH CHECK (
                current_setting('app.current_user_role', true) = 'super_admin'
                OR institution_id = current_setting('app.current_institution_id', true)
            );
        """
    )

    op.add_column("vouchers", sa.Column("payee_type_id", sa.String(36), nullable=True))
    op.create_foreign_key(
        "fk_vouchers_payee_type_id",
        "vouchers",
        "payee_types",
        ["payee_type_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_vouchers_payee_type_id", "vouchers", ["payee_type_id"])


def downgrade() -> None:
    op.drop_index("ix_vouchers_payee_type_id", table_name="vouchers")
    op.drop_constraint("fk_vouchers_payee_type_id", "vouchers", type_="foreignkey")
    op.drop_column("vouchers", "payee_type_id")
    op.execute("DROP POLICY IF EXISTS tenant_isolation ON payee_types")
    op.drop_table("payee_types")
