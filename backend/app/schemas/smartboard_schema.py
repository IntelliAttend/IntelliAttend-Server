from pydantic import BaseModel, Field
from typing import Optional, Dict, Any

class SmartBoardHardwareInfo(BaseModel):
    motherboard_serial: str
    cpu_id: str
    mac_address: str
    os_name: str = "Windows"
    os_version: str
    ram_gb: int
    disk_serial: Optional[str] = None

class SmartBoardRegistrationRequest(BaseModel):
    room_id: str
    institution_id: str
    hardware: SmartBoardHardwareInfo

class SmartBoardVerificationRequest(BaseModel):
    room_id: str
    device_hash: str # The computed hardware signature

class SmartBoardStatusUpdate(BaseModel):
    status: str # ACTIVE, FLAGGED, MAINTENANCE
    reason: Optional[str] = None

class SmartBoardTelemetry(BaseModel):
    device_hash: str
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
    entry_type: str = "RFID" # RFID, MANUAL, NFC, BIOMETRIC
    timestamp_ms: int        # SmartBoard local clock (sync with server/time)
    device_hash: str         # The hardware fingerprint for zero-trust verification
