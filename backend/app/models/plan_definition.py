"""Editable subscription plan definitions.

The three plan codes remain stable commercial identities; their contents —
modules, quotas and feature flags — are operator-editable data. Absence of a
row means the built-in preset is used, so upgrades never break a tenant.
"""

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class PlanDefinition(Base):
    __tablename__ = "plan_definitions"

    code: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # JSON arrays / objects. Kept as Text so SQLite and PostgreSQL both work.
    modules_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    quotas_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    feature_flags_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
