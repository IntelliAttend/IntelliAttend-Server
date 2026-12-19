"""Stores module: item masters, stock engine, unified store documents.

Revision ID: qa0102_stores_module
Revises: qa0101_fuel_masters
Create Date: 2026-12-10

Rebuilds the retail store capability on the surviving generic masters
(``stock_locations``, ``units``, unit conversions and ``suppliers``) with one
unified document model instead of the retired per-type tables. Tables are
created from the models metadata so the migration and the ORM cannot drift;
``0103`` carries the later column additions idempotently.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0102_stores_module"
down_revision = "qa0101_fuel_masters"
branch_labels = None
depends_on = None

NEW_PERMISSIONS = (
    "stores:view",
    "stores:item:manage",
    "stores:purchase:manage",
    "stores:purchase:approve",
    "stores:sale:manage",
    "stores:outward:manage",
    "stores:inward:manage",
    "stores:stock:manage",
    "stores:report:view",
    "stores:report:export",
)

PERMISSION_COPY = (
    ("accounts:view", "stores:view"),
    ("accounts:report:view", "stores:report:view"),
    ("accounts:report:export", "stores:report:export"),
    ("accounts:voucher:create", "stores:item:manage"),
    ("accounts:voucher:create", "stores:purchase:manage"),
    ("accounts:voucher:create", "stores:sale:manage"),
    ("accounts:voucher:create", "stores:outward:manage"),
    ("accounts:voucher:create", "stores:inward:manage"),
    ("accounts:voucher:create", "stores:stock:manage"),
    ("accounts:voucher:approve", "stores:purchase:approve"),
)

TABLES = (
    "item_categories",
    "store_items",
    "store_customers",
    "store_tax_rates",
    "store_stock_batches",
    "store_stock_balances",
    "store_stock_ledger",
    "store_documents",
    "store_document_items",
    "stores_audit_events",
)


def _store_tables():
    from app.models.base import Base

    import app.models.stores  # noqa: F401  (registers the tables)

    return [Base.metadata.tables[name] for name in TABLES if name in Base.metadata.tables]


def upgrade() -> None:
    bind = op.get_bind()
    for table in _store_tables():
        table.create(bind=bind, checkfirst=True)

    bind.execute(
        sa.text(
            """
            INSERT INTO institution_modules
                (institution_id, module_code, enabled, plan_code, config, activated_at)
            SELECT institution_id, 'stores', true, plan_code, '{}'::jsonb, now()
            FROM institution_modules
            WHERE module_code = 'accounts'
            ON CONFLICT (institution_id, module_code) DO NOTHING
            """
        )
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
    bind.execute(sa.text("DELETE FROM institution_modules WHERE module_code = 'stores'"))
    for table in reversed(_store_tables()):
        table.drop(bind=bind, checkfirst=True)
