"""Accounts Management domain.

A single double-entry ledger is the source of truth for all money movement.
Vouchers post balanced lines to ``ledger_entries``. Cheque and approval
histories are append-only. Balances are derived, never stored as mutable totals.
"""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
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
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

Money = Numeric(18, 2)


def _new_id() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(UTC)


class AccountsSettings(Base):
    __tablename__ = "accounts_settings"

    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    financial_year_start_month: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    base_currency: Mapped[str] = mapped_column(String(10), nullable=False, default="INR")
    dual_approval_ceiling: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0"))
    default_cash_account_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    default_bank_account_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    voucher_number_format: Mapped[str] = mapped_column(
        String(80), nullable=False, default="{PREFIX}-{SEQ:5}"
    )
    voucher_number_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="AUTO")
    payment_modes: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
        default=lambda: [
            "CASH", "BANK_TRANSFER", "CHEQUE", "UPI", "NEFT", "RTGS", "OTHER",
        ],
    )
    payment_parties: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
        default=list,
        server_default="[]",
    )
    allow_past_dates: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    past_date_limit_days: Mapped[int] = mapped_column(Integer, nullable=False, default=365)
    # ── voucher entry rules (migration 0109) ──────────────────────────────
    voucher_prefixes: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
        server_default='{"PAYMENT": "PV", "RECEIPT": "RV", "CONTRA": "CV", "JOURNAL": "JV", "DEBIT_NOTE": "DN", "CREDIT_NOTE": "CN"}',
        default=lambda: {
            "PAYMENT": "PV", "RECEIPT": "RV", "CONTRA": "CV", "JOURNAL": "JV",
            "DEBIT_NOTE": "DN", "CREDIT_NOTE": "CN",
        },
    )
    voucher_sequence_start: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    allow_manual_override: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    allow_future_dates: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    period_lock_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    payment_mode_defs: Mapped[list | None] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=True
    )
    negative_balance_action: Mapped[str] = mapped_column(
        String(20), nullable=False, default="ALLOW", server_default="ALLOW"
    )
    duplicate_reference_behavior: Mapped[str] = mapped_column(
        String(20), nullable=False, default="OFF", server_default="OFF"
    )
    require_reference_no: Mapped[str] = mapped_column(
        String(20), nullable=False, default="OFF", server_default="OFF"
    )
    require_narration: Mapped[str] = mapped_column(
        String(20), nullable=False, default="OFF", server_default="OFF"
    )
    require_attachment: Mapped[str] = mapped_column(
        String(20), nullable=False, default="OFF", server_default="OFF"
    )
    print_voucher_after_save: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    restrict_heads_to_admins: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    cheque_return_reasons: Mapped[list[str]] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"),
        nullable=False,
        default=lambda: [
            "Insufficient Funds",
            "Account Closed",
            "Payment Stopped",
            "Signature Mismatch",
            "Invalid Cheque",
            "Stale Cheque",
            "Refer to Drawer",
            "Other",
        ],
    )
    updated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_now, onupdate=_now
    )

    __table_args__ = (
        CheckConstraint(
            "financial_year_start_month BETWEEN 1 AND 12", name="ck_accounts_settings_fy_month"
        ),
        CheckConstraint(
            "voucher_sequence_start >= 1", name="ck_accounts_settings_seq_start"
        ),
        CheckConstraint(
            "negative_balance_action IN ('ALLOW', 'WARN', 'BLOCK')",
            name="ck_accounts_settings_negative_balance",
        ),
        CheckConstraint(
            "duplicate_reference_behavior IN ('OFF', 'WARN', 'BLOCK')",
            name="ck_accounts_settings_duplicate_reference",
        ),
        CheckConstraint(
            "require_reference_no IN ('OFF', 'ALL', 'NON_CASH')",
            name="ck_accounts_settings_require_reference",
        ),
        CheckConstraint(
            "require_narration IN ('OFF', 'ALL', 'NON_CASH')",
            name="ck_accounts_settings_require_narration",
        ),
        CheckConstraint(
            "require_attachment IN ('OFF', 'ALL', 'NON_CASH')",
            name="ck_accounts_settings_require_attachment",
        ),
    )


class FinancialYear(Base):
    __tablename__ = "financial_years"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    ends_on: Mapped[date] = mapped_column(Date, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)

    __table_args__ = (
        UniqueConstraint("institution_id", "code", name="uq_financial_years_scope_code"),
        CheckConstraint("ends_on > starts_on", name="ck_financial_years_range"),
    )


class VoucherSequence(Base):
    __tablename__ = "voucher_sequences"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    financial_year_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    voucher_type: Mapped[str] = mapped_column(String(30), nullable=False)
    prefix: Mapped[str] = mapped_column(String(20), nullable=False)
    last_number: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_now, onupdate=_now
    )

    __table_args__ = (
        UniqueConstraint(
            "institution_id", "financial_year_id", "voucher_type",
            name="uq_voucher_sequences_scope_type",
        ),
    )


class AccountHead(Base):
    __tablename__ = "account_heads"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    category: Mapped[str] = mapped_column(String(20), nullable=False)
    parent_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("account_heads.id", ondelete="RESTRICT"), nullable=True
    )
    nature: Mapped[str] = mapped_column(String(10), nullable=False, default="DEBIT")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_now, onupdate=_now
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "code", name="uq_account_heads_scope_code"),
        CheckConstraint(
            "category IN ('ASSET','LIABILITY','INCOME','EXPENSE','CAPITAL')",
            name="ck_account_heads_category",
        ),
        CheckConstraint("nature IN ('DEBIT','CREDIT')", name="ck_account_heads_nature"),
    )


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    head_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("account_heads.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    account_type: Mapped[str] = mapped_column(String(20), nullable=False, default="GENERAL")
    bank_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    bank_account_number: Mapped[str | None] = mapped_column(String(60), nullable=True)
    branch: Mapped[str | None] = mapped_column(String(100), nullable=True)
    ifsc: Mapped[str | None] = mapped_column(String(30), nullable=True)
    opening_balance: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0"))
    opening_nature: Mapped[str] = mapped_column(String(10), nullable=False, default="DEBIT")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_now, onupdate=_now
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "code", name="uq_accounts_scope_code"),
        CheckConstraint(
            "account_type IN ('CASH','BANK','RECEIVABLE','PAYABLE','GENERAL')",
            name="ck_accounts_type",
        ),
        CheckConstraint("opening_nature IN ('DEBIT','CREDIT')", name="ck_accounts_opening_nature"),
        Index("ix_accounts_scope_head", "institution_id", "head_id"),
    )


class AccountOpening(Base):
    __tablename__ = "account_openings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    account_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    financial_year_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    campus_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    amount: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0"))
    nature: Mapped[str] = mapped_column(String(10), nullable=False, default="DEBIT")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)

    __table_args__ = (CheckConstraint("nature IN ('DEBIT','CREDIT')", name="ck_account_openings_nature"),)


class Voucher(Base):
    __tablename__ = "vouchers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    financial_year_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    voucher_no: Mapped[str] = mapped_column(String(60), nullable=False)
    voucher_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    voucher_type: Mapped[str] = mapped_column(String(30), nullable=False)
    source_domain: Mapped[str] = mapped_column(String(30), nullable=False, default="ACCOUNTS")
    campus_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    payment_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="CASH")
    reference_no: Mapped[str | None] = mapped_column(String(100), nullable=True)
    party_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    payee_type_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("payee_types.id", ondelete="SET NULL"), nullable=True, index=True
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    total_debit: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0"))
    total_credit: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0"))
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT", index=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    posted_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    cancelled_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_now, onupdate=_now
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "voucher_no", name="uq_vouchers_scope_number"),
        CheckConstraint(
            "voucher_type IN ('PAYMENT','RECEIPT','CONTRA','JOURNAL','DEBIT_NOTE','CREDIT_NOTE')",
            name="ck_vouchers_type",
        ),
        CheckConstraint(
            "status IN ('DRAFT','PENDING_APPROVAL','APPROVED','POSTED','CANCELLED')",
            name="ck_vouchers_status",
        ),
        Index("ix_vouchers_scope_date_type", "institution_id", "voucher_date", "voucher_type"),
        Index(
            "uq_vouchers_scope_idempotency",
            "institution_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
            sqlite_where=text("idempotency_key IS NOT NULL"),
        ),
        Index(
            "ix_vouchers_scope_party_date", "institution_id", "party_name", "voucher_date"
        ),
    )


class VoucherLine(Base):
    __tablename__ = "voucher_lines"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    voucher_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("vouchers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    account_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False
    )
    head_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("account_heads.id", ondelete="RESTRICT"), nullable=False
    )
    debit: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0"))
    credit: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0"))
    narration: Mapped[str | None] = mapped_column(Text, nullable=True)
    line_order: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    __table_args__ = (
        CheckConstraint("debit >= 0 AND credit >= 0", name="ck_voucher_lines_non_negative"),
        CheckConstraint("NOT (debit > 0 AND credit > 0)", name="ck_voucher_lines_one_side"),
    )


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    voucher_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("vouchers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    account_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    head_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("account_heads.id", ondelete="RESTRICT"), nullable=False
    )
    entry_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    value_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    debit: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0"))
    credit: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0"))
    balance_after: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0"))
    source_domain: Mapped[str] = mapped_column(String(30), nullable=False, default="ACCOUNTS")
    reference_no: Mapped[str | None] = mapped_column(String(100), nullable=True)
    narration: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reversal_of: Mapped[str | None] = mapped_column(String(36), nullable=True)
    posted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)

    __table_args__ = (
        CheckConstraint("debit >= 0 AND credit >= 0", name="ck_ledger_entries_non_negative"),
        CheckConstraint("NOT (debit > 0 AND credit > 0)", name="ck_ledger_entries_one_side"),
        Index("ix_ledger_scope_account_date", "institution_id", "account_id", "entry_date"),
    )


class Vehicle(Base):
    __tablename__ = "vehicles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    vehicle_number: Mapped[str] = mapped_column(String(40), nullable=False)
    vehicle_name: Mapped[str] = mapped_column(String(150), nullable=False)
    vehicle_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    fuel_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    driver_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)

    __table_args__ = (
        UniqueConstraint("institution_id", "vehicle_number", name="uq_vehicles_scope_number"),
    )


class VehicleExpense(Base):
    __tablename__ = "vehicle_expenses"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    vehicle_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("vehicles.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    expense_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    driver_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    category: Mapped[str] = mapped_column(String(30), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Money, nullable=False)
    payment_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="CASH")
    receipt_artifact_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING", index=True)
    voucher_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)

    __table_args__ = (
        CheckConstraint(
            "category IN ('FUEL','MAINTENANCE','REPAIRS','INSURANCE','VEHICLE_TAX','OTHER')",
            name="ck_vehicle_expenses_category",
        ),
        Index("ix_vehicle_expenses_scope_voucher", "institution_id", "voucher_id"),
        Index(
            "ix_vehicle_expenses_scope_vehicle_date",
            "institution_id",
            "vehicle_id",
            "expense_date",
        ),
    )


class FuelEntry(Base):
    __tablename__ = "fuel_entries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    entry_no: Mapped[str] = mapped_column(String(60), nullable=False)
    entry_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    party_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    debit_account_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    credit_account_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    cash_account_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    vehicle_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("vehicles.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    fuel_type: Mapped[str] = mapped_column(String(30), nullable=False)
    fuel_station: Mapped[str] = mapped_column(String(150), nullable=False)
    quantity_litres: Mapped[Decimal] = mapped_column(Money, nullable=False)
    rate_per_litre: Mapped[Decimal] = mapped_column(Money, nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Money, nullable=False)
    odometer_reading: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    previous_reading: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    current_reading: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    driver_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    payment_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="CASH")
    bill_artifact_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING", index=True)
    voucher_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)
    updated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancellation_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)

    __table_args__ = (
        UniqueConstraint("institution_id", "entry_no", name="uq_fuel_entries_scope_no"),
        CheckConstraint("quantity_litres > 0 AND rate_per_litre >= 0", name="ck_fuel_positive"),
        Index("ix_fuel_scope_vehicle_date", "institution_id", "vehicle_id", "entry_date"),
        Index("ix_fuel_scope_voucher", "institution_id", "voucher_id"),
        Index("ix_fuel_scope_party_date", "institution_id", "party_name", "entry_date"),
    )


class FuelMaster(Base):
    """Configurable fuel lookup values (type, station, category).

    Payment modes stay in ``accounts_settings.payment_modes`` and rates are
    derived from posted fuel entries - one source per kind, no duplicates.
    """

    __tablename__ = "fuel_masters"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    value: Mapped[str] = mapped_column(String(120), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_now, onupdate=_now
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "kind", "value", name="uq_fuel_masters_scope_value"),
        CheckConstraint(
            "kind IN ('TYPE','STATION','CATEGORY')", name="ck_fuel_masters_kind"
        ),
        Index("ix_fuel_masters_scope_kind", "institution_id", "kind"),
    )


class PayeeType(Base):
    """Admin-managed "Payee Type" categories for Voucher Entry.

    The category (Teacher, Vendor, ...) is a tenant-scoped master; the
    recipient name stays on ``vouchers.party_name``. Rows are soft-deleted so
    historical vouchers keep resolving their category.
    """

    __tablename__ = "payee_types"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    description: Mapped[str | None] = mapped_column(String(300), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    display_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_now, onupdate=_now
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index(
            "uq_payee_types_scope_code",
            "institution_id",
            "code",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
            sqlite_where=text("deleted_at IS NULL"),
        ),
        Index(
            "uq_payee_types_scope_name",
            "institution_id",
            "name",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
            sqlite_where=text("deleted_at IS NULL"),
        ),
        Index("ix_payee_types_scope_order", "institution_id", "display_order"),
    )


class Cheque(Base):
    __tablename__ = "cheques"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    cheque_no: Mapped[str] = mapped_column(String(60), nullable=False)
    bank_name: Mapped[str] = mapped_column(String(150), nullable=False)
    account_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    account_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    cheque_date: Mapped[date] = mapped_column(Date, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Money, nullable=False)
    party_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="TO_BE_CLEARED", index=True)
    deposit_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    clearance_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    transaction_reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    reconciliation_details: Mapped[str | None] = mapped_column(Text, nullable=True)
    voucher_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # ── To Be Cleared Cheques ───────────────────────────────────────
    firm_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("fee_firms.id", ondelete="SET NULL"), nullable=True, index=True
    )
    student_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    fee_receipt_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("fee_receipts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    acknowledgement_number: Mapped[str | None] = mapped_column(String(60), nullable=True)
    acknowledgement_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    narration: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_for_clearance_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    expected_clearance_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    returned_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    return_reason: Mapped[str | None] = mapped_column(String(80), nullable=True)
    return_remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_now, onupdate=_now
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "cheque_no", name="uq_cheques_scope_no"),
        CheckConstraint(
            "status IN ('RECEIVED','PENDING_CLEARANCE','TO_BE_CLEARED','SENT_FOR_CLEARANCE',"
            "'CLEARED','BOUNCED','CANCELLED','ON_HOLD')",
            name="ck_cheques_status",
        ),
        Index("ix_cheques_scope_status_date", "institution_id", "status", "cheque_date"),
        Index("ix_cheques_scope_firm", "institution_id", "firm_id"),
        Index("ix_cheques_scope_receipt", "institution_id", "fee_receipt_id"),
    )


class ChequeEvent(Base):
    __tablename__ = "cheque_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    cheque_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("cheques.id", ondelete="CASCADE"), nullable=False, index=True
    )
    from_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    to_status: Mapped[str] = mapped_column(String(30), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    submission_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    return_reason: Mapped[str | None] = mapped_column(String(80), nullable=True)
    receipt_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)


class AccountsAuditEvent(Base):
    __tablename__ = "accounts_audit_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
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
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)


class AccountsNotificationSetting(Base):
    __tablename__ = "accounts_notification_settings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_key: Mapped[str] = mapped_column(String(60), nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    recipients: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    template: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_now, onupdate=_now
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "event_key", name="uq_accounts_notification_scope_event"),
    )


class AccountsNotificationHistory(Base):
    __tablename__ = "accounts_notification_history"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_key: Mapped[str] = mapped_column(String(60), nullable=False)
    recipient: Mapped[str] = mapped_column(String(255), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(50), nullable=True)
    entity_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_now)
