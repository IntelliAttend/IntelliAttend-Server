"""Timetable versioning — draft/published/retired versions per section+term.

A `TimetableVersion` is the unit of publication. Drafts can be edited freely;
publishing creates an immutable, effective-dated snapshot. Old versions are
retired, never deleted, so history and rollback are preserved.
"""

from datetime import UTC, date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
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


class TimetableVersion(Base):
    __tablename__ = "timetable_versions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    section_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("sections.id", ondelete="CASCADE"), nullable=False
    )
    term_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("academic_terms.id", ondelete="SET NULL"), nullable=True
    )
    grid_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("period_grids.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    version_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    source_version_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("timetable_versions.id", ondelete="SET NULL"), nullable=True
    )
    created_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    published_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint(
            "section_id", "term_id", "version_no",
            name="uq_timetable_versions_section_term_version",
        ),
        CheckConstraint(
            "status IN ('draft', 'published', 'retired')",
            name="ck_timetable_versions_status",
        ),
        Index("ix_timetable_versions_section", "section_id", "status"),
        Index("ix_timetable_versions_institution", "institution_id"),
    )


class TimetableEntry(Base):
    __tablename__ = "timetable_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("timetable_versions.id", ondelete="CASCADE"), nullable=False
    )
    day_of_week: Mapped[int] = mapped_column(Integer, nullable=False)
    period_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("periods.id", ondelete="SET NULL"), nullable=True
    )
    period_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    entry_kind: Mapped[str] = mapped_column(
        String(20), nullable=False, default="class", server_default="class"
    )
    course_code: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("courses.code", ondelete="RESTRICT"), nullable=True
    )
    exam_series_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("exam_series.id", ondelete="SET NULL"), nullable=True
    )
    faculty_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    room_id: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("rooms.id", ondelete="SET NULL"), nullable=True
    )
    slot_type: Mapped[str] = mapped_column(String(30), nullable=False, default="regular")
    is_lab: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        CheckConstraint("day_of_week >= 1 AND day_of_week <= 7", name="ck_timetable_entries_day"),
        CheckConstraint(
            "slot_type IN ('regular', 'lab', 'break')",
            name="ck_timetable_entries_slot_type",
        ),
        CheckConstraint(
            "entry_kind IN ('class', 'exam', 'event', 'duty')",
            name="ck_timetable_entries_entry_kind",
        ),
        CheckConstraint(
            "course_code IS NOT NULL OR exam_series_id IS NOT NULL",
            name="ck_timetable_entries_payload",
        ),
        Index("ix_timetable_entries_version", "version_id"),
        Index("ix_timetable_entries_version_day", "version_id", "day_of_week"),
    )


class TimetableEntryOverride(Base):
    """Date-specific override for a timetable entry (faculty/room change)."""

    __tablename__ = "timetable_entry_overrides"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entry_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("timetable_entries.id", ondelete="CASCADE"), nullable=False
    )
    date: Mapped[date] = mapped_column(Date, nullable=False)
    faculty_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    room_id: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("rooms.id", ondelete="SET NULL"), nullable=True
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    original_faculty_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    leave_request_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="active", server_default="active"
    )
    created_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        Index("ix_timetable_entry_overrides_entry_date", "entry_id", "date"),
        Index("ix_timetable_entry_overrides_leave", "leave_request_id"),
    )
