from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class SmartBoardResponse(BaseModel):
    board_id: str
    name: str | None = None
    email: str | None = None
    room_id: str | None = None
    room_number: str | None = None
    building: str | None = None
    floor: str | None = None
    device_name: str | None = None
    status: str = "unknown"
    auth_status: str | None = None
    is_active: bool = True
    institution_name: str | None = None
    last_heartbeat_at: str | None = None
    last_telemetry_at: str | None = None
    app_version: str | None = None
    screen_state: str | None = None
    created_at: str | None = None

    # Hardware identity
    hardware_fingerprint: str | None = None
    brand: str | None = None
    model: str | None = None
    motherboard_serial: str | None = None
    disk_serial: str | None = None

    # OS & firmware
    os_name: str | None = None
    os_version: str | None = None
    firmware_version: str | None = None

    # CPU
    cpu_id: str | None = None
    cpu_model: str | None = None
    cpu_cores: int | None = None
    cpu_arch: str | None = None

    # Memory
    ram_gb: int | None = None
    ram_total_gb: float | None = None

    # Storage
    storage_type: str | None = None
    storage_total_gb: float | None = None

    # Network
    mac_address: str | None = None
    network_wifi_mac: str | None = None
    network_ip: str | None = None

    # Display
    screen_resolution: str | None = None
    screen_size_inch: float | None = None
    touch_capable: bool | None = None

    # Live telemetry
    cpu_load_percent: float | None = None
    memory_usage_mb: int | None = None
    storage_free_gb: float | None = None
    ram_free_gb: float | None = None
    network_latency_ms: int | None = None

    # Host security posture
    security_risk_level: str | None = None
    av_product: str | None = None
    av_enabled: bool | None = None
    av_up_to_date: bool | None = None
    secure_boot: bool | None = None
    firewall_enabled: bool | None = None
    security_checked_at: str | None = None

    # Detail-only fields
    firebase_uid: str | None = None
    institution_id: str | None = None
    updated_at: str | None = None

    # Live status (enriched from Redis heartbeat)
    live: bool = False

    # Update status (detail-only)
    last_update_version: str | None = None
    last_update_status: str | None = None
    last_updated_at: str | None = None


class BoardUpdateLogEntry(BaseModel):
    id: int
    current_version: str
    previous_version: str | None = None
    status: str
    stable_startups: int = 0
    rollback_count: int = 0
    recorded_at: str


class BoardUpdateHistoryResponse(BaseModel):
    board_id: str
    entries: list[BoardUpdateLogEntry]


class ProvisionSmartBoardRequest(BaseModel):
    room_id: str = Field(..., description="Room/classroom to assign the board to")
    device_name: str | None = Field(None, max_length=150, description="Friendly device name")


class ProvisionSmartBoardResponse(BaseModel):
    board_id: str
    email: str
    temporary_password: str
    device_name: str | None = None
    room_id: str | None = None
    room_number: str | None = None
    building: str | None = None


class ReassignBoardRequest(BaseModel):
    room_id: str = Field(..., description="New room ID to assign the board to")


class SmartBoardNotifyRequest(BaseModel):
    title: str = Field(..., description="Notification headline")
    body: str = Field(..., description="Notification message body")
    type: str = Field(
        "info", description="emergency / alert / warning / attendance / system / message / info"
    )
    priority: str = Field(
        "P3",
        description="P0 (emergency/full_screen) / P1 (alert/overlay) / P2 (warning/reminder) / P3 (info/default)",
    )
    display_mode: str = Field("default", description="full_screen / overlay / reminder / default")
    target_type: str = Field("all", description="all / building / board_ids")
    target_value: str | list[str] | None = Field(
        None, description="building name or list of board_ids"
    )
    duration_seconds: int | None = Field(
        None,
        description="Display duration for overlay/reminder modes. Client default applied when absent.",
    )
    requires_acknowledgement: bool = Field(
        False, description="Whether the board user must acknowledge"
    )
    location: str | None = Field(None, description="P0 emergency: location description")
    safe_exit: str | None = Field(None, description="P0 emergency: safe exit route")
    assembly_point: str | None = Field(None, description="P0 emergency: assembly point")
    precautionary_steps: list[str] | None = Field(
        None, description="P0 emergency: precautionary steps"
    )


class BoardCommandRequest(BaseModel):
    command: str = Field(..., description="shutdown / restart / cancel_shutdown")
    delay_seconds: int = Field(
        60, ge=5, le=600, description="Countdown seconds before execution (5–600)"
    )
    reason: str = Field("", description="Human-readable reason shown on the SmartBoard display")
