"""Which authority personas exist in one institution.

`role_capabilities` stores capability overrides; this table stores the role
topology itself. A persona marked absent contributes no capabilities of its
own — they roll up to the nearest active ancestor (ultimately the principal),
so an institution with a single authority concentrates every capability there.

No row means "present": institutions that never configured a structure keep
today's behaviour.
"""

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class InstitutionPersona(Base):
    __tablename__ = "institution_persona_presence"

    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    persona: Mapped[str] = mapped_column(String(30), primary_key=True)
    present: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
