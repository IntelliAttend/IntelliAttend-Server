from typing import Any, Dict, Optional

from pydantic import BaseModel, Field


class SmartBoardHardwareInfo(BaseModel):
    motherboard_serial: str
    cpu_id: str
    mac_address: str
    os_name: str = "Windows"
    os_version: str
    ram_gb: int
    disk_serial: Optional[str] = None

    brand: Optional[str] = None
    model: Optional[str] = None
    storage_total_gb: Optional[float] = None
    storage_free_gb: Optional[float] = None
    ram_total_gb: Optional[float] = None
    ram_free_gb: Optional[float] = None
    cpu_model: Optional[str] = None
    cpu_cores: Optional[int] = None
    cpu_arch: Optional[str] = None
    screen_size_inch: Optional[float] = None
    screen_resolution: Optional[str] = None
    touch_capable: Optional[bool] = None
    firmware_version: Optional[str] = None
    app_version: Optional[str] = None
    storage_type: Optional[str] = None
    network_wifi_mac: Optional[str] = None
    network_ip: Optional[str] = None


class SmartBoardRegistrationRequest(BaseModel):
    room_id: str
    institution_id: str
    hardware: SmartBoardHardwareInfo


class SmartBoardVerificationRequest(BaseModel):
    room_id: str
    board_id: str  # The SmartBoard identifier (e.g. IASB-4208)


class SmartBoardStatusUpdate(BaseModel):
    status: str  # ACTIVE, FLAGGED, MAINTENANCE
    reason: Optional[str] = None


class SmartBoardTelemetry(BaseModel):
    board_id: str
    cpu_usage_pct: float
    ram_available_mb: int
    uptime_seconds: int
    app_version: str
    network_latency_ms: Optional[float] = None


class SmartBoardLiveScanRequest(BaseModel):
    """
    Live registration attempt directly from the SmartBoard hardware (v5.2).
    Used for RFID, NFC, or manual ID entry on the board itself.
    """

    student_id: str
    session_id: str
    room_id: str
    entry_type: str = "RFID"  # RFID, MANUAL, NFC, BIOMETRIC
    timestamp_ms: int  # SmartBoard local clock (sync with server/time)
    board_id: str  # The SmartBoard identifier (e.g. IASB-4208)
