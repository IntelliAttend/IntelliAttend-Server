from datetime import UTC, datetime
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String, Text, JSON
from sqlalchemy.orm import relationship

from app.models.base import Base


class StoredNotification(Base):
    __tablename__ = "stored_notifications"

    id = Column(String(36), primary_key=True)
    user_id = Column(String(128), ForeignKey("users.id"), nullable=False, index=True)
    type = Column(String(50), nullable=False, default="info")
    title = Column(String(255), nullable=True)
    body = Column(Text, nullable=True)
    data = Column(JSON, nullable=True)
    read = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(UTC), nullable=False)

    user = relationship("User", back_populates="notifications")
