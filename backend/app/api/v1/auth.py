"""
Authentication API routes (updated to use repository-based service)
"""

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request

from app.core.limiter import get_auth_key, limiter
from app.core.security import decode_token, get_current_user
from app.schemas.auth_schema import (
    CheckAccountRequest,
    CheckAccountResponse,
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
    Step 1: Student enters Email — sends OTP (PostgreSQL).
    """
    from app.services.registration_pipeline_service import RegistrationPipelineService

    pipeline = RegistrationPipelineService()
    # Resolve user by email
    from app.repositories.user_repository import UserRepository

    user_repo = UserRepository()
    user = await user_repo.get_user_by_email(request.email)
    if not user:
        raise HTTPException(status_code=404, detail="User not found. Please check your email.")

    if user.auth_status != "pending":
        raise HTTPException(
            status_code=400,
            detail=f"Registration already completed (status: {user.auth_status}). Please login.",
        )

    result = await pipeline.send_otp(user.id)
    return {"status": "success", "masked_email": request.email[:3] + "***", **result}


@router.post("/faculty/register/initiate")
@router.post("/Faculty/register/initiate", include_in_schema=False)
async def initiate_faculty_registration(request: RegistrationInitiateRequest):
    """Step 1: Faculty enters Email — sends OTP (PostgreSQL)."""
    return await initiate_student_registration(request)


@router.post("/student/register/verify")
@router.post("/Student/register/verify", include_in_schema=False)
async def verify_student_registration(request: RegistrationVerifyRequest):
    """
    Step 2: Student verifies OTP (PostgreSQL).
    """
    from app.services.registration_pipeline_service import RegistrationPipelineService
    from app.repositories.user_repository import UserRepository

    user_repo = UserRepository()
    user = await user_repo.get_user_by_email(request.email)
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    pipeline = RegistrationPipelineService()
    result = await pipeline.verify_otp(user.id, request.otp)
    return {"status": "success", "message": result["message"]}


@router.post("/faculty/register/verify")
@router.post("/Faculty/register/verify", include_in_schema=False)
async def verify_faculty_registration(request: RegistrationVerifyRequest):
    """Step 2: Faculty verifies OTP (PostgreSQL)."""
    return await verify_student_registration(request)


@router.post("/student/register/complete")
@router.post("/Student/register/complete", include_in_schema=False)
async def complete_student_registration(request: RegistrationCompleteRequest):
    """
    Step 3: Student creates password, registers device, activates account (PostgreSQL).
    """
    from app.services.registration_pipeline_service import RegistrationPipelineService
    from app.repositories.user_repository import UserRepository

    user_repo = UserRepository()
    user = await user_repo.get_user_by_email(request.email)
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    if user.auth_status not in ("otp_verified", "pending"):
        raise HTTPException(
            status_code=400,
            detail=f"Cannot complete registration (status: {user.auth_status}).",
        )

    pipeline = RegistrationPipelineService()

    # Step 4: Create Firebase user with password
    firebase_result = await pipeline.create_firebase_user(user.id, request.password)

    # Step 5: Register device
    device_info = request.device_info.model_dump()
    await pipeline.register_device(user.id, device_info)

    # Step 6: Activate account
    await pipeline.activate_account(user.id)

    # Fetch hydration data for the client
    from app.services.student_bootstrap_service import StudentBootstrapService

    bootstrap = StudentBootstrapService()
    section_id = None
    if user.role == "student":
        from app.models.student_profile import StudentProfile
        from app.core.database import get_session_factory
        from sqlalchemy import select

        factory = get_session_factory()
        async with factory() as session:
            result = await session.execute(
                select(StudentProfile).where(StudentProfile.user_id == user.id)
            )
            sp = result.scalar_one_or_none()
        if sp:
            section_id = sp.section_id

    hydration = await bootstrap.get_hydration_data(user.id, section_id)

    return {
        "status": "success",
        "message": "Registration complete. Device successfully bound.",
        "profile": hydration.get("personal_metrics", {}),
    }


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


@router.post("/device-registration/complete-legacy", deprecated=True)
async def complete_device_registration_legacy(
    oob_code: str, device_fingerprint: str, roll_number: str
):
    raise HTTPException(
        status_code=410,
        detail="This endpoint has been permanently removed for security reasons.",
    )


# ── Check Account (after Firebase sign-in, before hydration) ─────────────


@router.post("/check-account", response_model=CheckAccountResponse)
async def check_account(request: CheckAccountRequest):
    """
    Lightweight check after Firebase sign-in.
    Returns whether the user is registered and should proceed to hydration.
    Does NOT require device binding or active status — intentionally permissive.
    """
    from app.repositories.user_repository import UserRepository

    user_repo = UserRepository()
    user = await user_repo.get_user_by_email(request.email)

    if not user:
        return CheckAccountResponse(registered=False, auth_status="not_found")

    section_id = None
    if user.role == "student" and user.auth_status == "active":
        from app.models.student_profile import StudentProfile
        from app.core.database import get_session_factory
        from sqlalchemy import select

        factory = get_session_factory()
        async with factory() as session:
            result = await session.execute(
                select(StudentProfile).where(StudentProfile.user_id == user.id)
            )
            sp = result.scalar_one_or_none()
            if sp:
                section_id = sp.section_id

    return CheckAccountResponse(
        registered=user.auth_status == "active",
        auth_status=user.auth_status,
        name=user.name,
        section_id=section_id,
    )


# ── Registration Pipeline ────────────────────────────────────────────────


@router.post("/register/lookup")
async def register_lookup(roll_number: str):
    """Step 1: Look up a pre-loaded student by roll number."""
    from app.services.registration_pipeline_service import RegistrationPipelineService

    service = RegistrationPipelineService()
    try:
        result = await service.lookup_student(roll_number)
        return {"status": "success", "data": result}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/register/send-otp")
async def register_send_otp(user_id: str):
    """Step 2: Generate and send OTP to institutional email."""
    from app.services.registration_pipeline_service import RegistrationPipelineService

    service = RegistrationPipelineService()
    return await service.send_otp(user_id)


@router.post("/register/verify-otp")
async def register_verify_otp(user_id: str, otp: str):
    """Step 3: Verify OTP code."""
    from app.services.registration_pipeline_service import RegistrationPipelineService

    service = RegistrationPipelineService()
    return await service.verify_otp(user_id, otp)


@router.post("/register/create-firebase-user")
async def register_create_firebase(user_id: str, password: str):
    """Step 4: Create Firebase Auth user with password."""
    from app.services.registration_pipeline_service import RegistrationPipelineService

    service = RegistrationPipelineService()
    return await service.create_firebase_user(user_id, password)


from fastapi import Body

@router.post("/register/register-device")
async def register_device_endpoint(user_id: str, device_data: dict = Body(...)):
    """Step 5: Register a device for the user."""
    from app.services.registration_pipeline_service import RegistrationPipelineService

    service = RegistrationPipelineService()
    return await service.register_device(user_id, device_data)


@router.post("/register/activate")
async def register_activate(user_id: str):
    """Step 6: Activate the account — marks auth_status='active'."""
    from app.services.registration_pipeline_service import RegistrationPipelineService

    service = RegistrationPipelineService()
    return await service.activate_account(user_id)


# ── Existing session listing ──────────────────────────────────────────────


@router.get("/sessions")
async def list_active_sessions(
    current_user: UserProfile = Depends(get_current_user),
):
    """
    List all active sessions for the authenticated user.
    Returns session metadata including device info, last active time, and JTI.
    """
    from app.core.firebase import db
    from google.cloud.firestore import FieldFilter

    user_id = current_user.id
    sessions_ref = db.collection("active_sessions")
    query = (
        sessions_ref.where(filter=FieldFilter("user_id", "==", user_id))
        .order_by("created_at", direction="DESCENDING")
        .limit(20)
    )

    sessions = []
    async for doc in query.stream():
        data = doc.to_dict()
        sessions.append({
            "session_id": doc.id,
            "jti": data.get("jti", ""),
            "device_id": data.get("device_id", ""),
            "device_model": data.get("device_model", ""),
            "device_fingerprint": data.get("device_fingerprint", ""),
            "os_version": data.get("os_version", ""),
            "app_version": data.get("app_version", ""),
            "ip_address": data.get("ip_address", ""),
            "created_at": data.get("created_at"),
            "last_active_at": data.get("last_active_at"),
            "is_current": data.get("is_current", False),
        })

    return {"sessions": sessions, "count": len(sessions)}


@router.delete("/sessions/{session_jti}")
async def revoke_session(
    session_jti: str,
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Revoke a specific session by its JTI (JWT ID).
    The user can only revoke their own sessions.
    """
    from app.core.firebase import db

    session_doc = await db.collection("active_sessions").document(session_jti).get()
    if not session_doc.exists:
        raise HTTPException(status_code=404, detail="Session not found")

    session_data = session_doc.to_dict()
    if session_data.get("user_id") != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="You can only revoke your own sessions.",
        )

    if session_data.get("is_current"):
        raise HTTPException(
            status_code=400,
            detail="Cannot revoke the current active session. Use logout instead.",
        )

    await TokenBlacklistService.blacklist_token(session_jti)
    await db.collection("active_sessions").document(session_jti).delete()

    await AuditService.log_action(
        actor_id=current_user.id,
        action_type="SESSION_REVOKED",
        resource="AUTH",
        resource_id=session_jti,
        details={
            "revoked_device_id": session_data.get("device_id", ""),
            "revoked_by": current_user.id,
        },
    )

    return {"success": True, "message": "Session revoked successfully"}
