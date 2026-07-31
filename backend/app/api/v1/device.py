import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.core.limiter import get_ip_key, limiter
from app.core.security import role_checker
from app.schemas.auth_schema import UserProfile
from app.schemas.device_schema import (
    DeviceHeartbeatRequest,
    DeviceLoginResponse,
    DeviceRegisterCompleteRequest,
    DeviceVerifyOTPRequest,
)
from app.services.admin.accountable_device_service import AccountableDeviceService

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post("/register/login", response_model=DeviceLoginResponse)
async def ignition_login(current_user: UserProfile = Depends(role_checker(["board"]))):
    """
    Step 1: Ignition Login.
    SmartBoard authenticates with Firebase Auth directly (email + password),
    presents the Firebase ID Token in Authorization header.
    Server verifies the token, checks registration status,
    and triggers OTP to IT Admin if not registered.
    """
    board_id = current_user.board_id or current_user.id

    board_data = {"board_id": board_id, "id": current_user.id}
    return await AccountableDeviceService.authenticate_board(board_data)


@router.post("/register/verify")
@limiter.limit("5/minute", key_func=get_ip_key)
async def verify_board_otp(
    request: Request,
    otp_request: DeviceVerifyOTPRequest,
):
    """Phase 3 (A): OTP Verification. Rate-limited to 5 attempts/minute per IP."""
    return await AccountableDeviceService.verify_registration_otp(otp_request)


async def _optional_board_auth(
    request: Request,
) -> UserProfile | None:
    """Try Firebase board auth; return None if it fails (no header / bad token)."""
    from app.api.deps import get_authenticated_user

    try:
        return await get_authenticated_user(request)
    except Exception:
        return None


@router.post("/register/complete")
async def complete_hardware_binding(
    request: DeviceRegisterCompleteRequest,
    current_user: UserProfile | None = Depends(_optional_board_auth),
):
    """
    Step 3: Hardware Binding with comprehensive device specs.
    Validates smart_board_id in body matches the board from the verification_token.
    Works with or without Firebase auth — the verification_token proves identity.
    """
    if current_user:
        board_id = current_user.board_id or current_user.id
        if (request.smart_board_id or "").strip().upper() != (board_id or "").strip().upper():
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Board ID in request body does not match authenticated board.",
            )
    else:
        board_id = request.smart_board_id

    return await AccountableDeviceService.complete_registration(
        board_id=board_id,
        hardware_id=request.hardware_id,
        verification_token=request.verification_token,
        metadata=request.metadata,
    )


@router.post("/heartbeat")
async def device_heartbeat(
    request: DeviceHeartbeatRequest, current_user: UserProfile = Depends(role_checker(["board"]))
):
    """Phase 4: Operational Maintenance (Heartbeats)."""
    board_id = current_user.board_id or current_user.id
    return await AccountableDeviceService.record_heartbeat(board_id=board_id, heartbeat=request)
