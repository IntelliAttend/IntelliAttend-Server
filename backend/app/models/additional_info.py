"""Admission entry — Additional Info tab (E4).

Typed 1:1 extension of an admission/student with the fields captured on the
"Additional Info" tab: nationality, mother tongue, religion, caste, Aadhaar/PAN/
bank identifiers, identification marks, previous school details, etc.

PII note: Aadhaar/PAN/bank fields are sensitive — encrypt at rest, ACL-restrict,
never seed with real data, never export (see docs/PII_HANDLING_POLICY.md).
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    return uuid4().hex


class StudentAdditionalInfo(Base):
    """1:1 extension of an admission/student with additional info fields."""

    __tablename__ = "student_additional_info"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    admission_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("admissions.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    student_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )

    # Identity / nationality
    nationality: Mapped[str | None] = mapped_column(String(60), nullable=True)
    mother_tongue: Mapped[str | None] = mapped_column(String(60), nullable=True)
    religion: Mapped[str | None] = mapped_column(String(60), nullable=True)
    caste_category: Mapped[str | None] = mapped_column(String(60), nullable=True)
    caste: Mapped[str | None] = mapped_column(String(60), nullable=True)

    # PII identifiers (encrypted at rest; masked to last 4 on read)
    aadhaar_card_no: Mapped[str | None] = mapped_column(String(20), nullable=True)
    pan_ration_card_no: Mapped[str | None] = mapped_column(String(20), nullable=True)
    father_aadhaar_no: Mapped[str | None] = mapped_column(String(20), nullable=True)
    mother_aadhaar_no: Mapped[str | None] = mapped_column(String(20), nullable=True)

    # Bank details (PII)
    mother_bank_acc_no: Mapped[str | None] = mapped_column(String(30), nullable=True)
    bank_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    apaar_id: Mapped[str | None] = mapped_column(String(30), nullable=True)
    ifsc_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    bank_branch: Mapped[str | None] = mapped_column(String(120), nullable=True)

    # Academic identifiers
    primary_admn_no: Mapped[str | None] = mapped_column(String(40), nullable=True)
    previous_school_class: Mapped[str | None] = mapped_column(String(60), nullable=True)
    place_of_birth: Mapped[str | None] = mapped_column(String(120), nullable=True)
    district: Mapped[str | None] = mapped_column(String(80), nullable=True)
    taluka: Mapped[str | None] = mapped_column(String(80), nullable=True)
    country: Mapped[str | None] = mapped_column(String(80), nullable=True)
    house: Mapped[str | None] = mapped_column(String(80), nullable=True)

    # Languages
    second_language: Mapped[str | None] = mapped_column(String(60), nullable=True)
    third_language: Mapped[str | None] = mapped_column(String(60), nullable=True)

    # Identification marks
    identification_mark_1: Mapped[str | None] = mapped_column(String(200), nullable=True)
    identification_mark_2: Mapped[str | None] = mapped_column(String(200), nullable=True)

    # Other
    child_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    pen_no: Mapped[str | None] = mapped_column(String(40), nullable=True)
    ncc_no: Mapped[str | None] = mapped_column(String(40), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_student_additional_info_admission", "admission_id"),
    )
