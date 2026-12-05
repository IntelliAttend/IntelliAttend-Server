"""Admission entry — Sibling tab (E7).

Typed child table for siblings captured on the Sibling tab:
  Name, Relation, Course Studying, Institution.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    return uuid4().hex


class StudentSibling(Base):
    """A sibling of an admitted student (E7)."""

    __tablename__ = "student_siblings"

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

    name: Mapped[str] = mapped_column(String(150), nullable=False)
    relation: Mapped[str | None] = mapped_column(String(60), nullable=True)
    course_studying: Mapped[str | None] = mapped_column(String(120), nullable=True)
    institution: Mapped[str | None] = mapped_column(String(200), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_student_siblings_admission", "admission_id"),
    )
