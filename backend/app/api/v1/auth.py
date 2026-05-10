"""
Authentication API routes (updated to use repository-based service)
"""

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.core.limiter import get_auth_key, limiter
from app.core.security import decode_token, get_current_user
from app.schemas.auth_schema import (
    FirebaseIdentityRegistration,
    FirebaseLoginRequest,
    ForgotPasswordRequest,
    ForgotUsernameRequest,
    LoginRequest,
    OTPVerifyRequest,
    ResetPasswordRequest,
    TokenRefreshRequest,
    TokenResponse,
    UserProfile,
)
from app.schemas.student_schema import (
    RegistrationCompleteRequest,
    RegistrationInitiateRequest,
    RegistrationVerifyRequest,
)
from app.services.admin_management_service import AdminManagementService
from app.services.audit_service import AuditService
from app.services.auth_service import AuthService
from app.services.registration_service import RegistrationService
from app.services.student_service import StudentService
from app.services.token_blacklist_service import TokenBlacklistService

logger = logging.getLogger(__name__)

router = APIRouter()


def get_auth_service() -> AuthService:
    """Dependency injection for AuthService"""
    return AuthService()


@router.post("/forgot-password")
async def forgot_password(request: ForgotPasswordRequest):
    """
    Step 1: Initiate password reset — sends 6-digit OTP to the user's email.
    Accepts email or roll number / faculty ID.
    """
    identifier = request.user_id or request.email
    await AuthService.initiate_password_reset(identifier)
    return {
        "success": True,
        "message": "If the account exists, a reset OTP has been sent.",
    }


@router.post("/reset-password/verify")
async def verify_reset_password_otp(request: OTPVerifyRequest):
    """
    Step 2: Verify the 6-digit OTP and receive a temporary reset token.
    This token must be passed to /reset-password/complete within 15 minutes.
    """
    identifier = request.user_id or request.email
    reset_token = await AuthService.verify_password_reset_otp(identifier, request.otp)
    if not reset_token:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error_code": "INVALID_OTP", "message": "Invalid or expired OTP."},
        )
    return {"success": True, "reset_token": reset_token, "expires_in": 900}


@router.post("/reset-password/complete")
async def complete_reset_password(request: ResetPasswordRequest):
    """
    Step 3: Complete password reset using the temporary token from step 2.
    """
    from app.core.password_validation import validate_password_strength

    valid, error_msg = validate_password_strength(request.new_password)
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error_code": "PASSWORD_WEAK", "message": error_msg},
        )

    success = await AuthService.complete_password_reset(request.token, request.new_password)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"error_code": "RESET_FAILED", "message": "Invalid or expired reset token."},
        )

    return {"success": True, "message": "Password has been reset successfully."}


@router.post("/logout")
@router.post("/Logout", include_in_schema=False)
async def logout(current_user: UserProfile = Depends(get_current_user)):
    """
    User-initiated logout. Logs the event and returns a structured response
    so the mobile app can display a confirmation message before clearing
    the local session.
    """
    await AuditService.log_action(
        actor_id=current_user.id,
        action_type="LOGOUT",
        resource="AUTH",
        resource_id=current_user.id,
        details={"message": "User initiated logout"},
    )

    return {
        "success": True,
        "message": "Successfully logged out",
        "action_required": "CLEAR_SESSION",
        "next_screen": "LOGIN",
        "display_message": "You have been logged out successfully.",
    }


@router.post("/force-logout")
async def force_logout(request: Request, current_user: UserProfile = Depends(get_current_user)):
    """
    Server-initiated force logout triggered by security violations
    (hardware mismatch, account suspension, etc.).
    Mobile app calls this when it receives a 401 to audit the event.
    """
    reason = request.query_params.get("reason", "Security violation")

    await AuditService.log_action(
        actor_id=current_user.id,
        action_type="FORCE_LOGOUT",
        resource="AUTH",
        resource_id=current_user.id,
        details={"reason": reason},
    )

    return {
        "success": True,
        "message": "Session terminated due to security policy",
        "action_required": "CLEAR_SESSION_AND_RELOGIN",
        "next_screen": "LOGIN",
        "display_message": (
            "Your session has been terminated. "
            f"Reason: {reason}. "
            "Please log in again from your registered device."
        ),
    }


@router.post("/login-or-onboard", response_model=dict)
async def login_or_onboard(request: Request, login_data: LoginRequest):
    """
    Unified login endpoint for admin-created accounts.

    Handles both scenarios:
    1. First-time login (no device bound) → creates Firebase Auth account if needed,
       returns needs_registration: true so client runs OTP flow
    2. Returning login (device already bound) → normal login with device verification,
       returns needs_registration: false so client goes to dashboard

    This is the primary login endpoint for the student mobile app.
    """
    return await AuthService.login_or_auto_onboard(login_data, request)


@router.post("/login", response_model=TokenResponse)
async def login(request: Request, login_data: LoginRequest, role: str = "student"):
    """
    Standard Login (Email + Password)
    Returns Backend JWT
    """
    return await AuthService.authenticate_user(login_data, role, request)


@router.post("/firebase-login", response_model=TokenResponse)
async def firebase_login(request: Request, login_data: FirebaseLoginRequest):
    """
    Firebase/Google Login (ID Token Exchange)
    Returns Backend JWT
    """
    return await AuthService.authenticate_with_firebase(login_data, request)


@router.post("/student/register/initiate")
@router.post("/Student/register/initiate", include_in_schema=False)
async def initiate_student_registration(request: RegistrationInitiateRequest):
    """
    Step 1: Student enters Email (v3.2).
    """
    return await RegistrationService.initiate_registration(request.email, "student")


@router.post("/faculty/register/initiate")
@router.post("/Faculty/register/initiate", include_in_schema=False)
async def initiate_faculty_registration(request: RegistrationInitiateRequest):
    """
    Step 1: Faculty enters Email (v3.2).
    """
    return await RegistrationService.initiate_registration(request.email, "faculty")


@router.post("/student/register/verify")
@router.post("/Student/register/verify", include_in_schema=False)
async def verify_student_registration(request: RegistrationVerifyRequest):
    """
    Step 2: Student enters the 6-digit PIN and Email (v3.2).
    """
    return await RegistrationService.verify_registration_pin(request.email, request.otp)


@router.post("/faculty/register/verify")
@router.post("/Faculty/register/verify", include_in_schema=False)
async def verify_faculty_registration(request: RegistrationVerifyRequest):
    """
    Step 2: Faculty enters the 6-digit PIN and Email (v3.2).
    """
    return await RegistrationService.verify_registration_pin(request.email, request.otp)


def _extract_bearer_token(http_request: Request) -> str | None:
    """
    Pull a Bearer token off the Authorization header. Used by the faculty
    /complete route so the mobile client can satisfy the auth gate with a
    Firebase ID token instead of a 6-digit PIN.
    """
    auth_header = http_request.headers.get("authorization") or http_request.headers.get(
        "Authorization"
    )
    if not auth_header:
        return None
    parts = auth_header.split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip() or None
    return None


@router.post("/student/register/complete")
@router.post("/Student/register/complete", include_in_schema=False)
async def complete_student_registration(
    http_request: Request, request: RegistrationCompleteRequest
):
    """
    Step 3: Student sets password and binds device hardware (v3.2).

    Students can satisfy the auth gate with a Firebase ID token (passed as
    `Authorization: Bearer <token>`); the legacy PIN gate still applies if the
    header is absent so existing tooling and tests continue to work.
    """
    firebase_id_token = _extract_bearer_token(http_request)

    profile = await RegistrationService.complete_registration(
        email_input=request.email,
        password=request.password,
        device_info=request.device_info.model_dump(),
        role="student",
        firebase_id_token=firebase_id_token,
    )

    if profile:
        return {
            "success": True,
            "message": "Registration complete. Device successfully bound.",
            "profile": profile,
            "is_registered": True,
            "next_screen": "DASHBOARD",
            "display_message": "Device registered successfully. Welcome to IntelliAttend!",
        }

    return {
        "success": False,
        "message": "Registration failed.",
        "next_screen": "REGISTRATION",
        "display_message": "Registration could not be completed. Please try again.",
    }


@router.post("/faculty/register/complete")
@router.post("/Faculty/register/complete", include_in_schema=False)
async def complete_faculty_registration(
    http_request: Request, request: RegistrationCompleteRequest
):
    """
    Step 3: Faculty sets password and binds device hardware.

    Faculty satisfy the auth gate with a Firebase ID token (passed as
    `Authorization: Bearer <token>`); the legacy PIN gate still applies if the
    header is absent so existing tooling and tests continue to work.
    """
    firebase_id_token = _extract_bearer_token(http_request)

    profile = await RegistrationService.complete_registration(
        email_input=request.email,
        password=request.password,
        device_info=request.device_info.model_dump(),
        role="faculty",
        firebase_id_token=firebase_id_token,
    )

    if profile:
        return {
            "success": True,
            "message": "Registration complete. Device successfully bound.",
            "profile": profile,
            "is_registered": True,
            "next_screen": "DASHBOARD",
            "display_message": "Device registered successfully. Welcome to IntelliAttend!",
        }

    return {
        "success": False,
        "message": "Registration failed.",
        "next_screen": "REGISTRATION",
        "display_message": "Registration could not be completed. Please try again.",
    }


@router.post("/firebase-onboard")
async def firebase_onboard(request: Request, reg_data: FirebaseIdentityRegistration):
    """
    Seamless Firebase Identity onboarding with hardware binding.
    No PIN required if Firebase Identity is successful for @mrcet.ac.in domain.
    """
    from app.services.registration_service import RegistrationService

    return await RegistrationService.onboard_with_firebase(reg_data, request)


@router.post("/device-registration/initiate", deprecated=True)
async def initiate_device_registration(request: RegistrationInitiateRequest):
    raise HTTPException(
        status_code=400,
        detail="Deprecated. Use /student/register/initiate or /faculty/register/initiate",
    )


@router.post("/device-registration/verify", deprecated=True)
async def verify_device_registration(request: RegistrationVerifyRequest):
    raise HTTPException(
        status_code=400,
        detail="Deprecated. Use /student/register/verify or /faculty/register/verify",
    )


@router.post("/device-registration/complete", deprecated=True)
async def complete_device_registration(request: RegistrationCompleteRequest):
    raise HTTPException(
        status_code=400,
        detail="Deprecated. Use /student/register/complete or /faculty/register/complete",
    )


@router.post("/device-registration/complete-legacy")
async def complete_device_registration_legacy(
    oob_code: str, device_fingerprint: str, roll_number: str
):
    """
    Step 8 & 9: Complete device binding after magic link verification.
    """
    try:
        from firebase_admin import auth

        normalized_roll = roll_number.strip().lower()
        email = f"{normalized_roll}@mrcet.ac.in"

        try:
            fb_user = auth.get_user_by_email(email)
        except auth.UserNotFoundError:
            fb_user = auth.create_user(email=email, display_name=roll_number)

        from app.repositories.user_repository import StudentRepository, UserRepository

        student_repo = StudentRepository()
        user_repo = UserRepository()
        from app.core.firebase import SERVER_TIMESTAMP

        student_ref = student_repo.db.collection(student_repo.collection_name).document(
            normalized_roll
        )
        await student_ref.set(
            {
                "registered_device_fingerprint": device_fingerprint,
                "is_registered": True,
                "last_registration_at": SERVER_TIMESTAMP,
                "firebase_uid": fb_user.uid,
                "email": email,
                "roll_number": normalized_roll,
            },
            merge=True,
        )

        user_ref = user_repo.db.collection(user_repo.collection_name).document(normalized_roll)
        await user_ref.set(
            {
                "email": email,
                "role": "student",
                "firebase_uid": fb_user.uid,
                "roll_number": normalized_roll,
                "updated_at": SERVER_TIMESTAMP,
            },
            merge=True,
        )

        profile = await StudentService.get_full_profile(normalized_roll)
        return {
            "success": True,
            "message": "Device successfully bound to your account.",
            "uid": fb_user.uid,
            "roll_number": normalized_roll,
            "profile": profile,
        }
    except Exception as e:
        return {"success": False, "message": str(e)}
