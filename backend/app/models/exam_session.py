"""First-class examination session on the institutional timeline.

An exam is not a free-text payload on a holiday declaration: it is a dated,
timed, room-bound item that the server resolves for boards, mobile apps and
admin screens. The declaration supplies the day state; this model supplies
the exam facts.
"""

from datetime import UTC, date, datetime, time

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Time,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

EXAM_SESSION_STATUSES = ("scheduled", "published", "cancelled")


class ExamSession(Base):
    __tablename__ = "exam_sessions"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    declaration_id: Mapped[int | None] = mapped_column(
        ForeignKey("calendar_declarations.id", ondelete="SET NULL"), nullable=True
    )
    exam_series_id: Mapped[int | None] = mapped_column(
        ForeignKey("exam_series.id", ondelete="SET NULL"), nullable=True
    )

    exam_name: Mapped[str] = mapped_column(String(120), nullable=False)
    series: Mapped[str | None] = mapped_column(String(40), nullable=True)
    session_label: Mapped[str | None] = mapped_column(String(40), nullable=True)
    syllabus: Mapped[str | None] = mapped_column(String(120), nullable=True)
    course_code: Mapped[str | None] = mapped_column(String(50), nullable=True)
    section_id: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("sections.id", ondelete="SET NULL"), nullable=True
    )
    session_window: Mapped[str | None] = mapped_column(String(10), nullable=True)

    exam_date: Mapped[date] = mapped_column(Date, nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    seating_start_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    seating_end_time: Mapped[time | None] = mapped_column(Time, nullable=True)

    room_id: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("rooms.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="scheduled")
    version_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        CheckConstraint("end_time > start_time", name="ck_exam_sessions_time_order"),
        CheckConstraint(
            "session_window IS NULL OR session_window IN ('FN', 'AN', 'EVENING')",
            name="ck_exam_sessions_window",
        ),
        CheckConstraint(
            "status IN ('scheduled', 'published', 'cancelled')",
            name="ck_exam_sessions_status",
        ),
        Index("ix_exam_sessions_date", "institution_id", "exam_date"),
        Index("ix_exam_sessions_room_date", "institution_id", "room_id", "exam_date"),
        Index("ix_exam_sessions_declaration", "declaration_id"),
        Index("ix_exam_sessions_series", "institution_id", "exam_series_id"),
    )
