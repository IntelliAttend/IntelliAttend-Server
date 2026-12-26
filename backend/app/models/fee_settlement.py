"""Additive, insert-only inter-unit fee settlement ledger (never mutates fee_receipts)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class FeeReceiptAllocation(Base):
    __tablename__ = "fee_receipt_allocations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    receipt_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("fee_receipts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    collecting_institution_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("institutions.id", ondelete="RESTRICT"), nullable=False
    )
    beneficiary_institution_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("institutions.id", ondelete="RESTRICT"), nullable=False
    )
    student_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    student_institution_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    service_domain: Mapped[str] = mapped_column(String(32), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_fee_receipt_allocation_positive"),
        CheckConstraint(
            "service_domain IN ('tuition', 'hostel', 'transport', 'kitchen', 'stores', 'other')",
            name="ck_fee_receipt_allocation_domain",
        ),
    )


class OrgSettlementTransfer(Base):
    __tablename__ = "org_settlement_transfers"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    from_institution_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("institutions.id", ondelete="RESTRICT"), nullable=False
    )
    to_institution_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("institutions.id", ondelete="RESTRICT"), nullable=False
    )
    service_domain: Mapped[str] = mapped_column(String(32), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    transfer_date: Mapped[date] = mapped_column(Date, nullable=False)
    reference_no: Mapped[str | None] = mapped_column(String(128), nullable=True)
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    recorded_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_org_settlement_transfer_positive"),
        CheckConstraint(
            "from_institution_id <> to_institution_id",
            name="ck_org_settlement_transfer_distinct",
        ),
        CheckConstraint(
            "service_domain IN ('tuition', 'hostel', 'transport', 'kitchen', 'stores', 'other')",
            name="ck_org_settlement_transfer_domain",
        ),
    )
