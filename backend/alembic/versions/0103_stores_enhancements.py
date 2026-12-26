"""Stores enhancements: item pricing/barcode fields, document workflow fields.

Revision ID: qa0103_stores_enhancements
Revises: qa0102_stores_module
Create Date: 2026-12-10

Adds the extended item fields (barcode, pricing, min/max levels, GST,
opening stock), document workflow fields (invoice, department, admission,
return/refund, payment status), QC quantities on inward lines, and widens the
document status check with DRAFT. Every statement is idempotent so databases
that already ran the enhanced ``0102`` are unaffected.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0103_stores_enhancements"
down_revision = "qa0102_stores_module"
branch_labels = None
depends_on = None

ADDITIONS = (
    # store_items
    ("store_items", "barcode", "ADD COLUMN IF NOT EXISTS barcode VARCHAR(80)"),
    ("store_items", "subcategory", "ADD COLUMN IF NOT EXISTS subcategory VARCHAR(120)"),
    ("store_items", "description", "ADD COLUMN IF NOT EXISTS description TEXT"),
    ("store_items", "purchase_price", "ADD COLUMN IF NOT EXISTS purchase_price NUMERIC(14,4) NOT NULL DEFAULT 0"),
    ("store_items", "selling_price", "ADD COLUMN IF NOT EXISTS selling_price NUMERIC(14,4) NOT NULL DEFAULT 0"),
    ("store_items", "gst_rate", "ADD COLUMN IF NOT EXISTS gst_rate NUMERIC(8,4) NOT NULL DEFAULT 0"),
    ("store_items", "max_stock_level", "ADD COLUMN IF NOT EXISTS max_stock_level NUMERIC(16,4) NOT NULL DEFAULT 0"),
    ("store_items", "opening_stock", "ADD COLUMN IF NOT EXISTS opening_stock NUMERIC(16,4) NOT NULL DEFAULT 0"),
    ("store_items", "image_url", "ADD COLUMN IF NOT EXISTS image_url VARCHAR(500)"),
    # store_documents
    ("store_documents", "admission_no", "ADD COLUMN IF NOT EXISTS admission_no VARCHAR(40)"),
    ("store_documents", "invoice_no", "ADD COLUMN IF NOT EXISTS invoice_no VARCHAR(80)"),
    ("store_documents", "invoice_date", "ADD COLUMN IF NOT EXISTS invoice_date DATE"),
    ("store_documents", "department", "ADD COLUMN IF NOT EXISTS department VARCHAR(120)"),
    ("store_documents", "authorized_by", "ADD COLUMN IF NOT EXISTS authorized_by VARCHAR(128)"),
    ("store_documents", "payment_status", "ADD COLUMN IF NOT EXISTS payment_status VARCHAR(20) NOT NULL DEFAULT 'PAID'"),
    ("store_documents", "return_reason", "ADD COLUMN IF NOT EXISTS return_reason VARCHAR(500)"),
    ("store_documents", "refund_mode", "ADD COLUMN IF NOT EXISTS refund_mode VARCHAR(20)"),
    # store_document_items QC quantities
    ("store_document_items", "accepted_qty", "ADD COLUMN IF NOT EXISTS accepted_qty NUMERIC(16,4) NOT NULL DEFAULT 0"),
    ("store_document_items", "rejected_qty", "ADD COLUMN IF NOT EXISTS rejected_qty NUMERIC(16,4) NOT NULL DEFAULT 0"),
    ("store_document_items", "damaged_qty", "ADD COLUMN IF NOT EXISTS damaged_qty NUMERIC(16,4) NOT NULL DEFAULT 0"),
)


def upgrade() -> None:
    bind = op.get_bind()
    for table, _column, ddl in ADDITIONS:
        bind.execute(sa.text(f"ALTER TABLE {table} {ddl}"))
    bind.execute(
        sa.text(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_store_items_scope_barcode "
            "ON store_items (institution_id, barcode) WHERE barcode IS NOT NULL"
        )
    )
    bind.execute(
        sa.text(
            """
            ALTER TABLE store_documents
            DROP CONSTRAINT IF EXISTS ck_store_documents_status
            """
        )
    )
    bind.execute(
        sa.text(
            """
            ALTER TABLE store_documents
            ADD CONSTRAINT ck_store_documents_status
            CHECK (status IN ('DRAFT','PENDING','POSTED','CANCELLED'))
            """
        )
    )
    # Customers / tax-rate tables for databases created before they existed.
    from app.models.base import Base

    import app.models.stores  # noqa: F401

    for name in ("store_customers", "store_tax_rates"):
        table = Base.metadata.tables.get(name)
        if table is not None:
            table.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            """
            ALTER TABLE store_documents
            DROP CONSTRAINT IF EXISTS ck_store_documents_status
            """
        )
    )
    bind.execute(
        sa.text(
            """
            ALTER TABLE store_documents
            ADD CONSTRAINT ck_store_documents_status
            CHECK (status IN ('PENDING','POSTED','CANCELLED'))
            """
        )
    )
    bind.execute(sa.text("DROP INDEX IF EXISTS uq_store_items_scope_barcode"))
    for table, column, _ddl in reversed(ADDITIONS):
        bind.execute(sa.text(f"ALTER TABLE {table} DROP COLUMN IF EXISTS {column}"))
    bind.execute(sa.text("DROP TABLE IF EXISTS store_tax_rates"))
    bind.execute(sa.text("DROP TABLE IF EXISTS store_customers"))
