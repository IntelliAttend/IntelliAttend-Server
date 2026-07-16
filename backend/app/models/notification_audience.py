from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class NotificationAudience(Base):
    __tablename__ = "notification_audience"

    notification_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("notifications.id"), primary_key=True
    )
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id"), nullable=False
    )
    target_spec: Mapped[dict] = mapped_column(JSON, nullable=True)
    total_count: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=True)
    snapshot_taken_at: Mapped[datetime] = mapped_column(
        nullable=False,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
    )


class NotificationAudienceMember(Base):
    __tablename__ = "notification_audience_members"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True
    )
    notification_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("notifications.id"), nullable=False
    )
    user_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id"), nullable=False
    )
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id"), nullable=True
    )
