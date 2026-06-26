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

    # Detail-only fields
    firebase_uid: str | None = None
    institution_id: str | None = None
    updated_at: str | None = None


class SmartBoardNotifyRequest(BaseModel):
    title: str = Field(..., description="Notification headline")
    body: str = Field(..., description="Notification message body")
    type: str = Field("info", description="emergency / alert / warning / attendance / system / message / info")
    target_type: str = Field("all", description="all / building / board_ids")
    target_value: str | list[str] | None = Field(None, description="building name or list of board_ids")
    duration_seconds: int | None = Field(None, description="Display duration for overlay/reminder modes. Client default applied when absent.")
