from datetime import datetime, timezone

from sqlalchemy import DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class NotificationMetric(Base):
    __tablename__ = "notification_metrics"

    notification_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("notifications.id"), primary_key=True
    )
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id"), nullable=False, index=True
    )
    sent_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ws_delivered: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fcm_sent: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fcm_delivered: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    read_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    ack_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    dismiss_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        nullable=False,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
        onupdate=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
    )
