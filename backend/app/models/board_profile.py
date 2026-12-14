from datetime import UTC, datetime, timezone

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    SmallInteger,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class BoardProfile(Base):
    __tablename__ = "board_profiles"

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True
    )
    user_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    room_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("rooms.id", ondelete="SET NULL"), nullable=True
    )
    section_id: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("sections.id", ondelete="SET NULL"), nullable=True
    )
    device_name: Mapped[str] = mapped_column(String(150), nullable=True)
    hardware_fingerprint: Mapped[str] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    last_heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    last_telemetry_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    app_version: Mapped[str] = mapped_column(String(20), nullable=True)
    screen_state: Mapped[str] = mapped_column(String(30), nullable=True)
    hardware_details: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    # OS & System
    os_name: Mapped[str | None] = mapped_column(String(50), nullable=True)
    os_version: Mapped[str | None] = mapped_column(String(100), nullable=True)
    firmware_version: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # Hardware Identity
    brand: Mapped[str | None] = mapped_column(String(50), nullable=True)
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    motherboard_serial: Mapped[str | None] = mapped_column(String(100), nullable=True)
    disk_serial: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # CPU
    cpu_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    cpu_model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    cpu_cores: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    cpu_arch: Mapped[str | None] = mapped_column(String(20), nullable=True)

    # Memory
    ram_gb: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    ram_total_gb: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Storage
    storage_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    storage_total_gb: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Network
    mac_address: Mapped[str | None] = mapped_column(String(20), nullable=True)
    network_wifi_mac: Mapped[str | None] = mapped_column(String(20), nullable=True)
    network_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)

    # Display
    screen_resolution: Mapped[str | None] = mapped_column(String(20), nullable=True)
    screen_size_inch: Mapped[float | None] = mapped_column(Float, nullable=True)
    touch_capable: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    # Last-known telemetry
    cpu_load_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    memory_usage_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    storage_free_gb: Mapped[float | None] = mapped_column(Float, nullable=True)
    ram_free_gb: Mapped[float | None] = mapped_column(Float, nullable=True)
    network_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    user = relationship("User", back_populates="board_profile")
    room = relationship("Room", back_populates="boards")
