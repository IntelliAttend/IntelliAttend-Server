"""
Pydantic schemas for authentication endpoints
"""


from pydantic import BaseModel, ConfigDict


class LoginRequest(BaseModel):
    """Login credentials"""

    username: str  # Can be student_id or faculty_id
    password: str
    role: str  # "student" or "faculty"


class ForgotPasswordRequest(BaseModel):
    """Request for password reset"""

    id: str
    email: str


class ResetPasswordRequest(BaseModel):
    """Request to reset password with token"""

    token: str
    new_password: str


class ForgotUsernameRequest(BaseModel):
    """Request for username recovery"""

    email: str


class OTPVerifyRequest(BaseModel):
    """Request to verify 6-digit PIN"""

    username: str
    otp: str


class FirebaseLoginRequest(BaseModel):
    """Firebase Login request"""

    token: str
    role: str | None = (
        "student"  # Default to student if not specified, but should be handled by logic
    )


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
