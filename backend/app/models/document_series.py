"""Numbered document series.

Every number a school hands to the outside world comes from here:
admission number, application number, fee receipt number, invoice number,
certificate number, transfer-certificate number, exam seat number.

Why a table and not a function
------------------------------
A school prints these on paper and cites them in correspondence. They must
be:

  * **gapless** within a series - a missing number means a missing receipt,
    and auditors ask about missing receipts;
  * **scoped** - a campus may run its own series, a fiscal year restarts it,
    a date may be part of the number (admissions reset each year);
  * **auditable** - the last issued value is a watermark, so a gap is provable
    rather than arguable.

Scope chain: institution -> campus -> fiscal year -> (optional) date.
The chain is stored as ``scope_chain`` so one row describes one series.

Gapless allocation
------------------
Allocation happens under a row lock (``SELECT ... FOR UPDATE``) inside the
caller's transaction, so two concurrent issuers can never take the same
value. The value is only committed with the caller's own write; a rolled-back
transaction returns the number to the pool, which keeps it gapless.
"""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    return uuid4().hex


class DocumentSeries(Base):
    """One numbering series: a key plus a scope, with its counter."""

    __tablename__ = "document_series"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    series_key: Mapped[str] = mapped_column(
        String(60),
        nullable=False,
        index=True,
        comment="What is being numbered, e.g. 'admission', 'fee_receipt', 'tc'.",
    )
    scope_chain: Mapped[str] = mapped_column(
        String(120),
        nullable=False,
        default="default",
        comment="Scope inside the tenant, e.g. 'campus:1|fy:2026-27'.",
    )
    prefix: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    suffix: Mapped[str] = mapped_column(String(20), nullable=False, default="")
    padding: Mapped[int] = mapped_column(
        Integer, nullable=False, default=6, comment="Zero padding width of the numeric part."
    )
    fiscal_key: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="",
        comment="Fiscal key the counter belongs to; a new key restarts the series.",
    )
    next_value: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, comment="Next value to hand out."
    )
    last_issued_value: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="Watermark of the last value handed out."
    )
    last_issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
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
        UniqueConstraint(
            "institution_id",
            "series_key",
            "scope_chain",
            "fiscal_key",
            name="uq_document_series_scope",
        ),
    )
