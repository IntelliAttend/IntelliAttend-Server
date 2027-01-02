"""Calendar day — the institution's non-standard days, scoped.

One table carries the whole calendar instead of a narrow "holiday" name
that becomes wrong the first time a school marks a Saturday as working or
declares an exam day. `institution_holidays` was renamed to
`calendar_days` in migration 0048.

`kind`:
    holiday  — no classes (default, and what the old rows mean)
    working  — a weekend/holiday turned into a teaching day
    exam     — examination day; attendance expectations differ
    event    — sports/cultural day; sessions may be cancelled

`follows_day` (1=Mon..7=Sun) — the "Tuesday runs Monday's timetable"
substitution rule for a holiday, so a rescheduled day still resolves to a
real grid without special-casing in clients.

`scope_type` / `scope_id` — inherit-with-override: institution rows are the
default; a campus, department, program or section row wins for its scope
(INSTITUTION_MODEL.md §4).
"""

from datetime import UTC, date, datetime, time
from typing import Optional

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    Time,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class CalendarDay(Base):
    __tablename__ = "calendar_days"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    date: Mapped[date] = mapped_column(Date, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="holiday")
    follows_day: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    scope_type: Mapped[str] = mapped_column(String(20), nullable=False, default="institution")
    scope_id: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # Authority declaration (migration 0084). A row can cover one day or a
    # range; a half-day row still teaches, but only on one side of the boundary.
    reason_code: Mapped[str | None] = mapped_column(String(30), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Optional[] avoids a SQLAlchemy 2.x operator warning from evaluating
    # `date | None` at class definition time on Python 3.13.
    ends_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)  # noqa: UP045
    is_half_day: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    half_day_part: Mapped[str | None] = mapped_column(String(10), nullable=True)
    half_day_boundary_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="authority")
    declared_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    declared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(nullable=False, default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(nullable=False, default=lambda: datetime.now(UTC))

    __table_args__ = (
        # One row per (tenant, date, scope). NULLS NOT DISTINCT because an
        # institution-level row has scope_id = NULL and duplicates still
        # matter; created as a raw index in migration 0048 because the
        # dialect-level flag is not portable across our tooling.
        Index(
            "uq_calendar_days_scope",
            "institution_id",
            "date",
            "scope_type",
            "scope_id",
            unique=True,
        ),
        Index("ix_calendar_days_lookup", "institution_id", "date"),
        Index("ix_calendar_days_range", "institution_id", "date", "ends_on"),
        CheckConstraint(
            "kind IN ('holiday', 'working', 'exam', 'event')",
            name="ck_calendar_days_kind",
        ),
        CheckConstraint(
            "follows_day IS NULL OR follows_day BETWEEN 1 AND 7",
            name="ck_calendar_days_follows_day",
        ),
        CheckConstraint(
            "scope_type IN ('institution', 'campus', 'department', 'program', 'section')",
            name="ck_calendar_days_scope_type",
        ),
        CheckConstraint(
            "reason_code IS NULL OR reason_code IN ('festival', 'government', 'exam',"
            " 'event', 'weather', 'institutional', 'local', 'other')",
            name="ck_calendar_days_reason_code",
        ),
        CheckConstraint(
            "half_day_part IS NULL OR half_day_part IN ('first', 'second')",
            name="ck_calendar_days_half_day_part",
        ),
        CheckConstraint(
            text("ends_on IS NULL OR ends_on >= date"), name="ck_calendar_days_bounds"
        ),
        CheckConstraint(
            "source IN ('authority', 'convention', 'imported')",
            name="ck_calendar_days_source",
        ),
        CheckConstraint(
            "is_half_day = false OR (half_day_part IS NOT NULL"
            " AND half_day_boundary_time IS NOT NULL)",
            name="ck_calendar_days_half_day_fields",
        ),
    )
