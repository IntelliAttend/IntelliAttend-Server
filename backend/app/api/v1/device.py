import logging
from fastapi import APIRouter, Depends, HTTPException, status, Request
from app.core.security import get_current_board
from app.schemas.device_schema import (
    DeviceLoginResponse,
    DeviceVerifyOTPRequest,
    DeviceRegisterCompleteRequest,
    DeviceHeartbeatRequest
)
from app.services.accountable_device_service import AccountableDeviceService
from app.services.otp_service import OTPService

router = APIRouter()
logger = logging.getLogger(__name__)

@router.post("/register/login", response_model=DeviceLoginResponse)
async def ignition_login(board_data: dict = Depends(get_current_board)):
    """
    Step 1: Ignition Login.
    SmartBoard authenticates with Firebase Auth directly (email + password),
    presents the Firebase ID Token in Authorization header.
    Server verifies the token, checks registration status,
    and triggers OTP to IT Admin if not registered.
    """
    return await AccountableDeviceService.authenticate_board(board_data)

@router.get("/registration-status", response_model=DeviceLoginResponse)
async def get_board_registration_status(board_data: dict = Depends(get_current_board)):
    """
    Identity Check: Called after Firebase Auth to determine board status.
    Returns is_registered flag so the board shows registration page or idle screen.
    """
    board_id = board_data.get("id") or board_data.get("board_id")
    is_registered = board_data.get("is_registered", False)
    
    otp_required = False
    if not is_registered:
        it_admin_email = board_data.get("it_admin_email", "ITadmin@mrcet.ac.in")
        await OTPService.generate_otp(
            user_id=board_id,
            email=it_admin_email,
            purpose="board_registration"
        )
        otp_required = True

    return DeviceLoginResponse(
        is_registered=is_registered,
        otp_required=otp_required,
        smart_board_id=board_id,
        classroom_id=board_data.get("classroom_id")
    )

@router.post("/register/verify")
async def verify_board_otp(request: DeviceVerifyOTPRequest):
    """Phase 3 (A): OTP Verification."""
    return await AccountableDeviceService.verify_registration_otp(request)

@router.post("/register/complete")
async def complete_hardware_binding(
    request: DeviceRegisterCompleteRequest,
    board_data: dict = Depends(get_current_board)
):
    """
    Step 3: Hardware Binding with comprehensive device specs.
    Validates smart_board_id in body matches authenticated board from Firebase token.
    """
    board_id = board_data.get("id") or board_data.get("board_id")
    if request.smart_board_id != board_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Board ID in request body does not match authenticated board."
        )
    return await AccountableDeviceService.complete_registration(
        board_id=board_id,
        hardware_id=request.hardware_id,
        verification_token=request.verification_token,
        metadata=request.metadata
    )

@router.post("/heartbeat")
async def device_heartbeat(
    request: DeviceHeartbeatRequest,
    board_data: dict = Depends(get_current_board)
):
    """Phase 4: Operational Maintenance (Heartbeats)."""
    board_id = board_data.get("id") or board_data.get("board_id")
    return await AccountableDeviceService.record_heartbeat(
        board_id=board_id,
        heartbeat=request
    )
