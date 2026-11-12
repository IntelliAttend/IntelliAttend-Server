"""Discipline records.

What a student did, what the school decided, and whether it blocks the
student from leaving.

The third piece of the exit gate. A transfer certificate asks three
questions - are the fees clear, are the documents returned, and is there
anything outstanding? The first two are computed. The third was a human tick
until now; with a discipline record it can be computed too.

  discipline_categories  the taxonomy ("Conduct", "Attendance")
  discipline_types      the specific offences within a category
  discipline_records    what happened, to whom, and the decision
"""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    return uuid4().hex


class DisciplineCategory(Base):
    """A family of misconduct, e.g. "Conduct" or "Attendance"."""

    __tablename__ = "discipline_categories"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class DisciplineType(Base):
    """A specific offence inside a category."""

    __tablename__ = "discipline_types"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    category_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("discipline_categories.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    severity: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="minor",
        index=True,
        comment="minor | major | severe",
    )
    blocks_exit: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        comment="An open record of this type blocks a transfer certificate.",
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class DisciplineRecord(Base):
    """What happened to a student, and what the school decided."""

    __tablename__ = "discipline_records"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    student_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    type_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("discipline_types.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    occurred_on: Mapped[str | None] = mapped_column(
        String(20), nullable=True, index=True, comment="ISO date."
    )
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    action_taken: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="open",
        index=True,
        comment="open | resolved | dismissed",
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    recorded_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
