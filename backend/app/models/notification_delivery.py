from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class NotificationDelivery(Base):
    __tablename__ = "notification_deliveries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id"), nullable=False, index=True
    )
    notification_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("notifications.id"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id"), nullable=False, index=True
    )
    channels: Mapped[list] = mapped_column(JSON, nullable=True)
    ws_status: Mapped[str] = mapped_column(String(10), nullable=True, default="pending")
    fcm_status: Mapped[str] = mapped_column(String(10), nullable=True, default="pending")
    board_status: Mapped[str] = mapped_column(String(10), nullable=True, default="pending")
    acknowledged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    acknowledged_at: Mapped[datetime] = mapped_column(nullable=True)
    read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    read_at: Mapped[datetime] = mapped_column(nullable=True)
    dismissed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    dismissed_at: Mapped[datetime] = mapped_column(nullable=True)
    first_delivered_at: Mapped[datetime] = mapped_column(nullable=True)
    error: Mapped[str] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        nullable=False,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
    )

    __table_args__ = (
        CheckConstraint(
            "ws_status IN ('pending','delivered','failed')",
            name="ck_deliveries_ws_status",
        ),
        CheckConstraint(
            "fcm_status IN ('pending','delivered','failed')",
            name="ck_deliveries_fcm_status",
        ),
        CheckConstraint(
            "board_status IN ('pending','delivered','failed')",
            name="ck_deliveries_board_status",
        ),
    )
