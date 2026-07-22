"""
Schemas for SmartBoard Secure Authentication (JWT + Refresh Tokens)
Implements Section 3 of SECURE_AUTH_ARCHITECTURE.md
"""

from typing import Optional

from pydantic import BaseModel, Field


class BoardRegisterRequest(BaseModel):
    """SmartBoard registration with OTP verification"""

    fingerprint: str = Field(..., description="Hardware fingerprint (SHA-256)")
    hardware_fingerprint: Optional[str] = Field(None, description="Legacy alias for fingerprint")
    otp: str = Field(..., description="One-time PIN from IT Admin")
    device_name: Optional[str] = Field(None, description="Human-readable device name")
    classroom_id: str = Field(..., description="Target classroom ID")
    metadata: Optional[dict] = Field(default_factory=dict, description="Additional device metadata")


class BoardRegisterResponse(BaseModel):
    """Response after successful registration"""

    status: str = "success"
    board_id: str = Field(..., description="Unique server-side GUID for the device")
    refresh_token: str = Field(..., description="Long-lived secret for token refresh")
    access_token: str = Field(..., description="Short-lived JWT for API access")
    message: str = "Device registered successfully"


class BoardRefreshRequest(BaseModel):
    """Refresh token exchange for new JWT"""

    refresh_token: str = Field(..., description="The refresh token issued during registration")


class BoardRefreshResponse(BaseModel):
    """Response with new access token"""

    status: str = "success"
    access_token: str = Field(..., description="New short-lived JWT")
    refresh_token: Optional[str] = Field(
        None, description="New refresh token (if rotation enabled)"
    )
    expires_in: int = Field(900, description="Token validity in seconds (default 15 min)")


class BoardTokenData(BaseModel):
    """JWT payload for SmartBoard"""

    board_id: str
    fingerprint: Optional[str] = None
    room_id: Optional[str] = None
    type: str = "board_access"
    exp: Optional[int] = None
    jti: Optional[str] = None
