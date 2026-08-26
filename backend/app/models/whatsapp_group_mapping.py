"""
WhatsApp Group Mapping — links a course+section to a WhatsApp group JID.
"""

from datetime import UTC, datetime

from sqlalchemy import Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class WhatsAppGroupMapping(Base):
    """Maps a course section to a WhatsApp group for attendance reports."""

    __tablename__ = "whatsapp_group_mappings"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(String(20), nullable=True)
    course_code: Mapped[str] = mapped_column(String(20), nullable=False)
    section_id: Mapped[str] = mapped_column(String(50), nullable=False)
    group_jid: Mapped[str] = mapped_column(String(128), nullable=False)
    group_name: Mapped[str] = mapped_column(String(200), nullable=True)
    enabled: Mapped[bool] = mapped_column(nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    updated_at: Mapped[datetime] = mapped_column(
        nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (
        Index(
            "ix_wa_group_mapping_course_section",
            "course_code",
            "section_id",
        ),
    )
