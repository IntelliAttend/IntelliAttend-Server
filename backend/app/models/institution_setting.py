"""Institution settings - typed, scoped, validated.

The platform rule (CONTEXT.md rule 6): *"No free-form settings. Every key has
a schema, a default and a validator."*

Until now that rule had no implementation. There was no settings table, no
registry, and no resolver - only a Mongo-era stub that returned ``{}`` and
discarded writes. So every tenant-specific value was a hardcoded constant in
some module, which is how one school ended up baked into the code.

This module is the implementation:

  * a **registry** of known keys, each with a type, a default and a
    validator (app/core/settings.py);
  * a **table** to store a tenant's override (institution_settings);
  * a **resolver** that walks the scope chain from most specific to least
    specific and returns the first value it finds, falling back to the
    registered default.

A key that is not in the registry cannot be stored. A value that fails its
validator is refused, not silently repaired. There is no way to write a
free-form blob.
"""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    return uuid4().hex


class InstitutionSetting(Base):
    """One tenant's override of one registered setting key."""

    __tablename__ = "institution_settings"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    scope_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="institution",
        index=True,
        comment="institution | campus | department | program | section",
    )
    scope_id: Mapped[str | None] = mapped_column(
        String(40), nullable=True, index=True, comment="The entity the value applies to."
    )
    key: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    value: Mapped[Any] = mapped_column(
        JSONB().with_variant(JSON, "sqlite"),
        nullable=False,
        comment="The stored value, already coerced and validated on write.",
    )
    updated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        Index(
            "uq_institution_settings_scope",
            "institution_id",
            "scope_type",
            "scope_id",
            "key",
            unique=True,
        ),
    )
