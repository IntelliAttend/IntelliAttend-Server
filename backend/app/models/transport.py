"""Transport domain models — bus attendance MVP (milestone M1).

Design contract: ../TRANSPORT_ARCHITECTURE.md §4, docs/PROTOCOL.md
in IntelliAttend-BusUnit. Deliberately minimal:

- bus_devices: pairing-secret auth (device_uid + sha256 hash), no
  Firebase (unlike SmartBoards) — ESP32/phone clients are fleets not users.
- bus_trips: ACTIVE/COMPLETED only for M1 (SCHEDULED lands with the
  scheduling feature; no premature state machine).
- bus_boardings: UniqueConstraint(trip_id, card_uid) — tap dedupe is
  the CONTRACT (replayed offline taps must never double-charge).
- bus_positions: append-only, source-tagged ("phone" | "device");
  phone GPS is authoritative for M1 (ESP32 has no GPS hardware).

Timestamp discipline (AGENTS.md, migrations 0040/0041 history):
UTCDateTime columns everywhere; device-supplied epoch seconds of 0
means "unknown" and is stored as NULL — the server stamps received_at
itself instead of trusting unsynced devices.
"""

from datetime import UTC, datetime

from sqlalchemy import BigInteger, Double, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UTCDateTime

# SQLite (local dev) autoincrements only Integer PKs; Postgres IDENTITY
# handles BigInteger. Variant keeps both backends correct.
BigIntegerPK = BigInteger().with_variant(Integer, "sqlite")


class BusDevice(Base):
    __tablename__ = "bus_devices"

    id: Mapped[int] = mapped_column(BigIntegerPK, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    device_uid: Mapped[str] = mapped_column(
        String(48), unique=True, nullable=False, index=True
    )  # "bus-<last 3 MAC octets>", stable across Wi-Fi restarts
    pairing_secret_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    label: Mapped[str | None] = mapped_column(
        String(80), nullable=True
    )  # ops label, e.g. "Route 12A pilot unit" — never student data
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    active_trip_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("bus_trips.id", ondelete="SET NULL"),
        nullable=True,
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(
        UTCDateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class BusTrip(Base):
    __tablename__ = "bus_trips"

    id: Mapped[int] = mapped_column(BigIntegerPK, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    device_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("bus_devices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="ACTIVE"
    )  # MVP states; scheduling adds SCHEDULED later
    started_at: Mapped[datetime] = mapped_column(
        UTCDateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        UTCDateTime(timezone=True), nullable=True
    )


class BusBoarding(Base):
    __tablename__ = "bus_boardings"
    __table_args__ = (
        UniqueConstraint("trip_id", "card_uid", name="uq_boardings_trip_card"),
    )

    id: Mapped[int] = mapped_column(BigIntegerPK, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    trip_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("bus_trips.id", ondelete="CASCADE"), nullable=False, index=True
    )
    card_uid: Mapped[str] = mapped_column(
        String(32), nullable=False, index=True
    )  # UID ONLY — student identity stays in the mapping tables/parent app
    direction: Mapped[str] = mapped_column(
        String(8), nullable=False, default="IN"
    )  # IN = boarded, OUT = alighted
    detected_at_utc: Mapped[datetime | None] = mapped_column(
        UTCDateTime(timezone=True), nullable=True
    )  # device epoch, NULL when unsynced (epoch 0)
    device_generated_at_ms: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True
    )  # monotonic millis, replay-order hint
    received_at: Mapped[datetime] = mapped_column(
        UTCDateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        index=True,
    )


class BusTapEvent(Base):
    """Append-only tap EVENT log — the geotagged history that
    bus_boardings cannot be: the boardings table is an upsert (one row
    per card per trip, IN flips to OUT), so entry and exit would share
    one location. Here every real tap keeps its own lat/lng.

    Replay contract: only taps answered "boarded"/"alighted" append an
    event; "duplicate" replays (offline queue flushes) return early in
    TransportService.record_tap and never reach this table — offline
    replays stay idempotent. UID only (AGENTS rule 1)."""

    __tablename__ = "bus_tap_events"

    id: Mapped[int] = mapped_column(BigIntegerPK, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    trip_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("bus_trips.id", ondelete="CASCADE"), nullable=False, index=True
    )
    device_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("bus_devices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    card_uid: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    direction: Mapped[str] = mapped_column(String(8), nullable=False)  # IN | OUT
    lat: Mapped[float | None] = mapped_column(Double, nullable=True)
    lng: Mapped[float | None] = mapped_column(Double, nullable=True)
    detected_at_utc: Mapped[datetime | None] = mapped_column(
        UTCDateTime(timezone=True), nullable=True
    )
    received_at: Mapped[datetime] = mapped_column(
        UTCDateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        index=True,
    )


class BusPosition(Base):
    __tablename__ = "bus_positions"

    id: Mapped[int] = mapped_column(BigIntegerPK, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    device_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("bus_devices.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    trip_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("bus_trips.id", ondelete="SET NULL"), nullable=True
    )
    source: Mapped[str] = mapped_column(String(12), nullable=False, default="phone")
    lat: Mapped[float] = mapped_column(Double, nullable=False)
    lng: Mapped[float] = mapped_column(Double, nullable=False)
    speed_kph: Mapped[float | None] = mapped_column(Double, nullable=True)
    hdop: Mapped[float | None] = mapped_column(Double, nullable=True)
    sats: Mapped[int | None] = mapped_column(Integer, nullable=True)
    recorded_at_utc: Mapped[datetime | None] = mapped_column(
        UTCDateTime(timezone=True), nullable=True
    )
    received_at: Mapped[datetime] = mapped_column(
        UTCDateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
