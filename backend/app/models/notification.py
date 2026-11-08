from datetime import UTC, datetime

from sqlalchemy import JSON, Boolean, Column, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import relationship

from app.models.base import Base


class StoredNotification(Base):
    __tablename__ = "stored_notifications"

    id = Column(String(36), primary_key=True)
    institution_id = Column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    user_id = Column(String(128), ForeignKey("users.id"), nullable=False, index=True)
    notification_id = Column(String(36), ForeignKey("notifications.id"), nullable=True, index=True)
    type = Column(String(50), nullable=False, default="info")
    priority = Column(String(3), nullable=True)
    notification_type = Column(String(20), nullable=True)
    severity = Column(Integer, nullable=True)
    requires_acknowledgement = Column(Boolean, default=False, nullable=False)
    acknowledged = Column(Boolean, default=False, nullable=False)
    acknowledged_at = Column(DateTime(timezone=True), nullable=True)
    dismissed = Column(Boolean, default=False, nullable=False)
    dismissed_at = Column(DateTime(timezone=True), nullable=True)
    event_id = Column(String(36), nullable=True, index=True)
    title = Column(String(255), nullable=True)
    body = Column(Text, nullable=True)
    data = Column(JSON, nullable=True)
    read = Column(Boolean, default=False, nullable=False)
    read_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False)

    user = relationship("User", back_populates="notifications")
