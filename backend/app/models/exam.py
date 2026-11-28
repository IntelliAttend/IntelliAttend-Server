"""Examinations - the assessment stage of the spine.

The shape of an examination here:

  exam_types       the catalogue: unit test, midterm, final, public exam
  exam_cycles      one run of an exam for a section in an academic year
  exam_subjects    the subjects in that cycle, with max marks and weight
  exam_registrations  who is sitting it
  exam_seating     where each candidate sits (room, row, seat)
  exam_marks       the marks, per registration per subject
  grade_scales + grade_bands   how marks become grades

Grading is a three-level structure, which is what a school actually needs:
a **scale** (e.g. "Term 1, Class 8"), **bands** inside it (Pass / Distinction
/ Merit), and the **mark range** that earns each band. The scale is
tenant-scoped, so one school can pass at 33% and another at 40% without a
code branch - the threshold is data.

Seating is what makes this ours rather than theirs. We own the SmartBoard,
so the exam hall has a screen: the room's board shows the candidate seat
map for that session. The incumbent's exam module is a desktop admin app -
it has no hall, no board, and no seat map.
"""

from datetime import UTC, date, datetime
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    return uuid4().hex


class ExamType(Base):
    """A kind of examination."""

    __tablename__ = "exam_types"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    weight: Mapped[float] = mapped_column(
        Float, nullable=False, default=1.0, comment="Contribution of this exam to the overall score."
    )
    is_public: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        comment="A public exam is shown to candidates, not only to staff.",
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class ExamCycle(Base):
    """One run of an examination for a section in an academic year."""

    __tablename__ = "exam_cycles"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    exam_type_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("exam_types.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    section_id: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("sections.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    programme_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("programs.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    academic_year: Mapped[str | None] = mapped_column(String(9), nullable=True, index=True)
    term_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("academic_terms.id", ondelete="SET NULL"), nullable=True, index=True
    )
    exam_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="draft",
        index=True,
        comment="draft | scheduled | approved | conducted | evaluated | published | cancelled",
    )
    workflow_code: Mapped[str] = mapped_column(
        String(80), nullable=False, default="exam.publication", index=True
    )
    workflow_instance_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("workflow_instances.id", ondelete="SET NULL"), nullable=True, index=True
    )
    passing_percentage: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
        comment="Override for this cycle; the grade scale supplies the default.",
    )
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class ExamSubject(Base):
    """A subject sitting in an exam cycle."""

    __tablename__ = "exam_subjects"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    exam_cycle_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("exam_cycles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subject_code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    max_marks: Mapped[float] = mapped_column(Float, nullable=False, default=100)
    weight: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    exam_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint("exam_cycle_id", "subject_code", name="uq_exam_subjects_cycle_subject"),
    )


class ExamRegistration(Base):
    """A candidate sitting an exam."""

    __tablename__ = "exam_registrations"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    exam_cycle_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("exam_cycles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    student_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    roll_number: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    is_absent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    absent_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)
    registered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint("exam_cycle_id", "student_id", name="uq_exam_registrations_cycle_student"),
    )


class ExamSeating(Base):
    """Where a candidate sits.

    ``seat_number`` is unique within a room for a cycle, so two candidates
    cannot be given the same seat - the database refuses it.
    """

    __tablename__ = "exam_seating"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    exam_cycle_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("exam_cycles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    registration_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("exam_registrations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    room_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("rooms.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    seat_number: Mapped[str] = mapped_column(String(20), nullable=False)
    row_label: Mapped[str | None] = mapped_column(String(20), nullable=True)
    seat_label: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint(
            "exam_cycle_id", "room_id", "seat_number", name="uq_exam_seating_room_seat"
        ),
        UniqueConstraint("registration_id", name="uq_exam_seating_registration"),
    )


class ExamMark(Base):
    """Marks for one candidate in one subject."""

    __tablename__ = "exam_marks"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    exam_cycle_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("exam_cycles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    registration_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("exam_registrations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    exam_subject_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("exam_subjects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    marks_obtained: Mapped[float | None] = mapped_column(Float, nullable=True)
    grade: Mapped[str | None] = mapped_column(
        String(40), nullable=True, index=True, comment="Grade band the marks fall into."
    )
    remarks: Mapped[str | None] = mapped_column(String(255), nullable=True)
    entered_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    entered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "registration_id", "exam_subject_id", name="uq_exam_marks_registration_subject"
        ),
    )


class GradeScale(Base):
    """A grading scheme for a tenant: one scale, many bands."""

    __tablename__ = "grade_scales"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    code: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    scope_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="institution",
        comment="institution | campus | department | programme",
    )
    scope_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    passing_percentage: Mapped[float] = mapped_column(
        Float, nullable=False, default=33.0, comment="Below this, a candidate fails."
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class GradeBand(Base):
    """A band inside a scale: the percentage range that earns a grade."""

    __tablename__ = "grade_bands"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    grade_scale_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("grade_scales.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    min_percentage: Mapped[float] = mapped_column(Float, nullable=False)
    max_percentage: Mapped[float] = mapped_column(Float, nullable=False)
    grade_point: Mapped[float | None] = mapped_column(
        Float, nullable=True, comment="Credit value, for higher education."
    )
    is_passing: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint("grade_scale_id", "code", name="uq_grade_bands_scale_code"),
        Index("ix_grade_bands_range", "grade_scale_id", "min_percentage"),
    )
