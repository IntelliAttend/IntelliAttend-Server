"""
Pydantic schemas for authentication endpoints
"""

from datetime import datetime

from pydantic import BaseModel, EmailStr, Field

from app.schemas.student_schema import DeviceInfo, SecurityMetadata


class LoginRequest(BaseModel):
    """Login credentials"""

    email: str  # Strictly Email ID as per v3.2
    password: str
    user_id: str | None = None  # Optional/Legacy
    device_id: str | None = None
    device_fingerprint: str | None = None


class ForgotPasswordRequest(BaseModel):
    """Request for password reset"""

    email: str
    user_id: str | None = None


class ResetPasswordRequest(BaseModel):
    """Request to reset password with token"""

    token: str
    new_password: str


class ForgotUsernameRequest(BaseModel):
    """Request for username recovery"""

    email: str


class OTPVerifyRequest(BaseModel):
    """Request to verify 6-digit PIN"""

    email: str
    otp: str
    user_id: str | None = None


class FirebaseLoginRequest(BaseModel):
    """Firebase Login request with Device verification"""

    token: str
    role: str | None = "student"
    device_info: DeviceInfo | None = None


class FirebaseIdentityRegistration(BaseModel):
    """Seamless Firebase Identity onboarding with hardware binding"""

    token: str  # Firebase ID Token
    role: str  # 'student' or 'faculty'
    password: str | None = None  # Optional password for dual-auth
    device_info: DeviceInfo
    security_metadata: SecurityMetadata | None = None


class TokenResponse(BaseModel):
    """JWT token response"""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int  # seconds
    user: dict | None = None


class TokenRefreshRequest(BaseModel):
    """Refresh token request"""

    refresh_token: str


class UserProfile(BaseModel):
    """Basic user profile"""

    id: str  # Changed from int to str for Firestore IDs
    user_id: str  # student_id or faculty_id
    name: str
    email: str
    role: str
    biometrics_enabled: bool = False
    section_id: str | None = None

    model_config = {"from_attributes": True}


# ──────────────────────────────────────────────────────────────────────────
# Phase 1 — Token-based post-login (no password ever crosses our wire).
# ──────────────────────────────────────────────────────────────────────────


class PostLoginRequest(BaseModel):
    """
    Token-based login confirmation. The client has already signed in to
    Firebase Auth locally and obtained an ID token; this endpoint verifies
    the token cryptographically and runs IntelliAttend's policy decisions
    (device binding, last-login-wins, attendance cooldown).
    """

    id_token: str = Field(..., description="Firebase ID token from the signed-in client")
    device_id: str | None = Field(None, description="Persistent device identifier")
    device_fingerprint: str | None = Field(None, description="Hardware-derived fingerprint hash")


class AttendanceLock(BaseModel):
    """
    Device-swap cooldown state. Exposed to clients so the dashboard / scanner
    can render the locked state without reading the raw user doc directly.
    """

    locked_until: datetime | None = None
    reason: str | None = None  # DEVICE_SWAP | ADMIN | None
    set_at: datetime | None = None


class PostLoginResponse(BaseModel):
    """
    Server response after token-based login.

    `needs_registration` mirrors the legacy /login-or-onboard contract:
      true  → device not yet bound, client must run the OTP / registration flow
      false → device bound (or just bound during this call), client proceeds
              to dashboard

    `device_swapped` is True when this call replaced a previously-registered
    device. The client should treat this as a soft warning and may surface
    "Welcome back on your new device — attendance is locked for 48h" UX.

    `attendance_lock` carries the cooldown state if one is active. The client
    should NOT trust this for enforcement — the server enforces at scan time.
    The field exists so the UI can render an accurate countdown without a
    second round trip.
    """

    success: bool = True
    needs_registration: bool = False
    device_swapped: bool = False
    firebase_uid: str | None = None
    email: str | None = None
    user: dict | None = None
    attendance_lock: AttendanceLock | None = None
