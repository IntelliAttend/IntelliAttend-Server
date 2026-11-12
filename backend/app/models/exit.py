"""Exit - the end of the spine, where a student leaves properly.

This is where the platform is better than the incumbent, and the reason is
one rule: **a transfer certificate is issued only when the student is
actually clear.**

The clearances
---------------
  dues       the fee ledger says the student owes nothing
  documents  the checklist of what the student must return is closed
  conduct    the school has confirmed there is nothing outstanding

Each clearance is recorded with who cleared it and when, so the file behind
a TC is auditable years later.

Documents issued
----------------
  transfer certificate (TC)   the exit document itself
  study certificate            proof of study, without the "leaving" stigma
  bonafide letter              "this student is ours"
  migration certificate        for a student moving between institutions

The TC number comes from the document series, so it is gapless and
prefixed by the tenant's own setting.
"""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    return uuid4().hex


class ExitRequest(Base):
    """A student's request to leave."""

    __tablename__ = "exit_requests"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    student_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    destination: Mapped[str | None] = mapped_column(
        String(150), nullable=True, comment="Where the student is going, if stated."
    )
    last_day: Mapped[str | None] = mapped_column(
        String(20), nullable=True, comment="The student's last day of attendance, ISO date."
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="requested",
        index=True,
        comment="Mirror of the workflow state.",
    )
    workflow_code: Mapped[str] = mapped_column(
        String(80), nullable=False, default="exit.tc", index=True
    )
    workflow_instance_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("workflow_instances.id", ondelete="SET NULL"), nullable=True, index=True
    )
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


class ExitClearance(Base):
    """One clearance gate on an exit request.

    Each row is a gate that must pass before the exit documents can be
    issued. ``cleared`` is false by default - a clearance is never assumed.
    """

    __tablename__ = "exit_clearances"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    exit_request_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("exit_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
        index=True,
        comment="dues | documents | conduct",
    )
    is_cleared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_blocking: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        comment="False for a clearance that only informs, e.g. 'no outstanding conduct'.",
    )
    detail: Mapped[str | None] = mapped_column(
        Text, nullable=True, comment="Why it is or is not cleared."
    )
    cleared_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    cleared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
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
        Index("uq_exit_clearances_kind", "exit_request_id", "kind", unique=True),
    )


class ExitDocument(Base):
    """A document issued at exit."""

    __tablename__ = "exit_documents"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    exit_request_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("exit_requests.id", ondelete="CASCADE"), nullable=False, index=True
    )
    student_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
        index=True,
        comment="transfer_certificate | study_certificate | bonafide | migration",
    )
    number: Mapped[str | None] = mapped_column(
        String(40), nullable=True, index=True, comment="From the document series."
    )
    issued_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    issued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC), index=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
