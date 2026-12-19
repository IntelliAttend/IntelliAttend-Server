"""store inventory schema

Revision ID: qa0056_store_inventory
Revises: qa0055_hostel_seat_inventory
Create Date: 2026-11-21

Creates the tenant-owned Store inventory tables: masters, batches, balances,
append-only transaction ledger, purchases/sales and their returns, adjustments
and material indents. Every table carries institution_id, an index and an RLS
policy. Stock movement writes update balances in the same DB transaction.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0056_store_inventory"
down_revision = "qa0055_hostel_seat_inventory"
branch_labels = None
depends_on = None

_NEW_TABLES = (
    "item_categories",
    "item_subcategories",
    "units",
    "unit_conversions",
    "suppliers",
    "items",
    "stock_batches",
    "stock_balances",
    "stock_transactions",
    "stock_openings",
    "purchases",
    "purchase_items",
    "purchase_returns",
    "purchase_return_items",
    "sales",
    "sale_items",
    "sales_returns",
    "sales_return_items",
    "stock_adjustments",
    "stock_adjustment_items",
    "material_indents",
    "material_indent_items",
)


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    ]


def _tenant_fk() -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(["institution_id"], ["institutions.id"], ondelete="CASCADE")


def _index(table: str, *columns: str) -> None:
    op.create_index(f"ix_{table}_{'_'.join(columns)}", table, list(columns))


def _rls(table: str) -> None:
    op.execute(
        f"""
        ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
        DROP POLICY IF EXISTS tenant_isolation ON {table};
        CREATE POLICY tenant_isolation ON {table}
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


def upgrade() -> None:
    # ── Masters ────────────────────────────────────────────────────────────
    op.create_table(
        "item_categories",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("code", sa.String(30), nullable=False),
        sa.Column("description", sa.String(500), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        *_timestamps(),
        _tenant_fk(),
        sa.UniqueConstraint("institution_id", "code", name="uq_item_categories_institution_code"),
    )
    _index("item_categories", "institution_id")

    op.create_table(
        "item_subcategories",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("category_id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("code", sa.String(30), nullable=False),
        sa.Column("description", sa.String(500), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        *_timestamps(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["category_id"], ["item_categories.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("institution_id", "category_id", "code", name="uq_item_subcategories_scope_code"),
    )
    _index("item_subcategories", "institution_id")
    _index("item_subcategories", "category_id")

    op.create_table(
        "units",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("code", sa.String(20), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        *_timestamps(),
        _tenant_fk(),
        sa.UniqueConstraint("institution_id", "code", name="uq_units_institution_code"),
    )
    _index("units", "institution_id")

    op.create_table(
        "unit_conversions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("from_unit_id", sa.String(36), nullable=False),
        sa.Column("to_unit_id", sa.String(36), nullable=False),
        sa.Column("factor", sa.Numeric(14, 6), nullable=False),
        *_timestamps(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["from_unit_id"], ["units.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["to_unit_id"], ["units.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("institution_id", "from_unit_id", "to_unit_id", name="uq_unit_conversions_scope"),
        sa.CheckConstraint("factor > 0", name="ck_unit_conversions_factor"),
    )
    _index("unit_conversions", "institution_id")

    op.create_table(
        "suppliers",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("code", sa.String(30), nullable=False),
        sa.Column("contact_person", sa.String(150), nullable=True),
        sa.Column("phone", sa.String(30), nullable=True),
        sa.Column("email", sa.String(255), nullable=True),
        sa.Column("address", sa.String(500), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        *_timestamps(),
        _tenant_fk(),
        sa.UniqueConstraint("institution_id", "code", name="uq_suppliers_institution_code"),
    )
    _index("suppliers", "institution_id")

    op.create_table(
        "items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("category_id", sa.String(36), nullable=False),
        sa.Column("subcategory_id", sa.String(36), nullable=True),
        sa.Column("unit_id", sa.String(36), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("code", sa.String(50), nullable=False),
        sa.Column("barcode", sa.String(100), nullable=True),
        sa.Column("description", sa.String(500), nullable=True),
        sa.Column("purchase_price", sa.Numeric(12, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("sale_price", sa.Numeric(12, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("gst_pct", sa.Numeric(6, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("minimum_qty", sa.Numeric(14, 3), nullable=False, server_default=sa.text("0")),
        sa.Column("maximum_qty", sa.Numeric(14, 3), nullable=False, server_default=sa.text("0")),
        sa.Column("reorder_level", sa.Numeric(14, 3), nullable=False, server_default=sa.text("0")),
        sa.Column("image_url", sa.String(500), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        *_timestamps(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["category_id"], ["item_categories.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["subcategory_id"], ["item_subcategories.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["unit_id"], ["units.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("institution_id", "code", name="uq_items_institution_code"),
    )
    _index("items", "institution_id")
    _index("items", "category_id")

    # ── Batches, balances and ledger ───────────────────────────────────────
    op.create_table(
        "stock_batches",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("item_id", sa.String(36), nullable=False),
        sa.Column("batch_number", sa.String(60), nullable=False),
        sa.Column("manufacturing_date", sa.Date(), nullable=True),
        sa.Column("expiry_date", sa.Date(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        *_timestamps(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("institution_id", "item_id", "batch_number", name="uq_stock_batches_scope_number"),
    )
    _index("stock_batches", "institution_id")
    _index("stock_batches", "item_id")

    op.create_table(
        "stock_balances",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("stock_location_id", sa.String(36), nullable=False),
        sa.Column("item_id", sa.String(36), nullable=False),
        sa.Column("batch_id", sa.String(36), nullable=False),
        sa.Column("quantity", sa.Numeric(14, 3), nullable=False, server_default=sa.text("0")),
        sa.Column("average_cost", sa.Numeric(12, 2), nullable=False, server_default=sa.text("0")),
        *_timestamps(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["stock_location_id"], ["stock_locations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["batch_id"], ["stock_batches.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint(
            "institution_id", "stock_location_id", "item_id", "batch_id",
            name="uq_stock_balances_scope_item_batch",
        ),
        sa.CheckConstraint("quantity >= 0", name="ck_stock_balances_quantity"),
    )
    _index("stock_balances", "institution_id")
    _index("stock_balances", "stock_location_id")
    _index("stock_balances", "item_id")

    op.create_table(
        "stock_transactions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("stock_location_id", sa.String(36), nullable=False),
        sa.Column("item_id", sa.String(36), nullable=False),
        sa.Column("batch_id", sa.String(36), nullable=False),
        sa.Column("transaction_type", sa.String(30), nullable=False),
        sa.Column("reference_type", sa.String(40), nullable=False),
        sa.Column("reference_id", sa.String(36), nullable=False),
        sa.Column("quantity", sa.Numeric(14, 3), nullable=False),
        sa.Column("unit_cost", sa.Numeric(12, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("balance_after", sa.Numeric(14, 3), nullable=False),
        sa.Column("transaction_date", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("actor_id", sa.String(128), nullable=True),
        sa.Column("remarks", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["stock_location_id"], ["stock_locations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["batch_id"], ["stock_batches.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.CheckConstraint(
            "transaction_type IN ('OPENING', 'PURCHASE', 'PURCHASE_RETURN', 'SALE', "
            "'SALE_RETURN', 'ADJUSTMENT_IN', 'ADJUSTMENT_OUT', 'INDENT_ISSUE')",
            name="ck_stock_transactions_type",
        ),
    )
    _index("stock_transactions", "institution_id")
    _index("stock_transactions", "stock_location_id")
    _index("stock_transactions", "item_id")
    _index("stock_transactions", "institution_id", "stock_location_id", "item_id")
    _index("stock_transactions", "institution_id", "transaction_date")

    op.create_table(
        "stock_openings",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("stock_location_id", sa.String(36), nullable=False),
        sa.Column("item_id", sa.String(36), nullable=False),
        sa.Column("batch_id", sa.String(36), nullable=False),
        sa.Column("quantity", sa.Numeric(14, 3), nullable=False),
        sa.Column("unit_cost", sa.Numeric(12, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("opening_date", sa.Date(), nullable=False),
        sa.Column("remarks", sa.String(500), nullable=True),
        sa.Column("created_by", sa.String(128), nullable=True),
        *_timestamps(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["stock_location_id"], ["stock_locations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["batch_id"], ["stock_batches.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("quantity > 0", name="ck_stock_openings_quantity"),
    )
    _index("stock_openings", "institution_id")
    _index("stock_openings", "stock_location_id")

    # ── Purchases ──────────────────────────────────────────────────────────
    op.create_table(
        "purchases",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("stock_location_id", sa.String(36), nullable=False),
        sa.Column("supplier_id", sa.String(36), nullable=False),
        sa.Column("purchase_number", sa.String(40), nullable=False),
        sa.Column("purchase_date", sa.Date(), nullable=False),
        sa.Column("total_amount", sa.Numeric(14, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'POSTED'")),
        sa.Column("remarks", sa.String(500), nullable=True),
        sa.Column("created_by", sa.String(128), nullable=True),
        *_timestamps(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["stock_location_id"], ["stock_locations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["supplier_id"], ["suppliers.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("institution_id", "purchase_number", name="uq_purchases_scope_number"),
    )
    _index("purchases", "institution_id")
    _index("purchases", "stock_location_id")
    _index("purchases", "supplier_id")

    op.create_table(
        "purchase_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("purchase_id", sa.String(36), nullable=False),
        sa.Column("item_id", sa.String(36), nullable=False),
        sa.Column("batch_id", sa.String(36), nullable=False),
        sa.Column("quantity", sa.Numeric(14, 3), nullable=False),
        sa.Column("unit_cost", sa.Numeric(12, 2), nullable=False),
        sa.Column("gst_pct", sa.Numeric(6, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("line_total", sa.Numeric(14, 2), nullable=False),
        *_timestamps(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["purchase_id"], ["purchases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["batch_id"], ["stock_batches.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("purchase_id", "item_id", "batch_id", name="uq_purchase_items_line"),
        sa.CheckConstraint("quantity > 0", name="ck_purchase_items_quantity"),
    )
    _index("purchase_items", "institution_id")
    _index("purchase_items", "purchase_id")

    op.create_table(
        "purchase_returns",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("purchase_id", sa.String(36), nullable=False),
        sa.Column("return_number", sa.String(40), nullable=False),
        sa.Column("return_date", sa.Date(), nullable=False),
        sa.Column("total_amount", sa.Numeric(14, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("remarks", sa.String(500), nullable=True),
        sa.Column("created_by", sa.String(128), nullable=True),
        *_timestamps(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["purchase_id"], ["purchases.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("institution_id", "return_number", name="uq_purchase_returns_scope_number"),
    )
    _index("purchase_returns", "institution_id")

    op.create_table(
        "purchase_return_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("purchase_return_id", sa.String(36), nullable=False),
        sa.Column("purchase_item_id", sa.String(36), nullable=False),
        sa.Column("quantity", sa.Numeric(14, 3), nullable=False),
        sa.Column("unit_cost", sa.Numeric(12, 2), nullable=False),
        sa.Column("line_total", sa.Numeric(14, 2), nullable=False),
        *_timestamps(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["purchase_return_id"], ["purchase_returns.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["purchase_item_id"], ["purchase_items.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("quantity > 0", name="ck_purchase_return_items_quantity"),
    )
    _index("purchase_return_items", "institution_id")

    # ── Sales / issues ─────────────────────────────────────────────────────
    op.create_table(
        "sales",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("stock_location_id", sa.String(36), nullable=False),
        sa.Column("sale_number", sa.String(40), nullable=False),
        sa.Column("sale_date", sa.Date(), nullable=False),
        sa.Column("department", sa.String(150), nullable=True),
        sa.Column("total_amount", sa.Numeric(14, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'POSTED'")),
        sa.Column("remarks", sa.String(500), nullable=True),
        sa.Column("created_by", sa.String(128), nullable=True),
        *_timestamps(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["stock_location_id"], ["stock_locations.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("institution_id", "sale_number", name="uq_sales_scope_number"),
    )
    _index("sales", "institution_id")
    _index("sales", "stock_location_id")
    _index("sales", "sale_date")

    op.create_table(
        "sale_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("sale_id", sa.String(36), nullable=False),
        sa.Column("item_id", sa.String(36), nullable=False),
        sa.Column("batch_id", sa.String(36), nullable=False),
        sa.Column("quantity", sa.Numeric(14, 3), nullable=False),
        sa.Column("unit_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("gst_pct", sa.Numeric(6, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("line_total", sa.Numeric(14, 2), nullable=False),
        *_timestamps(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["sale_id"], ["sales.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["batch_id"], ["stock_batches.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("quantity > 0", name="ck_sale_items_quantity"),
    )
    _index("sale_items", "institution_id")
    _index("sale_items", "sale_id")

    op.create_table(
        "sales_returns",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("sale_id", sa.String(36), nullable=False),
        sa.Column("return_number", sa.String(40), nullable=False),
        sa.Column("return_date", sa.Date(), nullable=False),
        sa.Column("total_amount", sa.Numeric(14, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("remarks", sa.String(500), nullable=True),
        sa.Column("created_by", sa.String(128), nullable=True),
        *_timestamps(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["sale_id"], ["sales.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("institution_id", "return_number", name="uq_sales_returns_scope_number"),
    )
    _index("sales_returns", "institution_id")

    op.create_table(
        "sales_return_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("sales_return_id", sa.String(36), nullable=False),
        sa.Column("sale_item_id", sa.String(36), nullable=False),
        sa.Column("quantity", sa.Numeric(14, 3), nullable=False),
        sa.Column("unit_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("line_total", sa.Numeric(14, 2), nullable=False),
        *_timestamps(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["sales_return_id"], ["sales_returns.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["sale_item_id"], ["sale_items.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("quantity > 0", name="ck_sales_return_items_quantity"),
    )
    _index("sales_return_items", "institution_id")

    # ── Adjustments ────────────────────────────────────────────────────────
    op.create_table(
        "stock_adjustments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("stock_location_id", sa.String(36), nullable=False),
        sa.Column("adjustment_number", sa.String(40), nullable=False),
        sa.Column("adjustment_date", sa.Date(), nullable=False),
        sa.Column("adjustment_type", sa.String(30), nullable=False),
        sa.Column("reason", sa.String(200), nullable=True),
        sa.Column("remarks", sa.String(500), nullable=True),
        sa.Column("created_by", sa.String(128), nullable=True),
        *_timestamps(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["stock_location_id"], ["stock_locations.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("institution_id", "adjustment_number", name="uq_stock_adjustments_scope_number"),
        sa.CheckConstraint(
            "adjustment_type IN ('INCREASE', 'DECREASE', 'DAMAGED', 'EXPIRED', 'LOST', 'PHYSICAL_CORRECTION')",
            name="ck_stock_adjustments_type",
        ),
    )
    _index("stock_adjustments", "institution_id")

    op.create_table(
        "stock_adjustment_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("adjustment_id", sa.String(36), nullable=False),
        sa.Column("item_id", sa.String(36), nullable=False),
        sa.Column("batch_id", sa.String(36), nullable=False),
        sa.Column("system_qty", sa.Numeric(14, 3), nullable=False, server_default=sa.text("0")),
        sa.Column("counted_qty", sa.Numeric(14, 3), nullable=False),
        sa.Column("variance", sa.Numeric(14, 3), nullable=False),
        sa.Column("unit_cost", sa.Numeric(12, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("reason", sa.String(200), nullable=True),
        *_timestamps(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["adjustment_id"], ["stock_adjustments.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["batch_id"], ["stock_batches.id"], ondelete="RESTRICT"),
    )
    _index("stock_adjustment_items", "institution_id")

    # ── Material indents ───────────────────────────────────────────────────
    op.create_table(
        "material_indents",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("stock_location_id", sa.String(36), nullable=False),
        sa.Column("indent_number", sa.String(40), nullable=False),
        sa.Column("department", sa.String(150), nullable=False),
        sa.Column("requested_by", sa.String(128), nullable=True),
        sa.Column("required_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default=sa.text("'PENDING'")),
        sa.Column("approved_by", sa.String(128), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("remarks", sa.String(500), nullable=True),
        *_timestamps(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["stock_location_id"], ["stock_locations.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint("institution_id", "indent_number", name="uq_material_indents_scope_number"),
        sa.CheckConstraint(
            "status IN ('PENDING', 'APPROVED', 'REJECTED', 'ISSUED')",
            name="ck_material_indents_status",
        ),
    )
    _index("material_indents", "institution_id")
    _index("material_indents", "stock_location_id")

    op.create_table(
        "material_indent_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), nullable=False),
        sa.Column("indent_id", sa.String(36), nullable=False),
        sa.Column("item_id", sa.String(36), nullable=False),
        sa.Column("requested_qty", sa.Numeric(14, 3), nullable=False),
        sa.Column("available_qty", sa.Numeric(14, 3), nullable=False, server_default=sa.text("0")),
        sa.Column("approved_qty", sa.Numeric(14, 3), nullable=False, server_default=sa.text("0")),
        sa.Column("issued_qty", sa.Numeric(14, 3), nullable=False, server_default=sa.text("0")),
        sa.Column("remarks", sa.String(300), nullable=True),
        *_timestamps(),
        _tenant_fk(),
        sa.ForeignKeyConstraint(["indent_id"], ["material_indents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["item_id"], ["items.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("requested_qty > 0", name="ck_material_indent_items_requested"),
    )
    _index("material_indent_items", "institution_id")
    _index("material_indent_items", "indent_id")

    for table in _NEW_TABLES:
        _rls(table)


def downgrade() -> None:
    for table in reversed(_NEW_TABLES):
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE;")
