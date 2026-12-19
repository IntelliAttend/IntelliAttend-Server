"""Vehicle expense entry: vehicle type, reporting indexes and expense ledgers.

Revision ID: qa0097_vehicle_expenses_entry
Revises: qa0096_accounts_voucher_entry
Create Date: 2026-12-05

Vehicle expenses are an ordinary PAYMENT voucher linked to ``vehicle_expenses``.
This migration only adds the vehicle attribute the entry screen needs, query
indexes for vehicle-wise reporting, and the seeded expense heads/accounts the
category picker reads from the database. No parallel voucher or ledger tables
are introduced.
"""

import uuid

import sqlalchemy as sa

from alembic import op

revision = "qa0097_vehicle_expenses_entry"
down_revision = "qa0096_accounts_voucher_entry"
branch_labels = None
depends_on = None

# (head code, head/account name, account code) — configurable master data.
VEHICLE_EXPENSE_HEADS = (
    ("VEH-FUEL", "Fuel Expenses", "ACC-VEH-FUEL"),
    ("VEH-MAINT", "Vehicle Maintenance", "ACC-VEH-MAINT"),
    ("VEH-REPAIR", "Vehicle Repairs", "ACC-VEH-REPAIR"),
    ("VEH-INSUR", "Vehicle Insurance", "ACC-VEH-INSUR"),
    ("VEH-TAX", "Vehicle Tax", "ACC-VEH-TAX"),
    ("VEH-OTHER", "Other Vehicle Expenses", "ACC-VEH-OTHER"),
)

# Custom roles that opted into vouchers/exports inherit the matching granular
# vehicle-expense permission. Static roles are handled in policies.py.
PERMISSION_COPY = (
    ("accounts:view", "accounts:vehicle-expense:view"),
    ("accounts:view", "accounts:vehicle-expense:print"),
    ("accounts:voucher:create", "accounts:vehicle-expense:create"),
    ("accounts:voucher:edit", "accounts:vehicle-expense:edit"),
    ("accounts:voucher:cancel", "accounts:vehicle-expense:cancel"),
    ("accounts:report:export", "accounts:vehicle-expense:export"),
)


def upgrade() -> None:
    op.add_column("vehicles", sa.Column("vehicle_type", sa.String(40), nullable=True))
    op.create_index(
        "ix_vehicle_expenses_scope_voucher",
        "vehicle_expenses",
        ["institution_id", "voucher_id"],
    )
    op.create_index(
        "ix_vehicle_expenses_scope_vehicle_date",
        "vehicle_expenses",
        ["institution_id", "vehicle_id", "expense_date"],
    )
    _seed_vehicle_expense_accounts()
    _copy_custom_role_permissions()


def _seed_vehicle_expense_accounts() -> None:
    """Seed one posting account per vehicle-expense category for every tenant."""
    bind = op.get_bind()
    tenants = bind.execute(sa.text("SELECT id FROM institutions ORDER BY id")).scalars().all()
    for tenant_id in tenants:
        bind.execute(
            sa.text("SELECT set_config('app.current_institution_id', :tid, true)"),
            {"tid": tenant_id},
        )
        for head_code, name, account_code in VEHICLE_EXPENSE_HEADS:
            head_id = _ensure_head(bind, tenant_id, head_code, name)
            _ensure_account(bind, tenant_id, head_id, account_code, name)


def _ensure_head(bind, tenant_id: str, code: str, name: str) -> str:
    row = bind.execute(
        sa.text(
            "SELECT id FROM account_heads WHERE institution_id = :tid AND code = :code"
        ),
        {"tid": tenant_id, "code": code},
    ).scalar_one_or_none()
    if row:
        return row
    head_id = str(uuid.uuid4())
    bind.execute(
        sa.text(
            """
            INSERT INTO account_heads
                (id, institution_id, code, name, category, parent_id, nature,
                 is_active, created_at, updated_at)
            VALUES
                (:id, :tid, :code, :name, 'EXPENSE', NULL, 'DEBIT', true, now(), now())
            """
        ),
        {"id": head_id, "tid": tenant_id, "code": code, "name": name},
    )
    return head_id


def _ensure_account(
    bind, tenant_id: str, head_id: str, code: str, name: str
) -> str:
    row = bind.execute(
        sa.text(
            "SELECT id FROM accounts WHERE institution_id = :tid AND code = :code"
        ),
        {"tid": tenant_id, "code": code},
    ).scalar_one_or_none()
    if row:
        return row
    account_id = str(uuid.uuid4())
    bind.execute(
        sa.text(
            """
            INSERT INTO accounts
                (id, institution_id, head_id, code, name, account_type, bank_name,
                 opening_balance, opening_nature, is_active, created_at, updated_at)
            VALUES
                (:id, :tid, :head_id, :code, :name, 'GENERAL', NULL,
                 0, 'DEBIT', true, now(), now())
            """
        ),
        {
            "id": account_id,
            "tid": tenant_id,
            "head_id": head_id,
            "code": code,
            "name": name,
        },
    )
    return account_id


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
            "DELETE FROM institution_role_permissions WHERE permission IN "
            "('accounts:vehicle-expense:view', 'accounts:vehicle-expense:create', "
            "'accounts:vehicle-expense:edit', 'accounts:vehicle-expense:cancel', "
            "'accounts:vehicle-expense:print', 'accounts:vehicle-expense:export')"
        )
    )
    op.drop_index(
        "ix_vehicle_expenses_scope_vehicle_date", table_name="vehicle_expenses"
    )
    op.drop_index("ix_vehicle_expenses_scope_voucher", table_name="vehicle_expenses")
    op.drop_column("vehicles", "vehicle_type")
