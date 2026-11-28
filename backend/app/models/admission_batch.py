"""Admission batch — the stable intake cohort for a program.

A section belongs to a batch; an exam series declares which batches are
eligible. This replaces the old "batch year decides semester" assumption:
a student's current term is resolved from term/offerings, not from the year
in their roll number.
"""

from datetime import UTC, date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

BATCH_SOURCES = ("configured", "observed", "imported")


class AdmissionBatch(Base):
    __tablename__ = "admission_batches"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    code: Mapped[str] = mapped_column(String(30), nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    admission_year: Mapped[int] = mapped_column(Integer, nullable=False)
    program_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("programs.id", ondelete="SET NULL"), nullable=True
    )
    regulation_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("regulations.id", ondelete="SET NULL"), nullable=True
    )
    starts_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="configured")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint(
            "institution_id", "code", "program_id", name="uq_admission_batches_code_program"
        ),
        CheckConstraint("trim(code) <> ''", name="ck_admission_batches_code"),
        CheckConstraint("admission_year BETWEEN 1900 AND 2200", name="ck_admission_batches_year"),
        CheckConstraint(
            "source IN ('configured', 'observed', 'imported')",
            name="ck_admission_batches_source",
        ),
        CheckConstraint(
            "starts_on IS NULL OR ends_on IS NULL OR starts_on < ends_on",
            name="ck_admission_batches_bounds",
        ),
        Index("ix_admission_batches_tenant_year", "institution_id", "admission_year"),
        Index("ix_admission_batches_program", "institution_id", "program_id"),
    )
