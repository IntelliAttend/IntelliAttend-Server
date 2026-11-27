"""RFID credential, assignment and adaptive-access domain.

The chip UID is the physical truth at a reader; our registry maps it to a person
through a time-bounded assignment. Zones and policies make the core independent
of any particular surface (attendance, transport, library, lab, room, gate).
No UIDs are written to the chip (D3); no rows are hard-deleted (D7).
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UTCDateTime

BigIntegerPK = BigInteger().with_variant(Integer, "sqlite")


class RfidPhysicalCard(Base):
    """A physical card in inventory. ``uid`` is globally unique across tenants."""

    __tablename__ = "rfid_physical_cards"

    id: Mapped[int] = mapped_column(BigIntegerPK, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    uid: Mapped[str] = mapped_column(String(32), nullable=False, unique=True, index=True)
    uid_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    technology: Mapped[str] = mapped_column(String(30), nullable=False, default="MIFARE")
    printed_serial: Mapped[str | None] = mapped_column(String(50), nullable=True)
    batch: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    vendor: Mapped[str | None] = mapped_column(String(100), nullable=True)
    # IN_STOCK | ASSIGNED | ACTIVE | SUSPENDED | LOST | DAMAGED | RETURNED | BLOCKED | RETIRED | DESTROYED
    state: Mapped[str] = mapped_column(String(20), nullable=False, default="IN_STOCK", index=True)
    acquired_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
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


class RfidAssignment(Base):
    """One binding of a physical card to a person. History rows are retained."""

    __tablename__ = "rfid_assignments"
    __table_args__ = (
        Index(
            "uq_rfid_assignment_active_physical",
            "physical_card_id",
            unique=True,
            postgresql_where=text("state = 'ACTIVE'"),
            sqlite_where=text("state = 'ACTIVE'"),
        ),
        Index(
            "uq_rfid_assignment_active_person",
            "person_id",
            unique=True,
            postgresql_where=text("state = 'ACTIVE'"),
            sqlite_where=text("state = 'ACTIVE'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigIntegerPK, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    physical_card_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("rfid_physical_cards.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    card_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("id_cards.id", ondelete="SET NULL"), nullable=True, index=True
    )
    person_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    person_role: Mapped[str] = mapped_column(String(30), nullable=False)
    # CREATED | ACTIVE | RELEASED
    state: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE", index=True)
    assigned_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )
    assigned_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    released_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    release_reason: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )


class RfidUidBlacklist(Base):
    """A blocked UID. Kept forever so a retired chip cannot be silently reused."""

    __tablename__ = "rfid_uid_blacklist"
    __table_args__ = (
        UniqueConstraint(
            "institution_id", "uid", name="uq_rfid_uid_blacklist_tenant_uid"
        ),
    )

    id: Mapped[int] = mapped_column(BigIntegerPK, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    uid: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    uid_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    reason: Mapped[str] = mapped_column(String(100), nullable=False)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )


class RfidCardEvent(Base):
    """Append-only audit of every lifecycle transition. No update/delete path."""

    __tablename__ = "rfid_card_events"

    id: Mapped[int] = mapped_column(BigIntegerPK, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    physical_card_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    assignment_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    card_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    person_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    actor: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    before_state: Mapped[str | None] = mapped_column(String(20), nullable=True)
    after_state: Mapped[str | None] = mapped_column(String(20), nullable=True)
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=lambda: datetime.now(UTC), index=True
    )


class RfidZone(Base):
    """An access surface as data: attendance, transport, library, lab, room, gate."""

    __tablename__ = "rfid_zones"
    __table_args__ = (UniqueConstraint("institution_id", "code", name="uq_rfid_zone_code"),)

    id: Mapped[int] = mapped_column(BigIntegerPK, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    zone_type: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    location: Mapped[str | None] = mapped_column(String(120), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime,
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class RfidReader(Base):
    """A reader device. Auth mirrors bus devices: pairing secret, never a user login."""

    __tablename__ = "rfid_readers"

    id: Mapped[int] = mapped_column(BigIntegerPK, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    device_uid: Mapped[str] = mapped_column(String(48), nullable=False, unique=True, index=True)
    pairing_secret_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[str | None] = mapped_column(String(80), nullable=True)
    zone_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("rfid_zones.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # ACTIVE | DISABLED
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE", index=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime,
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class RfidAccessPolicy(Base):
    """Versioned, immutable zone rules with an effective date range (P5)."""

    __tablename__ = "rfid_access_policies"
    __table_args__ = (UniqueConstraint("zone_id", "version", name="uq_rfid_policy_zone_version"),)

    id: Mapped[int] = mapped_column(BigIntegerPK, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    zone_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("rfid_zones.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    allowed_roles: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)
    allowed_person_ids: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)
    days_of_week: Mapped[list[Any] | None] = mapped_column(JSON, nullable=True)
    allowed_from: Mapped[str | None] = mapped_column(String(5), nullable=True)  # "HH:MM"
    allowed_until: Mapped[str | None] = mapped_column(String(5), nullable=True)
    require_active_card: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    effective_from: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    effective_until: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )


class RfidTapEvent(Base):
    """Generic append-only tap/decision ledger shared by every surface."""

    __tablename__ = "rfid_tap_events"
    __table_args__ = (
        Index("ix_rfid_tap_events_tenant_uid_time", "institution_id", "uid", "received_at"),
        Index(
            "uq_rfid_tap_dedupe",
            "institution_id",
            "dedupe_key",
            unique=True,
            postgresql_where=text("dedupe_key IS NOT NULL"),
            sqlite_where=text("dedupe_key IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigIntegerPK, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    reader_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("rfid_readers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    zone_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("rfid_zones.id", ondelete="SET NULL"), nullable=True, index=True
    )
    uid: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    uid_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    person_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    card_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    decision: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    reason: Mapped[str] = mapped_column(String(50), nullable=False)
    context: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    # DEVICE | SIMULATED — simulated taps are never mixed with real reader events.
    source: Mapped[str] = mapped_column(String(20), nullable=False, default="DEVICE", index=True)
    dedupe_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    occurred_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=lambda: datetime.now(UTC), index=True
    )
