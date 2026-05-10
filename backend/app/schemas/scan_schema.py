"""
Scan v2 Schemas — Student QR Validation Fast-Path.

The student phone is a Zero-Knowledge Transporter — it carries only:
  {identity (via JWT), GPS, device_fingerprint}

The server does all cryptographic TOTP math and Trust Engine evaluation.
"""

from pydantic import BaseModel, Field


class ScanV2Request(BaseModel):
    session_id: str = Field(..., description="Active session ID")
    qr_token: str = Field(..., description="Signed timestamp payload: unix_seconds|HMAC-SHA256(session_secret, unix_seconds)")
    gps_lat: float = Field(..., ge=-90, le=90, description="Student GPS latitude")
    gps_lng: float = Field(..., ge=-180, le=180, description="Student GPS longitude")
    gps_accuracy: float | None = Field(None, ge=0, description="GPS accuracy in meters")
    device_fingerprint: str = Field(..., description="Hardware-derived device fingerprint")
    is_mocked: bool = Field(False, description="Device integrity check — true if compromised")
    client_timestamp_ms: int | None = Field(
        None, description="Client-side capture timestamp for clock drift analysis"
    )


class ScanV2Response(BaseModel):
    status: str = Field(
        ...,
        description="present | already_present | rejected",
    )
    student_id: str
    trust_score: int = Field(default=0, ge=0, le=100)
    message: str = ""
