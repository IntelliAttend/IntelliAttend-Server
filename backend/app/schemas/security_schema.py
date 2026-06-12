from datetime import datetime
from typing import Any, Dict, Optional

from pydantic import BaseModel, Field


class SecurityEventCreate(BaseModel):
    event_type: str = Field(
        ...,
        pattern=(
            "^("
            "DEVICE_MISMATCH"
            "|SMARTBOARD_SPOOF"
            "|ROOTED_DEVICE"
            "|LOCATION_SPOOF"
            "|UNAUTHORIZED_ACCESS"
            "|ANOMALY_DETECTED_LOW"
            "|ANOMALY_DETECTED"
            "|AUTO_SUSPENSION_HIGH"
            "|AUTO_SUSPENSION_CRITICAL"
            ")$"
        ),
    )
    user_id: Optional[str] = None
    role: Optional[str] = None
    description: str
    metadata: Dict[str, Any] = Field(default_factory=dict)  # device_id, room_id, ip_address etc.
    severity: str = "HIGH"  # LOW, MEDIUM, HIGH, CRITICAL


class SecurityEventResponse(SecurityEventCreate):
    id: str
    timestamp: datetime
    is_resolved: bool = False
    resolved_by: Optional[str] = None
    resolved_at: Optional[datetime] = None


class ForceClearRequest(BaseModel):
    user_id: str
    reason: str = "Authorized device replacement"


class AdminPasswordResetRequest(BaseModel):
    """Request for admin to reset a user's password."""

    user_id: str = Field(..., description="The user's application-level ID (email or roll number).")
    new_password: str = Field(
        ..., min_length=6, description="The new password to set. Must be at least 6 characters (Firebase requirement)."
    )


class RevokeUserSessionRequest(BaseModel):
    """Request body for the manual session revocation admin endpoint."""

    user_id: str = Field(..., description="The user's application-level ID (email or roll number).")
    firebase_uid: str = Field(
        ..., description="The user's Firebase UID — used to set the Redis kill switch."
    )
    reason: str = Field(default="Manual revocation by administrator.")


class RevokeDeviceRequest(BaseModel):
    """Request body for the device-level revocation admin endpoint."""

    user_id: str = Field(..., description="The user's application-level ID (email or roll number).")
    device_fingerprint: str = Field(..., description="The device fingerprint to revoke.")
    reason: str = Field(default="Unauthorized device reported by user.")


class AccountRecoveryRequest(BaseModel):
    """Request body for the admin full-account-recovery endpoint."""

    user_id: str = Field(..., description="The user's application-level ID (email or roll number).")
    reason: str = Field(default="Full account recovery by administrator.")
