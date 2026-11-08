"""
Syllabus & Curriculum Models
============================
Stores the complete academic curriculum data for IntelliAttend.
Sourced from HEJWVGCD.MD (R22 Regulations, CSE AI&ML).

Tables:
  regulations         - Academic regulation metadata (R22, R18, etc.)
  subject_syllabi     - Extended course info: L/T/P/C, type, semester, marks
  syllabus_units      - Unit-level syllabus breakdown for each subject
  lab_experiments     - Week-by-week lab experiment list for practical courses
  subject_textbooks   - Textbook & reference list per subject
  course_outcomes     - Learning outcomes (CO1-CO5+) per subject
  topic_completions   - Faculty-driven real-time topic completion tracking
"""

import uuid
from datetime import UTC, datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _utcnow():
    return datetime.now(UTC)


# ─────────────────────────────────────────────────────────────────────────────
# Regulation
# ─────────────────────────────────────────────────────────────────────────────


class Regulation(Base):
    """
    Academic regulation metadata.
    e.g. R22 — MRCET B.Tech regulations effective from AY 2022-23
    """

    __tablename__ = "regulations"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    # e.g. "R22", "R18"
    code: Mapped[str] = mapped_column(String(10), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    effective_year: Mapped[int] = mapped_column(Integer, nullable=False)
    # Total credits required for degree
    total_credits: Mapped[int] = mapped_column(Integer, nullable=False, default=160)
    # Minimum attendance percentage
    min_attendance_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=75)
    # Condonation attendance percentage (below this = no condonation)
    condonation_min_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=65)
    # Duration of degree in years
    duration_years: Mapped[int] = mapped_column(Integer, nullable=False, default=4)
    # Max years allowed to complete degree
    max_years: Mapped[int] = mapped_column(Integer, nullable=False, default=8)
    # Grading scale stored as JSON
    # e.g. {"O": {"points": 10, "min_pct": 90}, "A+": {"points": 9, "min_pct": 80}, ...}
    grading_scale: Mapped[dict] = mapped_column(JSON, nullable=True)
    # Minimum CGPA for degree award
    min_cgpa: Mapped[float] = mapped_column(nullable=False, default=5.0)
    # Branch / program this regulation applies to
    program: Mapped[str] = mapped_column(String(50), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)


# ─────────────────────────────────────────────────────────────────────────────
# SubjectSyllabus  (extends the existing `courses` table)
# ─────────────────────────────────────────────────────────────────────────────


class SubjectSyllabus(Base):
    """
    Extended curriculum metadata for each course/subject.
    Links a course code to its regulation, semester position, and L/T/P/C.
    """

    __tablename__ = "subject_syllabi"

    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    # FK to courses.code (the base subject record)
    course_code: Mapped[str] = mapped_column(
        String(20), ForeignKey("courses.code", ondelete="CASCADE"), nullable=False, index=True
    )
    regulation_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("regulations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Subject type: "theory", "lab", "project", "mandatory_noncredit"
    subject_type: Mapped[str] = mapped_column(String(30), nullable=False, default="theory")
    # Year in program: 1, 2, 3, 4
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    # Semester within year: 1 (I-Sem) or 2 (II-Sem)
    semester: Mapped[int] = mapped_column(Integer, nullable=False)
    # Overall semester number (1 through 8)
    semester_number: Mapped[int] = mapped_column(Integer, nullable=False)
    # L-T-P-C
    lectures_per_week: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tutorials_per_week: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    practicals_per_week: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    credits: Mapped[float] = mapped_column(nullable=False, default=0)
    # Marks distribution
    max_marks_internal: Mapped[int] = mapped_column(Integer, nullable=False, default=40)
    max_marks_external: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    # Whether this is a mandatory non-credit course
    is_mandatory_noncredit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Whether this is an elective (professional or open)
    is_elective: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Elective pool: "professional_1", "open_1", "open_2", null for core
    elective_pool: Mapped[str | None] = mapped_column(String(30), nullable=True)
    # Introduction paragraph (from syllabus document)
    introduction: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Prerequisites as text
    prerequisites: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint("course_code", "regulation_id", name="uq_subject_syllabus_course_reg"),
        Index("ix_subject_syllabi_semester", "regulation_id", "semester_number"),
    )


# ─────────────────────────────────────────────────────────────────────────────
# SyllabusUnit
# ─────────────────────────────────────────────────────────────────────────────


class SyllabusUnit(Base):
    """
    A unit (chapter) within a subject's syllabus.
    Most subjects have 5 units (Unit I through Unit V).
    Topics within the unit are stored as a JSON array.
    """

    __tablename__ = "syllabus_units"

    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    course_code: Mapped[str] = mapped_column(
        String(20), ForeignKey("courses.code", ondelete="CASCADE"), nullable=False, index=True
    )
    regulation_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("regulations.id", ondelete="CASCADE"), nullable=False
    )
    # Unit number: 1, 2, 3, 4, 5
    unit_number: Mapped[int] = mapped_column(Integer, nullable=False)
    # Unit title e.g. "UNIT I: Matrices" or "UNIT II: Eigen Values"
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    # Topics within the unit as a JSON array of strings
    # e.g. ["Introduction to matrices", "Rank of a matrix", "Echelon form", ...]
    topics: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    # Hours allocated to this unit (from syllabus document)
    hours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)

    __table_args__ = (
        UniqueConstraint(
            "course_code", "regulation_id", "unit_number", name="uq_syllabus_unit_course_reg_unit"
        ),
        Index("ix_syllabus_units_course", "course_code", "regulation_id"),
    )


# ─────────────────────────────────────────────────────────────────────────────
# LabExperiment
# ─────────────────────────────────────────────────────────────────────────────


class LabExperiment(Base):
    """
    A lab experiment entry for practical/lab subjects.
    Organized by week number (Week 1, Week 2, ... Week 12).
    """

    __tablename__ = "lab_experiments"

    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    course_code: Mapped[str] = mapped_column(
        String(20), ForeignKey("courses.code", ondelete="CASCADE"), nullable=False, index=True
    )
    regulation_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("regulations.id", ondelete="CASCADE"), nullable=False
    )
    week_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Whether this has been completed (updated by faculty)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)

    __table_args__ = (Index("ix_lab_experiments_course", "course_code", "regulation_id"),)


# ─────────────────────────────────────────────────────────────────────────────
# SubjectTextbook
# ─────────────────────────────────────────────────────────────────────────────


class SubjectTextbook(Base):
    """
    Textbook and reference book entries per subject.
    book_type: "textbook" or "reference"
    """

    __tablename__ = "subject_textbooks"

    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    course_code: Mapped[str] = mapped_column(
        String(20), ForeignKey("courses.code", ondelete="CASCADE"), nullable=False, index=True
    )
    regulation_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("regulations.id", ondelete="CASCADE"), nullable=False
    )
    # "textbook" or "reference"
    book_type: Mapped[str] = mapped_column(String(20), nullable=False, default="textbook")
    serial_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    authors: Mapped[str | None] = mapped_column(String(500), nullable=True)
    publisher: Mapped[str | None] = mapped_column(String(200), nullable=True)
    edition: Mapped[str | None] = mapped_column(String(50), nullable=True)
    url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)

    __table_args__ = (Index("ix_subject_textbooks_course", "course_code", "regulation_id"),)


# ─────────────────────────────────────────────────────────────────────────────
# CourseOutcome
# ─────────────────────────────────────────────────────────────────────────────


class CourseOutcome(Base):
    """
    Course Outcome (CO) statements per subject.
    Used for NBA/NAAC accreditation mapping (CO-PO mapping).
    """

    __tablename__ = "course_outcomes"

    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    course_code: Mapped[str] = mapped_column(
        String(20), ForeignKey("courses.code", ondelete="CASCADE"), nullable=False, index=True
    )
    regulation_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("regulations.id", ondelete="CASCADE"), nullable=False
    )
    # CO number: 1, 2, 3, 4, 5...
    co_number: Mapped[int] = mapped_column(Integer, nullable=False)
    # The full CO statement text
    description: Mapped[str] = mapped_column(Text, nullable=False)
    # Bloom's taxonomy level if identifiable: "Remember", "Understand", "Apply", "Analyze", "Evaluate", "Create"
    bloom_level: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)

    __table_args__ = (
        UniqueConstraint(
            "course_code", "regulation_id", "co_number", name="uq_course_outcome_course_reg_co"
        ),
        Index("ix_course_outcomes_course", "course_code", "regulation_id"),
    )


# ─────────────────────────────────────────────────────────────────────────────
# TopicCompletion  (Real-time, server-synced)
# ─────────────────────────────────────────────────────────────────────────────


class TopicCompletion(Base):
    """
    Tracks faculty-driven topic completion in real time.
    When a faculty member marks a topic as completed, it syncs to:
      - Admin Panel (syllabus coverage analytics)
      - Student App (completed vs. pending topics)
      - Faculty App (progress tracking)

    One record per (faculty, section, unit, topic_index).
    """

    __tablename__ = "topic_completions"

    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    # Which unit this topic belongs to
    syllabus_unit_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("syllabus_units.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Index of the topic within the unit's topics JSON array (0-based)
    topic_index: Mapped[int] = mapped_column(Integer, nullable=False)
    # Which faculty member marked it
    faculty_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Which section this applies to (a section-specific completion)
    section_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("sections.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Course/subject code for quick lookup
    course_code: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    # Whether completed (False = uncompleted/reverted)
    is_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # When it was marked complete
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Optional: the attendance session during which it was covered
    session_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # Notes from faculty about the topic coverage
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint(
            "syllabus_unit_id",
            "topic_index",
            "faculty_id",
            "section_id",
            name="uq_topic_completion_unit_topic_faculty_section",
        ),
        Index("ix_topic_completions_section_course", "section_id", "course_code"),
        Index("ix_topic_completions_faculty_course", "faculty_id", "course_code"),
    )
