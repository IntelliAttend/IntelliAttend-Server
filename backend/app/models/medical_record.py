"""Admission entry — Medical Record tab (E6).

Typed child entities for the Medical Record tab:
  - student_medical_notes: free-text medical notes (1:1 with admission)
  - student_medical_observations: Date/Type/Result rows
  - student_illness_records: Date/Time/Reported by/Illness details/Treatment details/
    Further details/Attachments rows

The legacy flat fields on admissions (allergies, chronic_conditions, medication,
medical_notes, blood_group) remain as read mirrors for one release (D4).
"""

from __future__ import annotations

from datetime import UTC, datetime, time
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    Time,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    return uuid4().hex


class StudentMedicalNote(Base):
    """Free-text medical notes for an admission/student (E6)."""

    __tablename__ = "student_medical_notes"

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
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class StudentMedicalObservation(Base):
    """Date/Type/Result observation row (E6)."""

    __tablename__ = "student_medical_observations"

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

    observed_on: Mapped[datetime | None] = mapped_column(Date, nullable=True)
    obs_type: Mapped[str | None] = mapped_column(String(80), nullable=True)
    result: Mapped[str | None] = mapped_column(String(200), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class StudentIllnessRecord(Base):
    """Date/Time/Reported by/Illness details/Treatment details/Further details/Attachments (E6)."""

    __tablename__ = "student_illness_records"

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

    recorded_on: Mapped[datetime | None] = mapped_column(Date, nullable=True)
    recorded_at: Mapped[datetime | None] = mapped_column(Time, nullable=True)
    reported_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    illness_details: Mapped[str | None] = mapped_column(Text, nullable=True)
    treatment_details: Mapped[str | None] = mapped_column(Text, nullable=True)
    further_details: Mapped[str | None] = mapped_column(Text, nullable=True)
    attachments: Mapped[list | None] = mapped_column(JSONB, nullable=True, default=list)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
