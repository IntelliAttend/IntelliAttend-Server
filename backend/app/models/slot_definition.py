"""Slot Definition model — institution-wide time grid.

Each row defines one period or break in the daily schedule.
The combination of (institution_id, period_number) uniquely identifies a slot.
"""

from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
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


class SlotDefinition(Base):
    __tablename__ = "slot_definitions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    period_number: Mapped[int] = mapped_column(Integer, nullable=False)
    period_name: Mapped[str] = mapped_column(String(100), nullable=False)
    start_time: Mapped[str] = mapped_column(Time, nullable=False)
    end_time: Mapped[str] = mapped_column(Time, nullable=False)
    is_break: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    slot_type: Mapped[str] = mapped_column(String(30), nullable=False, default="regular")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False)
    # DB columns are timestamptz; the model must match or every write with a
    # tz-aware default is rejected by asyncpg.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint(
            "institution_id",
            "period_number",
            name="uq_slot_definitions_inst_period",
        ),
        UniqueConstraint(
            "institution_id",
            "start_time",
            "end_time",
            name="uq_slot_definitions_inst_time",
        ),
        CheckConstraint(
            "slot_type IN ('regular', 'break', 'lab')",
            name="ck_slot_definitions_slot_type",
        ),
        CheckConstraint(
            "start_time < end_time",
            name="ck_slot_definitions_time_order",
        ),
        # Fast lookup: hydration queries filter by institution_id + sort_order
        Index("ix_slot_definitions_inst_sort", "institution_id", "sort_order"),
    )

    institution = relationship("Institution", back_populates="slot_definitions")
