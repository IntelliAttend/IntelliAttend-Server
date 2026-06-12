"""
Authentication API routes (updated to use repository-based service)
"""

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request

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


@router.post("/logout")
async def logout(current_user: UserProfile = Depends(get_current_user)):
    """
    Logout is primarily handled by Firebase SDK on the client.
    This endpoint exists to log the logout event on the server.
    """
    await AuditService.log_action(
        actor_id=current_user.id,
        action_type="LOGOUT",
        resource="AUTH",
        resource_id=current_user.id,
        details={"message": "User initiated logout"},
    )
    return {"success": True, "message": "Successfully logged out"}


@router.post("/login", response_model=TokenResponse)
@limiter.limit("10/minute", key_func=get_auth_key)
async def login(request: Request, login_data: LoginRequest, role: str = "student"):
    """
    Standard Login (Email + Password)
    Returns Backend JWT
    """
    return await AuthService.authenticate_user(login_data, role, request)


@router.post("/firebase-login", response_model=TokenResponse)
@limiter.limit("10/minute", key_func=get_auth_key)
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


@router.post("/student/register/complete")
@router.post("/Student/register/complete", include_in_schema=False)
async def complete_student_registration(request: RegistrationCompleteRequest):
    """
    Step 3: Student sets password and binds device hardware (v3.2).
    """
    success = await RegistrationService.complete_registration(
        email_input=request.email,
        password=request.password,
        device_info=request.device_info.model_dump(),
        role="student",
    )

    if success:
        return {"success": True, "message": "Registration complete. Device successfully bound."}

    return {"success": False, "message": "Registration failed."}


@router.post("/faculty/register/complete")
@router.post("/Faculty/register/complete", include_in_schema=False)
async def complete_faculty_registration(request: RegistrationCompleteRequest):
    """
    Step 3: Faculty sets password and binds device hardware (v3.2).
    """
    success = await RegistrationService.complete_registration(
        email_input=request.email,
        password=request.password,
        device_info=request.device_info.model_dump(),
        role="faculty",
    )

    if success:
        return {"success": True, "message": "Registration complete. Device successfully bound."}

    return {"success": False, "message": "Registration failed."}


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
