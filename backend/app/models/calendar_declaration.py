"""Canonical calendar declaration — one timeline, many categories.

Holidays, exams, academic plans and events are all declarations on the same
tenant calendar. The category's teaching impact and typed payload live in the
registry (``app.core.timekernel.registry``); this table stores the facts.
"""

from datetime import UTC, date, datetime, time
from typing import Optional

from sqlalchemy import (
    JSON,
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
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

CATEGORY_CODES = ("holiday", "working", "exam", "academic_plan", "event")
STATUSES = ("draft", "published", "superseded")
SCOPE_TYPES = ("institution", "campus", "department", "program", "section")


class CalendarDeclaration(Base):
    __tablename__ = "calendar_declarations"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    category_code: Mapped[str] = mapped_column(String(30), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)

    starts_on: Mapped[date] = mapped_column(Date, nullable=False)
    # Optional[] avoids a SQLAlchemy 2.x operator warning from evaluating
    # `date | None` at class definition time on Python 3.13.
    ends_on: Mapped[Optional[date]] = mapped_column(Date, nullable=True)  # noqa: UP045

    scope_type: Mapped[str] = mapped_column(String(20), nullable=False, default="institution")
    scope_id: Mapped[str | None] = mapped_column(String(50), nullable=True)

    is_half_day: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    half_day_part: Mapped[str | None] = mapped_column(String(10), nullable=True)
    half_day_boundary_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    follows_day: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)

    reason_code: Mapped[str | None] = mapped_column(String(30), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(String(20), nullable=False, default="published")
    version_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    source_module: Mapped[str] = mapped_column(String(30), nullable=False, default="attendance_core")
    authority_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    declared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    payload: Mapped[dict] = mapped_column(
        JSONB().with_variant(JSON, "sqlite"), nullable=False, default=dict
    )
    timetable_version_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("timetable_versions.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        CheckConstraint(
            "category_code IN ('holiday', 'working', 'exam', 'academic_plan', 'event')",
            name="ck_calendar_declarations_category",
        ),
        CheckConstraint(
            "status IN ('draft', 'published', 'superseded')",
            name="ck_calendar_declarations_status",
        ),
        CheckConstraint(
            "scope_type IN ('institution', 'campus', 'department', 'program', 'section')",
            name="ck_calendar_declarations_scope_type",
        ),
        CheckConstraint(
            "ends_on IS NULL OR ends_on >= starts_on", name="ck_calendar_declarations_bounds"
        ),
        CheckConstraint(
            "follows_day IS NULL OR follows_day BETWEEN 1 AND 7",
            name="ck_calendar_declarations_follows_day",
        ),
        CheckConstraint(
            "NOT is_half_day OR (half_day_part IS NOT NULL AND half_day_boundary_time IS NOT NULL)",
            name="ck_calendar_declarations_half_day",
        ),
        Index(
            "ix_calendar_declarations_lookup",
            "institution_id",
            "starts_on",
            "ends_on",
        ),
        Index(
            "ix_calendar_declarations_scope",
            "institution_id",
            "scope_type",
            "scope_id",
        ),
        Index("ix_calendar_declarations_category", "institution_id", "category_code"),
    )
