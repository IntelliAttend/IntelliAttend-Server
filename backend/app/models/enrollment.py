from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Time,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


def _naive_utcnow() -> datetime:
    """Default for TIMESTAMP WITHOUT TIME ZONE columns (asyncpg rejects
    aware datetimes bound to naive columns)."""
    return datetime.now(UTC).replace(tzinfo=None)


class Enrollment(Base):
    __tablename__ = "enrollments"

    # SQLite only auto-increments an INTEGER PRIMARY KEY, so the bigint
    # key gets a sqlite variant. PostgreSQL behaviour is unchanged.
    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True
    )
    student_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    course_code: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("courses.code", ondelete="SET NULL"), nullable=True
    )
    section_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("sections.id", ondelete="RESTRICT"), nullable=False
    )
    academic_year: Mapped[str] = mapped_column(String(7), nullable=False)
    semester: Mapped[str] = mapped_column(String(20), nullable=False)
    term_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("academic_terms.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    enrolled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    dropped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "student_id",
            "course_code",
            "section_id",
            "academic_year",
            "semester",
            name="uq_enrollments",
        ),
        UniqueConstraint("id"),
        # Hot-path index: roster counts / board hydration filter enrollments by
        # (section_id, status='active'); the unique constraint above only helps
        # student_id-leading lookups, so this WHERE was a full table scan.
        Index("ix_enrollments_section_status", "section_id", "status"),
    )

    student = relationship("User", back_populates="enrollments")


class TimetableSlot(Base):
    __tablename__ = "timetable_slots"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True
    )
    course_code: Mapped[str] = mapped_column(
        String(20), ForeignKey("courses.code", ondelete="RESTRICT"), nullable=False
    )
    faculty_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    section_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("sections.id", ondelete="CASCADE"), nullable=False
    )
    room_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("rooms.id", ondelete="SET NULL"), nullable=True
    )
    slot_type: Mapped[str] = mapped_column(String(30), nullable=False, default="regular")
    day_of_week: Mapped[int] = mapped_column(nullable=False)
    start_time: Mapped[str] = mapped_column(Time, nullable=False)
    end_time: Mapped[str] = mapped_column(Time, nullable=False)
    slot_definition_id: Mapped[int] = mapped_column(
        ForeignKey("slot_definitions.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=_naive_utcnow)
    updated_at: Mapped[datetime] = mapped_column(nullable=False, default=_naive_utcnow)

    __table_args__ = (
        # ATTENDANCE-010: the service checks overlaps, but the DB must refuse
        # a double-booking that races two writers.
        UniqueConstraint(
            "institution_id", "section_id", "day_of_week", "start_time",
            name="uq_timetable_section_day_start",
        ),
        CheckConstraint("end_time > start_time", name="ck_timetable_end_after_start"),
    )


class TimetableOverride(Base):
    __tablename__ = "timetable_overrides"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True
    )
    slot_id: Mapped[int] = mapped_column(
        ForeignKey("timetable_slots.id", ondelete="CASCADE"), nullable=False
    )
    date: Mapped[datetime] = mapped_column(Date, nullable=False)
    faculty_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    room_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("rooms.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=_naive_utcnow)
