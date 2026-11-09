"""Period grid and its periods — the scoped daily time grid.

`slot_definitions` (institution-wide, unscoped) becomes `periods` under a
`period_grids` row, per INSTITUTION_MODEL.md §3. This module holds both
classes because a period is meaningless without its grid.

Scope is inherit-with-override (§4): a grid is tagged
institution/campus/department/program and the resolver walks most
specific first. `is_default` marks the grid a scope falls back to; a
partial unique index allows at most one default per scope.

`slot_definition_id` is the compatibility bridge back to the old table:
readers stay on `SlotDefinitionService` until Phase 5, and this column is
how a future reader maps a `timetable_slots.slot_definition_id` to a
period. It is 1:1 and unique (partial) so the mirror cannot drift into
two period rows for one old slot.
"""

from datetime import UTC, date, datetime, time

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    String,
    Time,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

ISO_WEEKDAYS = frozenset(range(1, 8))
DEFAULT_WORKING_DAYS = [1, 2, 3, 4, 5, 6]


def validate_working_days(days: list[int] | tuple[int, ...]) -> list[int]:
    """Normalise a working-week list: sorted unique ISO days, 1..7.

    Raises ValueError rather than silently repairing — a school's working
    week is configuration, and a typo'd week would silently cancel classes.
    """
    if not isinstance(days, (list, tuple)):
        raise ValueError(f"working_days must be a list of ISO days, got {type(days).__name__}")
    out = {int(d) for d in days}
    if not out:
        raise ValueError("working_days must not be empty")
    bad = [d for d in out if d not in ISO_WEEKDAYS]
    if bad:
        raise ValueError(f"working_days out of range 1..7: {bad}")
    return sorted(out)


class PeriodGrid(Base):
    __tablename__ = "period_grids"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    scope_type: Mapped[str] = mapped_column(String(20), nullable=False, default="institution")
    scope_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="backfill")
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(nullable=False, default=lambda: datetime.now(UTC))

    __table_args__ = (
        UniqueConstraint("institution_id", "code", name="uq_period_grids_inst_code"),
        CheckConstraint(
            "scope_type IN ('institution', 'campus', 'department', 'program')",
            name="ck_period_grids_scope_type",
        ),
        CheckConstraint("source IN ('backfill', 'configured')", name="ck_period_grids_source"),
        Index("uq_period_grids_default", "institution_id", "scope_type", "scope_id", unique=True),
        Index("ix_period_grids_scope", "institution_id", "scope_type", "scope_id"),
    )


class Period(Base):
    __tablename__ = "periods"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    grid_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("period_grids.id", ondelete="CASCADE"), nullable=False
    )
    period_number: Mapped[int] = mapped_column(nullable=False)
    label: Mapped[str] = mapped_column(String(100), nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="class")
    sort_order: Mapped[int] = mapped_column(nullable=False, default=0)
    slot_definition_id: Mapped[int | None] = mapped_column(
        ForeignKey("slot_definitions.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(nullable=False, default=lambda: datetime.now(UTC))

    __table_args__ = (
        UniqueConstraint("grid_id", "period_number", name="uq_periods_grid_number"),
        UniqueConstraint("grid_id", "start_time", "end_time", name="uq_periods_grid_time"),
        CheckConstraint("kind IN ('class', 'break', 'lab')", name="ck_periods_kind"),
        CheckConstraint("start_time < end_time", name="ck_periods_time_order"),
        Index("ix_periods_grid", "grid_id", "sort_order"),
        Index(
            "uq_periods_slot_def",
            "slot_definition_id",
            unique=True,
            postgresql_where=text("slot_definition_id IS NOT NULL"),
        ),
    )


class TimePattern(Base):
    """A working week + the grid a scope uses."""

    __tablename__ = "time_patterns"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    scope_type: Mapped[str] = mapped_column(String(20), nullable=False, default="institution")
    scope_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    working_days: Mapped[list] = mapped_column(
        JSONB().with_variant(JSON, "sqlite"), nullable=False, default=lambda: list(DEFAULT_WORKING_DAYS)
    )
    default_grid_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("period_grids.id", ondelete="SET NULL"), nullable=True
    )
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="convention")
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(nullable=False, default=lambda: datetime.now(UTC))

    __table_args__ = (
        UniqueConstraint("institution_id", "code", name="uq_time_patterns_inst_code"),
        CheckConstraint(
            "scope_type IN ('institution', 'campus', 'department', 'program')",
            name="ck_time_patterns_scope_type",
        ),
        CheckConstraint("source IN ('observed', 'convention', 'confirmed')", name="ck_time_patterns_source"),
        Index("uq_time_patterns_default", "institution_id", "scope_type", "scope_id", unique=True),
        Index("ix_time_patterns_scope", "institution_id", "scope_type", "scope_id"),
    )
