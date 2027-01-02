"""Fees - what a student owes, what they paid, and what is left.

The catalogue is two levels, matching how a school actually thinks about
money:

  fee_firms   a billing family   - Tuition, Transport, Hostel, Books
  fee_heads   a component        - "Term 1 tuition", "Bus pass Q1"

A structure is a template of (head, amount) for a programme or campus. When a
student is admitted, the structure is applied to them and becomes an
**agreement**: a per-student snapshot of what was agreed, which is what the
ledger reads from.

  fee_structures + fee_structure_lines   the template
  fee_agreements  + fee_agreement_lines  the agreed amounts per student

Payments and corrections sit on top:

  fee_receipts     money in
  fee_adjustments  credits and debits that are not payments (waivers, legacy corrections)
  fee_refunds      money out, always through a workflow

Dues are always: **agreed - paid - adjustments**. There is no stored "due"
column, because a stored due goes stale the moment a receipt lands. The
ledger computes it, so it is always right.

The agreement is a snapshot on purpose. If a school changes a fee structure
mid-term, the students already admitted keep the amounts they were shown.
"""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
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


def _uuid() -> str:
    return uuid4().hex


class FeeFirm(Base):
    """A billing family - Tuition, Transport, Hostel."""

    __tablename__ = "fee_firms"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "code", name="uq_fee_firms_tenant_code"),
    )


class FeeHead(Base):
    """A component of a firm - one line on a fee bill."""

    __tablename__ = "fee_heads"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    firm_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("fee_firms.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    recurrence: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="once",
        comment="once | term | month | year - how often this head recurs.",
    )
    beneficiary_institution_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("institutions.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    service_domain: Mapped[str | None] = mapped_column(String(32), nullable=True)
    is_mandatory: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "code", name="uq_fee_heads_tenant_code"),
        CheckConstraint(
            "service_domain IS NULL OR service_domain IN "
            "('tuition', 'hostel', 'transport', 'kitchen', 'stores', 'other')",
            name="ck_fee_heads_service_domain",
        ),
    )


class FeeStructure(Base):
    """A reusable template of (head, amount) for a programme or campus."""

    __tablename__ = "fee_structures"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    code: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    programme_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("programs.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    campus_id: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    # Institution-defined class level (Nursery, Grade 1, ...); null = all levels.
    class_level: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    # Fee schedule variant within a campus (e.g. CBSE vs A/C); null = all variants.
    variant: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    # Null = institution-wide; otherwise only admissions with this service
    # (DayScholar, Residential, Transport…) may use this structure.
    service: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    academic_year: Mapped[str | None] = mapped_column(
        String(7), nullable=True, index=True, comment="e.g. 2026-27"
    )
    # C4: a revision closes the old version and opens a new one. Agreements
    # keep their snapshot, so historical amounts never change.
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    superseded_by_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["institution_id", "campus_id"],
            ["campuses.institution_id", "campuses.id"],
            name="fk_fee_structures_campus",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "institution_id", "code", "version",
            name="uq_fee_structures_tenant_code_version",
        ),
    )


class FeeStructureLine(Base):
    """One (head, amount) line of a structure template."""

    __tablename__ = "fee_structure_lines"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    structure_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("fee_structures.id", ondelete="CASCADE"), nullable=False, index=True
    )
    head_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("fee_heads.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=0)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint(
            "structure_id", "head_id", name="uq_fee_structure_lines_structure_head"
        ),
    )


class FeeAgreement(Base):
    """What a student was agreed to pay. The snapshot the ledger reads from."""

    __tablename__ = "fee_agreements"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    student_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    structure_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("fee_structures.id", ondelete="SET NULL"), nullable=True, index=True
    )
    admission_id: Mapped[str | None] = mapped_column(
        String(40), nullable=True, index=True, comment="The admission that produced this agreement."
    )
    academic_year: Mapped[str | None] = mapped_column(String(7), nullable=True, index=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="active", index=True, comment="active | superseded"
    )
    agreed_total: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=0)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    agreed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    agreed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class FeeAgreementLine(Base):
    """One head's agreed amount for one student."""

    __tablename__ = "fee_agreement_lines"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    agreement_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("fee_agreements.id", ondelete="CASCADE"), nullable=False, index=True
    )
    head_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("fee_heads.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    agreed_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=0)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class FeeReceipt(Base):
    """Money in.

    ``head_id`` is optional. A receipt allocated to a head reduces that
    head's due; an unallocated receipt reduces the student's total due.
    """

    __tablename__ = "fee_receipts"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    student_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    agreement_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("fee_agreements.id", ondelete="SET NULL"), nullable=True, index=True
    )
    head_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("fee_heads.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    number: Mapped[str] = mapped_column(
        String(40), nullable=False, index=True, comment="Receipt number from the document series."
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    mode: Mapped[str] = mapped_column(
        String(20), nullable=False, default="cash", comment="cash | cheque | online | transfer"
    )
    reference: Mapped[str | None] = mapped_column(
        String(80), nullable=True, comment="Cheque or transaction reference."
    )
    received_from: Mapped[str | None] = mapped_column(String(150), nullable=True)
    received_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC), index=True
    )
    period_label: Mapped[str | None] = mapped_column(
        String(40), nullable=True, index=True, comment="e.g. '2026-27 Term 1'."
    )
    # C1/C2/C6: a receipt belongs to one academic year and one campus.
    academic_year: Mapped[str | None] = mapped_column(String(7), nullable=True, index=True)
    campus_id: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["institution_id", "campus_id"],
            ["campuses.institution_id", "campuses.id"],
            name="fk_fee_receipts_campus",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("institution_id", "number", name="uq_fee_receipts_institution_number"),
    )


class FeeAdjustment(Base):
    """A credit or debit that is not a payment.

    Waivers and legacy corrections live here. ``kind`` is ``credit`` (reduces
    what the student owes) or ``debit`` (increases it).
    """

    __tablename__ = "fee_adjustments"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    student_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    agreement_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("fee_agreements.id", ondelete="SET NULL"), nullable=True, index=True
    )
    head_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("fee_heads.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="credit")
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=0)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    academic_year: Mapped[str | None] = mapped_column(String(7), nullable=True, index=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC), index=True
    )


class FeeInstalment(Base):
    """A dated instalment of an agreed fee.

    recurrence on fee_heads drives how many instalments a head produces.
    The amount is a timeline view of the agreement, not a second source of
    truth - dues are still computed from agreement/receipt/adjustment.
    """

    __tablename__ = "fee_instalments"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    agreement_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("fee_agreements.id", ondelete="CASCADE"), nullable=False, index=True
    )
    head_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("fee_heads.id", ondelete="RESTRICT"), nullable=True
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=0)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint("agreement_id", "head_id", "sequence", name="uq_fee_instalments"),
    )


class FeeRefund(Base):
    """Money out. Always through a workflow - never a direct write."""

    __tablename__ = "fee_refunds"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    student_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    agreement_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("fee_agreements.id", ondelete="SET NULL"), nullable=True, index=True
    )
    receipt_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("fee_receipts.id", ondelete="SET NULL"), nullable=True, index=True
    )
    head_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("fee_heads.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False, default="INR")
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="requested", index=True
    )
    workflow_code: Mapped[str] = mapped_column(
        String(80), nullable=False, default="fee.refund", index=True
    )
    workflow_instance_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("workflow_instances.id", ondelete="SET NULL"), nullable=True, index=True
    )
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    requested_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC), index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
