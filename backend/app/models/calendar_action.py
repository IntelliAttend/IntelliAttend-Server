"""A tenant-configured scheduled action on the institutional timeline.

Examples: release results at 00:00 on 16 Dec, push an exam context to a board,
raise a reorder when stock is low, create an audit, send a parent notification.
Triggers and payloads are data; execution is a registered handler.
"""

from datetime import UTC, date, datetime, time
from typing import Optional

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Index,
    Integer,
    String,
    Time,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.timekernel.actions import ACTION_STATUSES
from app.models.base import Base


class CalendarAction(Base):
    __tablename__ = "calendar_actions"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    action_type: Mapped[str] = mapped_column(String(40), nullable=False)
    module_code: Mapped[str] = mapped_column(String(30), nullable=False)
    trigger_type: Mapped[str] = mapped_column(String(20), nullable=False, default="time")

    trigger_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    trigger_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    source_code: Mapped[str | None] = mapped_column(String(30), nullable=True)
    scope_type: Mapped[str] = mapped_column(String(20), nullable=False, default="institution")
    scope_id: Mapped[str | None] = mapped_column(String(50), nullable=True)

    conditions: Mapped[dict] = mapped_column(
        JSONB().with_variant(JSON, "sqlite"), nullable=False, default=dict
    )
    payload: Mapped[dict] = mapped_column(
        JSONB().with_variant(JSON, "sqlite"), nullable=False, default=dict
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="published")
    version_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    authority_roles: Mapped[list] = mapped_column(
        JSONB().with_variant(JSON, "sqlite"), nullable=False, default=list
    )
    last_dispatched_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    dispatch_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        CheckConstraint(
            "trigger_type IN ('time', 'calendar_event', 'threshold')",
            name="ck_calendar_actions_trigger",
        ),
        CheckConstraint(
            "status IN ('draft', 'published', 'paused', 'cancelled')",
            name="ck_calendar_actions_status",
        ),
        CheckConstraint(
            "trigger_type <> 'time' OR (trigger_date IS NOT NULL AND trigger_time IS NOT NULL)",
            name="ck_calendar_actions_time_fields",
        ),
        CheckConstraint(
            "trigger_type <> 'calendar_event' OR source_code IS NOT NULL",
            name="ck_calendar_actions_source_field",
        ),
        Index("ix_calendar_actions_due", "institution_id", "trigger_date", "trigger_time"),
        Index("ix_calendar_actions_source", "institution_id", "source_code"),
        Index("ix_calendar_actions_type", "institution_id", "action_type"),
    )
