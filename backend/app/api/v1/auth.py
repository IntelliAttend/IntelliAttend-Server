"""
Authentication API routes — 100% Firebase-only user auth.

Endpoint matrix:
  Level 1 (get_authenticated_user): /register/send-otp, /register/complete, /auth/status
  Level 2 (get_current_user):        /auth/verify-session, /logout
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, Request

from app.api.deps import get_authenticated_user
from app.core.limiter import get_auth_key, limiter
from app.core.security import get_current_user
from app.schemas.auth_schema import (
    AuthStatusRequest,
    AuthStatusResponse,
    RegisterCompleteRequest,
    UserProfile,
    VerifySessionRequest,
    VerifySessionResponse,
)
from app.services.auth_service import AuthService
from app.services.audit_service import AuditService

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post("/status", response_model=AuthStatusResponse)
@limiter.limit("20/minute", key_func=get_auth_key)
async def auth_status(request: Request, body: AuthStatusRequest):
    """
    Lightweight registration status check.
    Verifies Firebase ID token, looks up user in PostgreSQL.
    No device binding, no token issuance — safe to call before registration.
    """
    return await AuthService.check_auth_status(body.token)


@router.post("/verify-session", response_model=VerifySessionResponse)
@limiter.limit("10/minute", key_func=get_auth_key)
async def auth_verify_session(request: Request, body: VerifySessionRequest):
    """
    Verify Firebase session and enforce device binding (Last-Login-Wins).
    No tokens issued — Firebase ID token is the only credential.
    Returns authenticated or registration_required status.
    """
    return await AuthService.verify_session(body, request)


@router.post("/register/send-otp")
@limiter.limit("5/minute", key_func=get_auth_key)
async def register_send_otp(
    request: Request,
    current_user: UserProfile = Depends(get_authenticated_user),
):
    """Generate and send OTP to the authenticated user's institutional email."""
    from app.services.registration_pipeline_service import RegistrationPipelineService

    service = RegistrationPipelineService()
    return await service.send_otp(current_user)


@router.post("/register/complete")
@limiter.limit("10/minute", key_func=get_auth_key)
async def register_complete(
    request: Request,
    body: RegisterCompleteRequest,
    current_user: UserProfile = Depends(get_authenticated_user),
):
    """
    Complete registration in one call.
    Authenticated with temporary Firebase credentials.
    Verifies OTP → sets permanent Firebase password → registers device → activates account.
    """
    from app.services.registration_pipeline_service import RegistrationPipelineService

    pipeline = RegistrationPipelineService()
    result = await pipeline.complete_registration(
        current_user=current_user,
        otp=body.otp,
        password=body.password,
        device_data=body.device_info.model_dump(),
    )
    return {"status": "success", "message": result["message"]}


@router.post("/logout")
async def logout(current_user: UserProfile = Depends(get_current_user)):
    """
    Logout is handled by Firebase SDK on the client.
    This endpoint logs the event server-side.
    """
    await AuditService.log_action(
        actor_id=current_user.id,
        action_type="LOGOUT",
        resource="AUTH",
        resource_id=current_user.id,
        details={"message": "User initiated logout"},
    )
    return {"success": True, "message": "Successfully logged out"}


# ── Stubs (not yet migrated) ────────────────────────────────────────────


@router.get("/sessions")
async def list_active_sessions(
    current_user: UserProfile = Depends(get_current_user),
):
    raise HTTPException(status_code=501, detail="Session listing not yet migrated to PostgreSQL")


@router.delete("/sessions/{session_jti}")
async def revoke_session(
    session_jti: str,
    current_user: UserProfile = Depends(get_current_user),
):
    raise HTTPException(status_code=501, detail="Session revocation not yet migrated to PostgreSQL")
