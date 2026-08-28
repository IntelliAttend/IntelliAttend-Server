"""
Pydantic schemas for authentication endpoints
"""

from pydantic import BaseModel

from app.schemas.student_schema import DeviceInfo


class VerifySessionRequest(BaseModel):
    """Firebase ID token + optional device fingerprint for session verification."""

    token: str
    role: str | None = "student"
    device_info: DeviceInfo | None = None


class VerifySessionResponse(BaseModel):
    """
    Session verification result — no tokens issued (Firebase-only auth).

    Status values:
      authenticated         — Login successful
      registration_required — Account pending activation
      device_mismatch       — Wrong device (fingerprint does not match)
      device_missing        — Active account but no registered device
      suspended             — Admin disabled account
    """

    status: str
    auth_status: str | None = None
    error_code: str | None = None
    message: str | None = None  # "not_found" | "pending" | "otp_verified"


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

    email: str | None = None
    otp: str
    user_id: str | None = None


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
    """Basic user profile returned by authentication dependencies."""

    id: str
    user_id: str
    name: str
    email: str
    role: str
    auth_status: str = "pending"
    biometrics_enabled: bool = False
    section_id: str | None = None
    board_id: str | None = None
    room_id: str | None = None
    classroom_id: str | None = None
    institution_id: str | None = None
    department_id: str | None = None
    firebase_uid: str | None = None

    model_config = {"from_attributes": True}


class AuthStatusRequest(BaseModel):
    """Firebase ID token to check registration status — no device binding."""

    token: str


class AuthStatusResponse(BaseModel):
    """Registration status result — lightweight, no tokens issued."""

    auth_status: str
    name: str | None = None
    role: str | None = None
    section_id: str | None = None
    user_id: str | None = None


class RegisterCompleteRequest(BaseModel):
    """Combined registration: verify OTP, set password, bind device, activate."""

    user_id: str
    otp: str
    password: str
    device_info: DeviceInfo


class CheckAccountRequest(BaseModel):
    """Lightweight check after Firebase sign-in — determines if registration is needed."""

    email: str


class CheckAccountResponse(BaseModel):
    """Result of checking account registration status."""

    registered: bool
    auth_status: str
    name: str | None = None
    section_id: str | None = None
