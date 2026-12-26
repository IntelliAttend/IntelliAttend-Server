"""Logical identity-card domain.

Three objects, one engine (see C:\\Dev\\todolist.Md, D2):

* ``IdCardTemplate`` — a pre-designed, institution-scoped template.
* ``IdCardOrder`` — a person's "booking" of a template plus customisation.
* ``IdCardDomain`` — the issued logical card: printed number, validity,
  immutable data snapshot and the artifact reference for printing.

The physical RFID credential and its assignment live in ``app.models.rfid``.
Nothing here stores a chip UID: identity and plastic are separate concerns.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UTCDateTime

# SQLite autoincrements only Integer PKs; Postgres uses BigInteger identity.
BigIntegerPK = BigInteger().with_variant(Integer, "sqlite")


class IdCardTemplate(Base):
    """A pre-designed card template. Templates are data, never per-tenant code."""

    __tablename__ = "id_card_templates"
    __table_args__ = (
        UniqueConstraint("institution_id", "code", "version", name="uq_id_card_template_code_version"),
    )

    id: Mapped[int] = mapped_column(BigIntegerPK, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # student_floral | student_vehicles | professional | ...
    audience: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    preview_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    palette: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    field_layout: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)
    animation_preset: Mapped[str | None] = mapped_column(String(50), nullable=True)
    # Data-driven design document copied from a published platform version.
    # Null on legacy hardcoded themes, which keep their existing renderer.
    design: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    enabled: Mapped[bool] = mapped_column(nullable=False, default=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime,
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class IdCardOrder(Base):
    """A card order: template + person + customisation (the "dress order")."""

    __tablename__ = "id_card_orders"

    id: Mapped[int] = mapped_column(BigIntegerPK, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    template_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("id_card_templates.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    person_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    person_role: Mapped[str] = mapped_column(String(30), nullable=False)
    customisation: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    animation_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    id_code: Mapped[str] = mapped_column(String(50), nullable=False, unique=True, index=True)
    # ORDERED -> PRODUCED -> ISSUED -> CANCELLED
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ORDERED", index=True)
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="MANUAL")
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime,
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class IdCardDomain(Base):
    """The issued logical card. Named ``IdCardDomain`` to avoid the module name."""

    __tablename__ = "id_cards"
    __table_args__ = (
        UniqueConstraint("institution_id", "card_number", name="uq_id_cards_card_number"),
    )

    id: Mapped[int] = mapped_column(BigIntegerPK, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("id_card_orders.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    person_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    person_role: Mapped[str] = mapped_column(String(30), nullable=False)
    card_number: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    # ISSUED -> ACTIVE -> EXPIRED | REPLACED | REVOKED
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ISSUED", index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    valid_from: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    valid_until: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    data_snapshot: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    artifact_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime,
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
