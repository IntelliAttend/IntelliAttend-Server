from datetime import datetime
from typing import Dict, Optional

from pydantic import BaseModel, Field


class DeviceLoginResponse(BaseModel):
    is_registered: bool
    otp_required: bool = False
    smart_board_id: str
    classroom_id: Optional[str] = None
    otp: Optional[str] = None
    message: Optional[str] = None


class DeviceVerifyOTPRequest(BaseModel):
    smart_board_id: str
    otp: str


class DeviceRegisterCompleteRequest(BaseModel):
    smart_board_id: str
    hardware_id: str = Field(..., description="Hashed hardware ID (e.g., BIOS serial hash)")
    verification_token: str = Field(..., description="Token received after OTP verification")
    metadata: Optional[dict] = Field(
        None,
        description="Comprehensive hardware specs: brand, model, OS, storage, RAM, CPU, screen, firmware, app_version, network, storage_type",
    )


class DeviceSystemMetrics(BaseModel):
    memory_usage_mb: int
    cpu_load_percent: float
    network_latency_ms: int


class DeviceHeartbeatRequest(BaseModel):
    smart_board_id: str
    hardware_id: str
    screen_state: str  # idle | attendance | pre_flight
    uptime_seconds: int
    app_version: str
    system_metrics: DeviceSystemMetrics
    timestamp: datetime


class DeviceRegistration(BaseModel):
    smart_board_id: str
    hardware_id: Optional[str] = None
    room_name: str
    building: str
    department: str
    status: str
    is_registered: bool = False
    registered_at: Optional[datetime] = None
