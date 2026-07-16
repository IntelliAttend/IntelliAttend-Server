from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class FacultyPeriodAlert(Base):
    __tablename__ = "faculty_period_alerts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    timetable_slot_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("timetable_slots.id"), nullable=False, index=True
    )
    faculty_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id"), nullable=False, index=True
    )
    institution_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("institutions.id"), nullable=False, index=True
    )

    course_code: Mapped[str] = mapped_column(String(20), nullable=False)
    section_id: Mapped[str] = mapped_column(String(36), nullable=False)
    room_id: Mapped[str] = mapped_column(String(36), nullable=True)

    alert_type: Mapped[str] = mapped_column(
        String(20), nullable=False
    )
    trigger_minutes: Mapped[int] = mapped_column(Integer, nullable=False)

    sent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    delivery_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="sent"
    )
    error_message: Mapped[str] = mapped_column(Text, nullable=True)

    session_exists: Mapped[bool | None] = mapped_column(
        nullable=True
    )
    context_data: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )

    timetable_slot = relationship("TimetableSlot")
    faculty = relationship("User")

    __table_args__ = (
        CheckConstraint(
            "alert_type IN ('pre_class_reminder', 'late_start_alert', 'assigned_alert', 'overdue_start_alert', 'admin_escalation')",
            name="ck_period_alerts_type",
        ),
        CheckConstraint(
            "delivery_status IN ('sent', 'failed')",
            name="ck_period_alerts_status",
        ),
    )
