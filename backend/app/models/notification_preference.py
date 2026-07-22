from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class NotificationPreference(Base):
    __tablename__ = "notification_preferences"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id"), nullable=False, index=True
    )
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id"), nullable=False
    )
    channel: Mapped[str] = mapped_column(String(10), nullable=False)
    priority_min: Mapped[str] = mapped_column(String(3), nullable=False, default="P3")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        nullable=False,
        default=lambda: datetime.now(timezone.utc).replace(tzinfo=None),
    )

    __table_args__ = (
        CheckConstraint(
            "channel IN ('ws','fcm','email')",
            name="ck_preferences_channel",
        ),
        CheckConstraint(
            "priority_min IN ('P1','P2','P3')",
            name="ck_preferences_priority_min",
        ),
        UniqueConstraint("user_id", "channel", name="uq_preferences_user_channel"),
    )
