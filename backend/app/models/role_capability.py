"""Per-persona functionality control, per tenant.

`role_capabilities` stores overrides only: one row per (institution, persona,
capability) where the operator has explicitly switched a functionality on or
off for that person-type. Absent rows mean "follow the template default".
The platform edits this; the tenant's login resolves it via me/capabilities.
"""

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class RoleCapability(Base):
    __tablename__ = "role_capabilities"

    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    persona: Mapped[str] = mapped_column(String(30), primary_key=True)
    capability: Mapped[str] = mapped_column(String(60), primary_key=True)
    allowed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    updated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
