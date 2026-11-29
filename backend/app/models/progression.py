"""Progression and alumni - the last stages of the student spine.

**Promotion** (stage 6): a student moves up. Next class, next section, next
year, next roll number.

**Transfer** (stage 7): reality moves sideways. A student changes section,
campus, programme or session mid-course.

Both are the same shape, which is why they share a table family:

  a request  ->  a workflow  ->  approval  ->  an applied change

The change itself is applied by a subscriber reacting to one event, never by
the request handler. That is the pattern the whole spine uses, and it is
what keeps "who changed this student's section?" answerable.

**Alumni** (stage 9): written when a student exits, so the relationship
outlives the record.

An alumnus is a student who was ours. Keeping their name, the course they
took and the year they left is not nostalgia - it is the only way a school
knows who its former students were.
"""

from datetime import UTC, date, datetime
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    Date,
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


class StudentPromotion(Base):
    """A student's move to the next class."""

    __tablename__ = "student_promotions"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    student_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    from_section_id: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("sections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    to_section_id: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("sections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    from_programme_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("programs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    to_programme_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("programs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    from_academic_year: Mapped[str | None] = mapped_column(String(9), nullable=True)
    to_academic_year: Mapped[str | None] = mapped_column(String(9), nullable=True, index=True)
    new_roll_number: Mapped[str | None] = mapped_column(
        String(30), nullable=True, index=True, comment="The roll number in the new class."
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="proposed", index=True
    )
    workflow_code: Mapped[str] = mapped_column(
        String(80), nullable=False, default="student.promotion", index=True
    )
    workflow_instance_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("workflow_instances.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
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


class StudentTransfer(Base):
    """A mid-course change of section, campus, programme or session."""

    __tablename__ = "student_transfers"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    student_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        default="section",
        index=True,
        comment="section | programme | campus | session",
    )
    from_section_id: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("sections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    to_section_id: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("sections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    from_programme_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("programs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    to_programme_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("programs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="requested", index=True
    )
    workflow_code: Mapped[str] = mapped_column(
        String(80), nullable=False, default="student.transfer", index=True
    )
    workflow_instance_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("workflow_instances.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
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


class AlumniRecord(Base):
    """A student who has left. Written when the exit documents are issued."""

    __tablename__ = "alumni_records"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    student_id: Mapped[str] = mapped_column(
        String(128), nullable=False, index=True, comment="The user id the student left with."
    )
    full_name: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    roll_number: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    programme_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("programs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    section_id: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("sections.id", ondelete="SET NULL"), nullable=True, index=True
    )
    academic_year: Mapped[str | None] = mapped_column(String(9), nullable=True, index=True)
    batch_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    left_on: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    leaving_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    destination: Mapped[str | None] = mapped_column(String(150), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    exit_request_id: Mapped[str | None] = mapped_column(
        String(40), nullable=True, index=True, comment="The exit request that produced this record."
    )
    is_contactable: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        comment="Whether the alumnus has consented to being contacted.",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    __table_args__ = (
        Index("uq_alumni_student", "institution_id", "student_id", unique=True),
    )
