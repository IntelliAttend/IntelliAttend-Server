"""A task or event attached to a calendar date.

Terminology is deliberately generic: a day can carry several kinds of work
(task, event, reminder, follow-up) regardless of whether the declaration for
that date is a holiday, a working day, an exam day or an academic plan.
"""

from datetime import UTC, date, datetime, time

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    Time,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

TASK_TYPES = ("task", "event", "reminder", "follow_up")
TASK_STATUSES = ("planned", "in_progress", "done", "cancelled")


class CalendarDayTask(Base):
    __tablename__ = "calendar_day_tasks"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    target_date: Mapped[date] = mapped_column(Date, nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    task_type: Mapped[str] = mapped_column(String(20), nullable=False, default="task")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="planned")
    start_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    end_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    assignee_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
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
        CheckConstraint(
            "task_type IN ('task', 'event', 'reminder', 'follow_up')",
            name="ck_calendar_day_tasks_type",
        ),
        CheckConstraint(
            "status IN ('planned', 'in_progress', 'done', 'cancelled')",
            name="ck_calendar_day_tasks_status",
        ),
        CheckConstraint(
            "end_time IS NULL OR start_time IS NOT NULL",
            name="ck_calendar_day_tasks_time_order_nulls",
        ),
        Index("ix_calendar_day_tasks_date", "institution_id", "target_date"),
        Index("ix_calendar_day_tasks_type", "institution_id", "task_type"),
    )
