"""
Authentication API routes (updated to use repository-based service)
"""

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, Request, HTTPException

from app.schemas.auth_schema import (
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
from app.services.auth_service import AuthService
from app.services.student_service import StudentService
from app.services.registration_service import RegistrationService
from app.core.limiter import limiter, get_auth_key
from app.core.security import decode_token, get_current_user
from app.services.token_blacklist_service import TokenBlacklistService

logger = logging.getLogger(__name__)

router = APIRouter()


def get_auth_service() -> AuthService:
    """Dependency injection for AuthService"""
    return AuthService()


@router.post("/student/login", response_model=TokenResponse)
@limiter.limit("5/15minute", key_func=get_auth_key)
async def student_login(
    login_data: LoginRequest,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Authenticate student and return JWT tokens (with Hardware Binding)
    """
    return await auth_service.authenticate_user(login_data, "student", request)


@router.post("/faculty/login", response_model=TokenResponse)
@limiter.limit("5/15minute", key_func=get_auth_key)
async def faculty_login(
    login_data: LoginRequest,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Authenticate faculty and return JWT tokens (with Hardware Binding)
    """
    return await auth_service.authenticate_user(login_data, "faculty", request)


@router.post("/watchman/login", response_model=TokenResponse)
@limiter.limit("5/15minute", key_func=get_auth_key)
async def watchman_login(
    login_data: LoginRequest,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Authenticate watchman and return JWT tokens
    """
    return await auth_service.authenticate_user(login_data, "watchman", request)


@router.post("/admin/login", response_model=TokenResponse)
@limiter.limit("5/15minute", key_func=get_auth_key)
async def admin_login(
    login_data: LoginRequest,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Authenticate admin/super_admin and return JWT tokens
    """
    try:
        return await auth_service.authenticate_user(login_data, "admin", request)
    except:
        return await auth_service.authenticate_user(login_data, "super_admin", request)


@router.post("/logout")
async def logout(request: Request, current_user: UserProfile = Depends(get_current_user)):
    """
    Revoke the current access token.
    """
    auth_header = request.headers.get("Authorization")
    if not auth_header or not auth_header.startswith("Bearer "):
        return {"success": True, "message": "Already logged out or no token provided"}
    
    token = auth_header.split(" ")[1]
    try:
        payload = decode_token(token)
        jti = payload.get("jti")
        exp = payload.get("exp")
        
        if jti and exp:
            expires_at = datetime.fromtimestamp(exp)
            await TokenBlacklistService.blacklist_token(jti, expires_at)
            
        return {"success": True, "message": "Successfully logged out"}
    except Exception as e:
        logger.error(f"Logout error: {e}")
        return {"success": True, "message": "Successfully logged out (token was already invalid)"}


@router.post("/login", response_model=TokenResponse, deprecated=True)
async def login(
    login_data: LoginRequest,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    DEPRECATED: Use role-specific endpoints.
    """
    raise HTTPException(status_code=400, detail="Deprecated. Use /student/login or /faculty/login")


@router.post("/login/firebase", response_model=TokenResponse)
async def login_firebase(
    login_data: FirebaseLoginRequest,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Authenticate user using Firebase Phone Auth token
    """
    return await auth_service.authenticate_with_firebase(login_data, request)


@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(refresh_data: TokenRefreshRequest):
    """
    Refresh access token using refresh token
    """
    return AuthService.refresh_access_token(refresh_data.refresh_token)


@router.get("/me", response_model=UserProfile)
async def get_current_user_info(token: str, auth_service: AuthService = Depends(get_auth_service)):
    """
    Get current user profile from JWT token
    """
    return await auth_service.get_current_user(token)


@router.post("/forgot-username", response_model=dict[str, str])
async def forgot_username(request: ForgotUsernameRequest):
    """
    Recover ID by email for all users.
    """
    found = await AdminManagementService.recover_username(request.email)
    if found:
        return {"success": "True", "message": "If the account exists, your ID has been sent to your email."}
    return {"success": "False", "message": "Account not found."}


@router.post("/forgot-password", response_model=dict[str, str])
async def forgot_password(
    request: ForgotPasswordRequest,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Initiate password reset: Generate and "send" a 6-digit PIN.
    """
    success = await auth_service.initiate_password_reset(request.user_id, request.email)
    if success:
        return {"success": "True", "message": "A 6-digit PIN has been sent to your college email."}
    return {"success": "False", "message": "Invalid ID or email mismatch."}


@router.post("/verify-otp", response_model=dict[str, str])
async def verify_otp(
    request: OTPVerifyRequest,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Verify the 6-digit PIN and return a temporary reset token.
    """
    reset_token = await auth_service.verify_password_reset_otp(request.user_id, request.otp)
    if reset_token:
        return {"success": "True", "reset_token": reset_token}
    return {"success": "False", "message": "Invalid or expired PIN."}


@router.post("/reset-password", response_model=dict[str, str])
async def reset_password(
    request: ResetPasswordRequest,
    auth_service: AuthService = Depends(get_auth_service)
):
    """
    Complete password reset using the temporary reset token.
    """
    success = await auth_service.complete_password_reset(
        request.token, request.new_password
    )
    if success:
        return {"success": "True", "message": "Password updated successfully."}
    return {"success": "False", "message": "Invalid or expired reset token."}


@router.post("/student/register/initiate")
async def initiate_student_registration(
    request: RegistrationInitiateRequest
):
    """
    Step 1: Student enters ID (Roll Number).
    """
    return await RegistrationService.initiate_registration(request.user_id, "student")


@router.post("/faculty/register/initiate")
async def initiate_faculty_registration(
    request: RegistrationInitiateRequest
):
    """
    Step 1: Faculty enters ID.
    """
    return await RegistrationService.initiate_registration(request.user_id, "faculty")


@router.post("/student/register/verify")
async def verify_student_registration(
    request: RegistrationVerifyRequest
):
    """
    Step 2: Student enters the 6-digit PIN received via email.
    """
    return await RegistrationService.verify_registration_pin(request.user_id, request.otp)


@router.post("/faculty/register/verify")
async def verify_faculty_registration(
    request: RegistrationVerifyRequest
):
    """
    Step 2: Faculty enters the 6-digit PIN received via email.
    """
    return await RegistrationService.verify_registration_pin(request.user_id, request.otp)


@router.post("/student/register/complete")
async def complete_student_registration(
    request: RegistrationCompleteRequest
):
    """
    Step 3: Student sets password and binds device hardware.
    """
    success = await RegistrationService.complete_registration(
        identifier=request.user_id,
        password=request.password,
        device_info=request.device_info.model_dump(),
        role="student"
    )

    if success:
        return {
            "success": True,
            "message": "Registration complete. Device successfully bound.",
            "id": request.user_id.lower()
        }
    
    return {"success": False, "message": "Registration failed."}


@router.post("/faculty/register/complete")
async def complete_faculty_registration(
    request: RegistrationCompleteRequest
):
    """
    Step 3: Faculty sets password and binds device hardware.
    """
    success = await RegistrationService.complete_registration(
        identifier=request.user_id,
        password=request.password,
        device_info=request.device_info.model_dump(),
        role="faculty"
    )

    if success:
        return {
            "success": True,
            "message": "Registration complete. Device successfully bound.",
            "id": request.user_id.lower()
        }
    
    return {"success": False, "message": "Registration failed."}


@router.post("/device-registration/initiate", deprecated=True)
async def initiate_device_registration(
    request: RegistrationInitiateRequest
):
    raise HTTPException(status_code=400, detail="Deprecated. Use /student/register/initiate or /faculty/register/initiate")


@router.post("/device-registration/verify", deprecated=True)
async def verify_device_registration(
    request: RegistrationVerifyRequest
):
    raise HTTPException(status_code=400, detail="Deprecated. Use /student/register/verify or /faculty/register/verify")


@router.post("/device-registration/complete", deprecated=True)
async def complete_device_registration(
    request: RegistrationCompleteRequest
):
    raise HTTPException(status_code=400, detail="Deprecated. Use /student/register/complete or /faculty/register/complete")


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

        student_ref = student_repo.db.collection(student_repo.collection_name).document(normalized_roll)
        await student_ref.set({
            "registered_device_fingerprint": device_fingerprint,
            "is_registered": True,
            "last_registration_at": SERVER_TIMESTAMP,
            "firebase_uid": fb_user.uid,
            "email": email,
            "roll_number": normalized_roll,
        }, merge=True)

        user_ref = user_repo.db.collection(user_repo.collection_name).document(normalized_roll)
        await user_ref.set({
            "email": email,
            "role": "student",
            "firebase_uid": fb_user.uid,
            "roll_number": normalized_roll,
            "updated_at": SERVER_TIMESTAMP,
        }, merge=True)

        profile = await StudentService.get_full_profile(normalized_roll)
        return {
            "success": True,
            "message": "Device successfully bound to your account.",
            "uid": fb_user.uid,
            "roll_number": normalized_roll,
            "profile": profile
        }
    except Exception as e:
        return {"success": False, "message": str(e)}
