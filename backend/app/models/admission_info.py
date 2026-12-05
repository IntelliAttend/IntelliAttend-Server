"""Admission entry — typed child entities for the Admission Info screen.

SKOOL4U captures guardians (Adm_Parent) and two addresses on the admission
record. We keep them as typed, tenant-scoped child tables rather than a flat
100-column blob. The legacy flat fields on admissions remain as read mirrors
for one release (decision D4 in TODO-ADMISSION-MODULE.md).
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    return uuid4().hex


class StudentGuardian(Base):
    """A parent/guardian attached to an admission (or later, a student)."""

    __tablename__ = "student_guardians"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    admission_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("admissions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    student_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )

    relation: Mapped[str | None] = mapped_column(String(30), nullable=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    occupation: Mapped[str | None] = mapped_column(String(80), nullable=True)
    qualification: Mapped[str | None] = mapped_column(String(120), nullable=True)
    annual_income: Mapped[float | None] = mapped_column(Numeric(14, 2), nullable=True)
    mobile_phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    land_phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # PII — encrypted at rest; masked to last 4 on every response (D5).
    pancard_no: Mapped[str | None] = mapped_column(String(20), nullable=True)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_student_guardians_admission_active", "admission_id", "deleted_at"),
    )


class StudentAddress(Base):
    """Correspondence or permanent address for an admission/student."""

    __tablename__ = "student_addresses"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    admission_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("admissions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    student_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )

    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # correspondence | permanent
    house_no: Mapped[str | None] = mapped_column(String(50), nullable=True)
    street: Mapped[str | None] = mapped_column(String(200), nullable=True)
    city: Mapped[str | None] = mapped_column(String(80), nullable=True)
    state_name: Mapped[str | None] = mapped_column(String(80), nullable=True)
    country: Mapped[str | None] = mapped_column(String(80), nullable=True)
    pincode: Mapped[str | None] = mapped_column(String(12), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_student_addresses_admission_kind", "admission_id", "kind"),
    )


class AdmissionContact(Base):
    """Performance / emergency contacts captured on the Admission Info screen."""

    __tablename__ = "admission_contacts"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    admission_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("admissions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)  # performance | emergency
    name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
