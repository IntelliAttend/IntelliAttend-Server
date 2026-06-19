"""
Pydantic schemas for authentication endpoints
"""

from pydantic import BaseModel, EmailStr

from app.schemas.student_schema import DeviceInfo, SecurityMetadata


class LoginRequest(BaseModel):
    """Login credentials"""

    email: str  # Strictly Email ID as per v3.2
    password: str
    user_id: str | None = None  # Optional/Legacy
    device_id: str | None = None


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
    board_id: str | None = None
    room_id: str | None = None
    classroom_id: str | None = None

    model_config = {"from_attributes": True}


class CheckAccountRequest(BaseModel):
    """Lightweight check after Firebase sign-in — determines if registration is needed."""

    email: str


class CheckAccountResponse(BaseModel):
    """Result of checking account registration status."""

    registered: bool
    auth_status: str
    name: str | None = None
    section_id: str | None = None
