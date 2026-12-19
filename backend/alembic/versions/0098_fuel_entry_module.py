"""Fuel entry module: voucher-backed fuel records, vehicle fuel type and grants.

Revision ID: qa0098_fuel_entry_module
Revises: qa0097_vehicle_expenses_entry
Create Date: 2026-12-06

Fuel entries are PAYMENT vouchers with ``source_domain='FUEL_ENTRY'`` linked to
the existing ``fuel_entries`` table. No parallel voucher/ledger tables are
created; this migration only extends the link fields, reading precision and
granular permissions the entry screen needs.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0098_fuel_entry_module"
down_revision = "qa0097_vehicle_expenses_entry"
branch_labels = None
depends_on = None

NEW_PERMISSIONS = (
    "accounts:fuel:view",
    "accounts:fuel:create",
    "accounts:fuel:edit",
    "accounts:fuel:cancel",
    "accounts:fuel:print",
    "accounts:fuel:export",
)

PERMISSION_COPY = (
    ("accounts:fuel:manage", "accounts:fuel:view"),
    ("accounts:fuel:manage", "accounts:fuel:create"),
    ("accounts:fuel:manage", "accounts:fuel:edit"),
    ("accounts:fuel:manage", "accounts:fuel:cancel"),
    ("accounts:view", "accounts:fuel:print"),
    ("accounts:report:export", "accounts:fuel:export"),
)


def upgrade() -> None:
    op.add_column("vehicles", sa.Column("fuel_type", sa.String(20), nullable=True))

    op.alter_column(
        "fuel_entries",
        "odometer_reading",
        existing_type=sa.Integer(),
        type_=sa.Numeric(18, 2),
        existing_nullable=True,
        postgresql_using="odometer_reading::numeric",
    )
    for name, column_type in (
        ("party_name", sa.String(150)),
        ("debit_account_id", sa.String(36)),
        ("credit_account_id", sa.String(36)),
        ("cash_account_id", sa.String(36)),
        ("previous_reading", sa.Numeric(18, 2)),
        ("current_reading", sa.Numeric(18, 2)),
        ("updated_by", sa.String(128)),
        ("updated_at", sa.DateTime(timezone=True)),
        ("cancellation_reason", sa.String(500)),
    ):
        op.add_column("fuel_entries", sa.Column(name, column_type, nullable=True))
    op.create_index(
        "ix_fuel_scope_voucher", "fuel_entries", ["institution_id", "voucher_id"]
    )
    op.create_index(
        "ix_fuel_scope_party_date", "fuel_entries", ["institution_id", "party_name", "entry_date"]
    )
    _copy_custom_role_permissions()


def _copy_custom_role_permissions() -> None:
    bind = op.get_bind()
    for old_permission, new_permission in PERMISSION_COPY:
        bind.execute(
            sa.text(
                """
                INSERT INTO institution_role_permissions
                    (institution_id, role_key, permission, allowed, updated_at)
                SELECT source.institution_id, source.role_key, CAST(:new_permission AS varchar),
                       true, now()
                FROM institution_role_permissions AS source
                WHERE source.permission = :old_permission
                  AND source.allowed = true
                  AND NOT EXISTS (
                      SELECT 1 FROM institution_role_permissions AS existing
                      WHERE existing.institution_id = source.institution_id
                        AND existing.role_key = source.role_key
                        AND existing.permission = CAST(:new_permission AS varchar)
                  )
                ON CONFLICT (institution_id, role_key, permission) DO NOTHING
                """
            ),
            {"old_permission": old_permission, "new_permission": new_permission},
        )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "DELETE FROM institution_role_permissions WHERE permission IN :permissions"
        ).bindparams(sa.bindparam("permissions", expanding=True)),
        {"permissions": NEW_PERMISSIONS},
    )
    op.drop_index("ix_fuel_scope_party_date", table_name="fuel_entries")
    op.drop_index("ix_fuel_scope_voucher", table_name="fuel_entries")
    for name in (
        "cancellation_reason",
        "updated_at",
        "updated_by",
        "current_reading",
        "previous_reading",
        "cash_account_id",
        "credit_account_id",
        "debit_account_id",
        "party_name",
    ):
        op.drop_column("fuel_entries", name)
    op.alter_column(
        "fuel_entries",
        "odometer_reading",
        existing_type=sa.Numeric(18, 2),
        type_=sa.Integer(),
        existing_nullable=True,
        postgresql_using="odometer_reading::integer",
    )
    op.drop_column("vehicles", "fuel_type")
