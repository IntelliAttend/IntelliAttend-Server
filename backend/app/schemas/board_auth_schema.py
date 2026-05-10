"""
Schemas for SmartBoard Secure Authentication (JWT + Refresh Tokens)
Implements Section 3 of SECURE_AUTH_ARCHITECTURE.md
"""

from pydantic import BaseModel, Field, field_validator
from typing import Optional


class BoardOtpRequest(BaseModel):
    """Step 1: Request administrative OTP for SmartBoard registration"""
    classroom_id: str = Field(..., description="Target classroom ID (e.g. CSE-45)")


class BoardRegisterRequest(BaseModel):
    """Step 2: Complete registration with OTP verification"""
    classroom_id: str = Field(..., description="Target classroom ID")
    otp: str = Field(..., min_length=6, max_length=6, description="6-digit OTP from IT Admin")
    hardware_fingerprint: str = Field(..., description="SHA-256 hardware fingerprint from device")
    device_name: Optional[str] = Field(None, description="Human-readable device display name")
    metadata: Optional[dict] = Field(default_factory=dict, description="Additional device metadata")

    @field_validator("hardware_fingerprint")
    @classmethod
    def validate_fingerprint(cls, v: str) -> str:
        if not v or len(v) < 8:
            raise ValueError("hardware_fingerprint must be a non-empty SHA-256 hash")
        return v


class BoardRegisterResponse(BaseModel):
    """Response after successful registration"""
    status: str = "success"
    board_id: str
    classroom_id: str
    refresh_token: str
    access_token: str
    message: str = "Device registered successfully"


class BoardRefreshRequest(BaseModel):
    """Exchange refresh token for new access token"""
    refresh_token: str = Field(..., description="The refresh token issued during registration")


class BoardRefreshResponse(BaseModel):
    """Response with new access token and optional rotated refresh token"""
    status: str = "success"
    access_token: str
    refresh_token: Optional[str] = Field(None, description="New refresh token (if rotation enabled)")
    expires_in: int = Field(900, description="Token validity in seconds")


class BoardTelemetryRequest(BaseModel):
    """Phase 1: Proactive hardware telemetry (Daily Boot)"""
    wifi_signal_dbm: int = Field(..., description="Wi-Fi Signal Strength in dBm")
    storage_gb: float = Field(..., description="Available storage in GB")
    app_version: str = Field(..., description="Currently installed SmartBoard app version")


class PreFlightSlotVerification(BaseModel):
    """Slot details for SmartBoard UI verification"""
    subject_id: str
    subject_name: str
    faculty_id: str
    faculty_name: str


class PreFlightResponse(BaseModel):
    """Phase 2: Per-session warm-up and clock sync"""
    status: str = "ready"
    server_timestamp: int = Field(..., description="Server Unix timestamp in milliseconds")
    pre_allocated_session_id: str = Field(..., description="Deterministic session ID for zero-latency ignition")
    slot_verification: PreFlightSlotVerification
