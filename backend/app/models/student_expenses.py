"""Student Expenses - deposits, cafeteria/hostel/mess charges, paybacks.

One wallet per student (``student_expense_accounts``) with an append-only
ledger (``student_expense_ledger``). Deposits credit the wallet, cafeteria /
hostel / mess expenses debit it, paybacks debit it back. Posted rows are
cancelled/reversed, never deleted. Every money movement also posts a balanced
voucher to the central Accounts ledger in the same transaction.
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


class ExpenseCategory(Base):
    __tablename__ = "expense_categories"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    is_refundable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        UniqueConstraint("institution_id", "kind", "code", name="uq_expense_categories_scope_code"),
        CheckConstraint("kind IN ('DEPOSIT','CAFETERIA','HOSTEL','MESS','PAYBACK','OTHER')", name="ck_expense_categories_kind"),
    )


class StudentExpenseAccount(Base):
    __tablename__ = "student_expense_accounts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    student_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    admission_no: Mapped[str | None] = mapped_column(String(40), nullable=True)
    student_name: Mapped[str] = mapped_column(String(150), nullable=False)
    balance: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=Decimal("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        UniqueConstraint("institution_id", "student_id", name="uq_student_expense_accounts_scope_student"),
    )


class StudentExpenseLedger(Base):
    """Append-only student wallet movements. amount is signed (+ deposit)."""

    __tablename__ = "student_expense_ledger"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    account_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("student_expense_accounts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    student_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    entry_type: Mapped[str] = mapped_column(String(20), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    balance_after: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    reference_type: Mapped[str] = mapped_column(String(40), nullable=False)
    reference_id: Mapped[str] = mapped_column(String(36), nullable=False)
    campus_id: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    remarks: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    __table_args__ = (
        Index("ix_student_expense_ledger_scope_student", "institution_id", "student_id", "occurred_at"),
        Index("ix_student_expense_ledger_scope_ref", "institution_id", "reference_id"),
        CheckConstraint("amount <> 0", name="ck_student_expense_ledger_amount"),
        CheckConstraint(
            "entry_type IN ('DEPOSIT','CAFETERIA','HOSTEL','MESS','PAYBACK','REVERSAL')",
            name="ck_student_expense_ledger_type",
        ),
    )


class StudentDeposit(Base):
    __tablename__ = "student_deposits"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    account_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("student_expense_accounts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    student_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    admission_no: Mapped[str | None] = mapped_column(String(40), nullable=True)
    student_name: Mapped[str] = mapped_column(String(150), nullable=False)
    department: Mapped[str | None] = mapped_column(String(120), nullable=True)
    course_class: Mapped[str | None] = mapped_column(String(120), nullable=True)
    category_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("expense_categories.id", ondelete="SET NULL"), nullable=True)
    category_code: Mapped[str] = mapped_column(String(40), nullable=False, default="OTHER")
    category_name: Mapped[str] = mapped_column(String(120), nullable=False, default="Other Deposit")
    deposit_type: Mapped[str] = mapped_column(String(20), nullable=False, default="REFUNDABLE")
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    payment_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    payment_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="CASH")
    transaction_reference: Mapped[str | None] = mapped_column(String(80), nullable=True)
    receipt_number: Mapped[str] = mapped_column(String(40), nullable=False)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    attachment_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="POSTED", index=True)
    voucher_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    cancelled_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        UniqueConstraint("institution_id", "receipt_number", name="uq_student_deposits_scope_receipt"),
        CheckConstraint("amount > 0", name="ck_student_deposits_amount"),
        CheckConstraint("deposit_type IN ('REFUNDABLE','NON_REFUNDABLE')", name="ck_student_deposits_type"),
        CheckConstraint("status IN ('POSTED','CANCELLED')", name="ck_student_deposits_status"),
        Index("ix_student_deposits_scope_student_date", "institution_id", "student_id", "payment_date"),
    )


class StudentExpenseTransaction(Base):
    __tablename__ = "student_expense_transactions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    account_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("student_expense_accounts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    student_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    admission_no: Mapped[str | None] = mapped_column(String(40), nullable=True)
    student_name: Mapped[str] = mapped_column(String(150), nullable=False)
    transaction_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    transaction_no: Mapped[str] = mapped_column(String(40), nullable=False)
    category_code: Mapped[str] = mapped_column(String(40), nullable=False, default="GENERAL")
    category_name: Mapped[str] = mapped_column(String(120), nullable=False, default="General")
    txn_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    payment_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="CASH")
    payment_status: Mapped[str] = mapped_column(String(20), nullable=False, default="PAID")
    reference_no: Mapped[str | None] = mapped_column(String(80), nullable=True)
    hostel_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("hostels.id", ondelete="SET NULL"), nullable=True, index=True)
    hostel_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    block_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    room_number: Mapped[str | None] = mapped_column(String(30), nullable=True)
    bed_number: Mapped[str | None] = mapped_column(String(30), nullable=True)
    department: Mapped[str | None] = mapped_column(String(120), nullable=True)
    narration: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="POSTED", index=True)
    voucher_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    cancelled_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        UniqueConstraint("institution_id", "transaction_no", name="uq_student_expense_txns_scope_no"),
        CheckConstraint("amount > 0", name="ck_student_expense_txns_amount"),
        CheckConstraint("transaction_type IN ('CAFETERIA','HOSTEL','MESS','OTHER')", name="ck_student_expense_txns_type"),
        CheckConstraint("status IN ('POSTED','CANCELLED')", name="ck_student_expense_txns_status"),
        Index("ix_student_expense_txns_scope_student_date", "institution_id", "student_id", "txn_date"),
        Index("ix_student_expense_txns_scope_type_date", "institution_id", "transaction_type", "txn_date"),
    )


class StudentExpenseItem(Base):
    __tablename__ = "student_expense_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    transaction_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("student_expense_transactions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    store_item_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    item_name: Mapped[str] = mapped_column(String(150), nullable=False)
    item_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    barcode: Mapped[str | None] = mapped_column(String(80), nullable=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False, default=Decimal("0"))
    discount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=Decimal("0"))
    tax: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=Decimal("0"))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=Decimal("0"))
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_student_expense_items_quantity"),
        CheckConstraint("unit_price >= 0", name="ck_student_expense_items_price"),
    )


class StudentPayback(Base):
    __tablename__ = "student_paybacks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    account_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("student_expense_accounts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    student_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    admission_no: Mapped[str | None] = mapped_column(String(40), nullable=True)
    student_name: Mapped[str] = mapped_column(String(150), nullable=False)
    refund_no: Mapped[str] = mapped_column(String(40), nullable=False)
    refund_category: Mapped[str] = mapped_column(String(120), nullable=False)
    original_deposit_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("student_deposits.id", ondelete="SET NULL"), nullable=True, index=True
    )
    original_reference: Mapped[str | None] = mapped_column(String(80), nullable=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    refund_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    payment_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="CASH")
    bank_reference: Mapped[str | None] = mapped_column(String(80), nullable=True)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    approval_status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING", index=True)
    refund_status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING", index=True)
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    voucher_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        UniqueConstraint("institution_id", "refund_no", name="uq_student_paybacks_scope_no"),
        CheckConstraint("amount > 0", name="ck_student_paybacks_amount"),
        CheckConstraint("approval_status IN ('PENDING','APPROVED','REJECTED')", name="ck_student_paybacks_approval"),
        CheckConstraint("refund_status IN ('PENDING','PAID','REJECTED')", name="ck_student_paybacks_status"),
        Index("ix_student_paybacks_scope_student_date", "institution_id", "student_id", "refund_date"),
    )


class MessAttendance(Base):
    __tablename__ = "mess_attendance"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    student_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    student_institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    admission_no: Mapped[str | None] = mapped_column(String(40), nullable=True)
    student_name: Mapped[str] = mapped_column(String(150), nullable=False)
    hostel_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("hostels.id", ondelete="SET NULL"), nullable=True, index=True)
    hostel_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    meal_session: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    attendance_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PRESENT", index=True)
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="MANUAL")
    device_ref: Mapped[str | None] = mapped_column(String(120), nullable=True)
    marked_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    remarks: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        UniqueConstraint(
            "institution_id", "student_id", "attendance_date", "meal_session",
            name="uq_mess_attendance_scope_student_date_session",
        ),
        CheckConstraint("status IN ('PRESENT','ABSENT')", name="ck_mess_attendance_status"),
        CheckConstraint("source IN ('MANUAL','QR','BARCODE','RFID')", name="ck_mess_attendance_source"),
    )


class StudentExpensesAuditEvent(Base):
    __tablename__ = "student_expenses_audit_events"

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
    "ExpenseCategory",
    "MessAttendance",
    "StudentDeposit",
    "StudentExpenseAccount",
    "StudentExpenseItem",
    "StudentExpenseLedger",
    "StudentExpenseTransaction",
    "StudentExpensesAuditEvent",
    "StudentPayback",
]
