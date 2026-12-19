"""Stores - inventory, purchases, sales, transfers and adjustments.

One unified document table (``store_documents`` + ``store_document_items``)
covers every store document type: purchase, purchase return, sale, sale
return, branch outward, branch inward (GRN) and stock adjustment. Stock is
append-only:

  store_stock_ledger    one immutable row per batch movement (signed qty)
  store_stock_balances  materialised quantity/cost per (location, item, batch)
  store_stock_batches   the physical batch a movement belongs to

Balances are never trusted on their own: every write updates the balance and
appends the ledger row inside the same transaction. Document status lifecycle:
DRAFT -> PENDING (outward / returns awaiting approval, inward awaiting QC)
-> POSTED -> CANCELLED (reversed, never deleted).
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    return str(uuid4())


def _utcnow() -> datetime:
    return datetime.now(UTC)


class ItemCategory(Base):
    __tablename__ = "item_categories"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(30), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (UniqueConstraint("institution_id", "code", name="uq_item_categories_scope_code"),)


class StoreItem(Base):
    __tablename__ = "store_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("item_categories.id", ondelete="SET NULL"), nullable=True, index=True
    )
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    barcode: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    subcategory: Mapped[str | None] = mapped_column(String(120), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    unit_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("units.id", ondelete="SET NULL"), nullable=True)
    purchase_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False, default=Decimal("0"))
    selling_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False, default=Decimal("0"))
    gst_rate: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False, default=Decimal("0"))
    reorder_level: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False, default=Decimal("0"))
    max_stock_level: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False, default=Decimal("0"))
    opening_stock: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False, default=Decimal("0"))
    image_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        UniqueConstraint("institution_id", "code", name="uq_store_items_scope_code"),
        UniqueConstraint("institution_id", "barcode", name="uq_store_items_scope_barcode"),
        CheckConstraint("reorder_level >= 0", name="ck_store_items_reorder"),
        CheckConstraint("max_stock_level >= 0", name="ck_store_items_max_level"),
        CheckConstraint("gst_rate >= 0", name="ck_store_items_gst"),
    )


class StoreCustomer(Base):
    __tablename__ = "store_customers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="PUBLIC")
    admission_no: Mapped[str | None] = mapped_column(String(40), nullable=True)
    student_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    phone: Mapped[str | None] = mapped_column(String(30), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)


class StoreTaxRate(Base):
    __tablename__ = "store_tax_rates"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    rate: Mapped[Decimal] = mapped_column(Numeric(8, 4), nullable=False, default=Decimal("0"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        UniqueConstraint("institution_id", "name", name="uq_store_tax_rates_scope_name"),
        CheckConstraint("rate >= 0", name="ck_store_tax_rates_rate"),
    )


class StockBatch(Base):
    __tablename__ = "store_stock_batches"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    location_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    item_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("store_items.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    batch_no: Mapped[str] = mapped_column(String(60), nullable=False, default="DEFAULT")
    expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        UniqueConstraint("institution_id", "location_id", "item_id", "batch_no", name="uq_store_batches_scope_number"),
    )


class StockBalance(Base):
    __tablename__ = "store_stock_balances"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    location_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    item_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("store_items.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    batch_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("store_stock_batches.id", ondelete="RESTRICT"), nullable=False
    )
    quantity: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False, default=Decimal("0"))
    average_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False, default=Decimal("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        UniqueConstraint("institution_id", "location_id", "item_id", "batch_id", name="uq_store_balances_scope_item_batch"),
        CheckConstraint("quantity >= 0", name="ck_store_balances_quantity"),
    )


class StockLedger(Base):
    """Append-only store stock movement. Positive quantity is a receipt."""

    __tablename__ = "store_stock_ledger"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    location_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    item_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("store_items.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    batch_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("store_stock_batches.id", ondelete="RESTRICT"), nullable=False
    )
    campus_id: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    movement_type: Mapped[str] = mapped_column(String(30), nullable=False)
    reference_type: Mapped[str] = mapped_column(String(40), nullable=False)
    reference_id: Mapped[str] = mapped_column(String(36), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False, default=Decimal("0"))
    balance_after: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    remarks: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    __table_args__ = (
        Index("ix_store_ledger_scope_item", "institution_id", "location_id", "item_id"),
        Index("ix_store_ledger_scope_ref", "institution_id", "reference_id"),
        Index("ix_store_ledger_occurred", "institution_id", "occurred_at"),
        CheckConstraint("quantity <> 0", name="ck_store_ledger_quantity"),
        CheckConstraint("balance_after >= 0", name="ck_store_ledger_balance"),
    )


class StoreDocument(Base):
    __tablename__ = "store_documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    campus_id: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    document_type: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    document_no: Mapped[str] = mapped_column(String(40), nullable=False)
    document_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="POSTED", index=True)
    party_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    party_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    party_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    admission_no: Mapped[str | None] = mapped_column(String(40), nullable=True)
    location_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    to_location_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=True
    )
    source_document_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    reference_no: Mapped[str | None] = mapped_column(String(80), nullable=True)
    invoice_no: Mapped[str | None] = mapped_column(String(80), nullable=True)
    invoice_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    department: Mapped[str | None] = mapped_column(String(120), nullable=True)
    authorized_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    payment_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="CASH")
    payment_status: Mapped[str] = mapped_column(String(20), nullable=False, default="PAID")
    bank_account_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    adjustment_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    return_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    refund_mode: Mapped[str | None] = mapped_column(String(20), nullable=True)
    total_quantity: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False, default=Decimal("0"))
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=Decimal("0"))
    narration: Mapped[str | None] = mapped_column(Text, nullable=True)
    voucher_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    fee_receipt_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    posted_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    cancelled_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        UniqueConstraint("institution_id", "document_no", name="uq_store_documents_scope_no"),
        CheckConstraint(
            "document_type IN ('PURCHASE','PURCHASE_RETURN','SALE','SALE_RETURN',"
            "'OUTWARD','INWARD','ADJUSTMENT')",
            name="ck_store_documents_type",
        ),
        CheckConstraint("status IN ('DRAFT','PENDING','POSTED','CANCELLED')", name="ck_store_documents_status"),
        CheckConstraint("total_amount >= 0", name="ck_store_documents_amount"),
        Index("ix_store_documents_scope_type_date", "institution_id", "document_type", "document_date"),
        Index("ix_store_documents_scope_campus", "institution_id", "campus_id"),
        Index("ix_store_documents_scope_source", "institution_id", "source_document_id"),
    )


class StoreDocumentItem(Base):
    __tablename__ = "store_document_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("store_documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    item_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("store_items.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    batch_no: Mapped[str] = mapped_column(String(60), nullable=False, default="DEFAULT")
    expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False)
    accepted_qty: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False, default=Decimal("0"))
    rejected_qty: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False, default=Decimal("0"))
    damaged_qty: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False, default=Decimal("0"))
    rate: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False, default=Decimal("0"))
    discount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=Decimal("0"))
    tax: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=Decimal("0"))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=Decimal("0"))
    remarks: Mapped[str | None] = mapped_column(String(500), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_store_document_items_quantity"),
        CheckConstraint("rate >= 0", name="ck_store_document_items_rate"),
        CheckConstraint("accepted_qty >= 0 AND rejected_qty >= 0 AND damaged_qty >= 0", name="ck_store_document_items_qc"),
    )


class StoresAuditEvent(Base):
    __tablename__ = "stores_audit_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    entity_type: Mapped[str] = mapped_column(String(50), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(60), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    before_state: Mapped[str | None] = mapped_column(Text, nullable=True)
    after_state: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


__all__ = [
    "ItemCategory",
    "StockBalance",
    "StockBatch",
    "StockLedger",
    "StoreCustomer",
    "StoreDocument",
    "StoreDocumentItem",
    "StoreItem",
    "StoreTaxRate",
    "StoresAuditEvent",
]
