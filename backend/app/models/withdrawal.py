"""Student withdrawal.

The last spine stage before exit: a student is withdrawn from the institution
(removed, expelled, or finished without a TC).

The flow (``student.withdrawal``) was seeded with the other student-lifecycle
flows; this is its record and its cascade. A withdrawal ends the student's
enrolments - the same cascade a promotion runs, but downwards.
"""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    return uuid4().hex


class StudentWithdrawal(Base):
    """A student's withdrawal from the institution."""

    __tablename__ = "student_withdrawals"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    student_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    category: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
        default="other",
        index=True,
        comment="removed | expelled | completed | transferred_out | other",
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_day: Mapped[str | None] = mapped_column(String(20), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="requested", index=True
    )
    workflow_code: Mapped[str] = mapped_column(
        String(80), nullable=False, default="student.withdrawal", index=True
    )
    workflow_instance_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("workflow_instances.id", ondelete="SET NULL"), nullable=True, index=True
    )
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    applied_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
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
