"""
Institution holidays — configurable per-school calendar.
Replaces the hardcoded HOLIDAYS set in attendance_export_service.
"""

from datetime import UTC, datetime

from sqlalchemy import Date, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class InstitutionHoliday(Base):
    __tablename__ = "institution_holidays"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    date: Mapped[datetime] = mapped_column(Date, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (
        UniqueConstraint(
            "institution_id", "date", name="uq_institution_holidays_inst_date"
        ),
        Index("ix_institution_holidays_inst_date", "institution_id", "date"),
    )
