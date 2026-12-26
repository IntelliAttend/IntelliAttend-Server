"""Admission entry — Office Use tab (E8).

1:1 office-use record + approval/collection flag rows.
Workflow remains authority for admission state; admission_status here is a mirror.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    return uuid4().hex


class StudentOfficeUse(Base):
    __tablename__ = "student_office_use"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    admission_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("admissions.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    student_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )

    admission_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    hostel_allotted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    transport_allotted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    bus_route: Mapped[str | None] = mapped_column(String(120), nullable=True)
    stage: Mapped[str | None] = mapped_column(String(80), nullable=True)
    special_care: Mapped[str | None] = mapped_column(Text, nullable=True)
    declaration: Mapped[str | None] = mapped_column(Text, nullable=True)
    special_observations: Mapped[str | None] = mapped_column(Text, nullable=True)
    special_instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    fee_adjustments: Mapped[str | None] = mapped_column(Text, nullable=True)
    remarks: Mapped[list | None] = mapped_column(JSONB, nullable=True, default=list)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class StudentOfficeFlag(Base):
    __tablename__ = "student_office_flags"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    admission_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("admissions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    student_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )

    particular: Mapped[str | None] = mapped_column(String(200), nullable=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="approval")  # approval|collection
    approved: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    approval_date: Mapped[datetime | None] = mapped_column(Date, nullable=True)
    issued_date: Mapped[datetime | None] = mapped_column(Date, nullable=True)
    collected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    collected_date: Mapped[datetime | None] = mapped_column(Date, nullable=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
