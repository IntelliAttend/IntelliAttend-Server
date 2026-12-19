"""retire the retail Store module

Revision ID: qa0057_retire_legacy_store
Revises: qa0056_store_inventory
Create Date: 2026-11-22

Drops the retail-only Store tables while preserving the generic masters the
kitchen needs: units, unit conversions, suppliers and stock locations. The
Store entitlement is replaced by ``kitchen_inventory`` and the role assignment
check constraints learn the new kitchen personas.

The downgrade is intentionally not data-reversible. A verified logical backup
must exist before this revision is applied; recreating empty retail tables
would silently discard the tenant's data.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0057_retire_legacy_store"
down_revision = "qa0056_store_inventory"
branch_labels = None
depends_on = None

_RETAIL_TABLES = (
    # Children before parents. Return lines reference the sale/purchase lines.
    "purchase_return_items",
    "purchase_returns",
    "sales_return_items",
    "sales_returns",
    "sale_items",
    "sales",
    "purchase_items",
    "purchases",
    "stock_adjustment_items",
    "stock_adjustments",
    "material_indent_items",
    "material_indents",
    "stock_openings",
    "stock_transactions",
    "stock_balances",
    "stock_batches",
    "items",
    "item_subcategories",
    "item_categories",
)

_PERSONAS = (
    "'principal', 'admin', 'hod', 'faculty', 'student', 'registrar', "
    "'accounts', 'exam_cell', 'watchman', 'kitchen_manager', 'hostel_admin', "
    "'store_keeper', 'accountant', 'viewer', 'warden'"
)


def _drop_constraint(table: str, name: str) -> None:
    # The ORM naming convention renders ``ck_<table>_<name>`` for checks that
    # already carry a ``ck_`` prefix, so drop that spelling as well.
    op.execute(sa.text(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}"))
    op.execute(sa.text(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS ck_{table}_{name}"))


def _add_check(table: str, name: str, expression: str) -> None:
    op.execute(sa.text(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {name}"))
    op.execute(sa.text(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({expression})"))


def upgrade() -> None:
    op.add_column(
        "stock_locations",
        sa.Column(
            "location_type",
            sa.String(20),
            nullable=False,
            server_default=sa.text("'STORE'"),
        ),
    )
    _add_check(
        "stock_locations",
        "ck_stock_locations_location_type",
        "location_type IN ('STORE', 'KITCHEN')",
    )

    # Existing locations were central stores. Kitchen locations are seeded by
    # the following revision, after the kitchen tables exist.
    op.execute(sa.text("UPDATE stock_locations SET location_type = 'STORE'"))

    _drop_constraint("user_role_assignments", "ck_user_role_assignments_persona")
    _drop_constraint("user_role_assignments", "ck_user_role_assignments_scope")
    _add_check(
        "user_role_assignments",
        "ck_user_role_assignments_persona",
        f"persona IN ({_PERSONAS})",
    )
    _add_check(
        "user_role_assignments",
        "ck_user_role_assignments_scope",
        "(persona IN ('warden', 'hostel_admin') AND hostel_id IS NOT NULL AND stock_location_id IS NULL) OR "
        "(persona = 'store_keeper' AND stock_location_id IS NOT NULL AND hostel_id IS NULL) OR "
        "(persona NOT IN ('warden', 'hostel_admin', 'store_keeper') AND "
        "hostel_id IS NULL AND stock_location_id IS NULL)",
    )

    bind = op.get_bind()
    bind.execute(
        sa.text(
            "DELETE FROM institution_modules "
            "WHERE module_code = 'store_inventory' "
            "AND institution_id IN (SELECT id FROM institutions WHERE slug = 'mrcet')"
        )
    )
    bind.execute(
        sa.text(
            """
            INSERT INTO institution_modules
                (institution_id, module_code, enabled, plan_code, config, activated_at)
            SELECT id, 'kitchen_inventory', true, NULL, '{}'::jsonb, now()
            FROM institutions
            WHERE slug = 'mrcet'
            ON CONFLICT (institution_id, module_code) DO NOTHING
            """
        )
    )

    for table in _RETAIL_TABLES:
        op.drop_table(table)


def downgrade() -> None:
    raise NotImplementedError(
        "qa0057_retire_legacy_store is destructive. Restore the verified backup "
        "and downgrade the database manually if the retail Store must be returned."
    )
