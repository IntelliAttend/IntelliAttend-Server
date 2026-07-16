from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class NotificationMaster(Base):
    __tablename__ = "notifications"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    source_type: Mapped[str] = mapped_column(String(20), nullable=False)
    notification_type: Mapped[str] = mapped_column(String(20), nullable=False)
    priority: Mapped[str] = mapped_column(String(3), nullable=False, default="P3")
    severity: Mapped[int] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")
    title: Mapped[str] = mapped_column(String(255), nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=True)
    target_spec: Mapped[dict] = mapped_column(JSON, nullable=True)
    audience_count: Mapped[int] = mapped_column(Integer, nullable=True)
    audience_hash: Mapped[str] = mapped_column(String(64), nullable=True)
    requires_acknowledgement: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    created_by: Mapped[str] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        nullable=False,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
    )
    updated_at: Mapped[datetime] = mapped_column(
        nullable=False,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        onupdate=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
    )
    scheduled_at: Mapped[datetime] = mapped_column(nullable=True)
    expires_at: Mapped[datetime] = mapped_column(nullable=True)

    __table_args__ = (
        CheckConstraint(
            "source_type IN ('admin','system','attendance','academic','placement','emergency')",
            name="ck_notifications_source_type",
        ),
        CheckConstraint(
            "notification_type IN ('broadcast','emergency','attendance','academic','placement','system','chat')",
            name="ck_notifications_notification_type",
        ),
        CheckConstraint(
            "priority IN ('P0','P1','P2','P3')",
            name="ck_notifications_priority",
        ),
        CheckConstraint(
            "status IN ('DRAFT','SCHEDULED','DISPATCHING','ACTIVE','EXPIRED','ARCHIVED')",
            name="ck_notifications_status",
        ),
    )
