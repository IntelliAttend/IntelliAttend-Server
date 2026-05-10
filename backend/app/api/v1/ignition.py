"""
Ignition API — Two-Phase Cryptographic Session Ignition endpoints.

Phase 1 (POST /ignite):  Faculty swipes "Start" → Titan preps the session.
Phase 2 (POST /activate): Faculty types OTP on Sentinel → Titan verifies + releases secret.
"""

import logging

from fastapi import APIRouter, Depends

from app.core.security import get_current_board, role_checker
from app.schemas.auth_schema import UserProfile
from app.schemas.ignition_schema import (
    ActivateRequest,
    ActivateResponse,
    IgnitionRequest,
    IgnitionResponse,
)
from app.services.ignition_service import IgnitionService

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/ignite", response_model=IgnitionResponse)
async def request_ignition(
    request: IgnitionRequest,
    current_user: UserProfile = Depends(role_checker(["faculty"])),
):
    """Phase 1: Faculty requests session ignition from their phone.

    Titan generates a 6-digit OTP and a cryptographic session secret,
    storing both atomically in Thundering Bird (Redis) with a 120-second TTL.
    The OTP is dispatched to the faculty email (only channel); the session_id
    is returned so the Sentinel can begin listening for activation.
    """
    result = await IgnitionService.request_ignition(
        smartboard_id=request.smartboard_id,
        faculty_id=current_user.email,
        classroom_id=request.classroom_id,
        section_id=request.section_id,
        subject_id=request.subject_id,
        slot_id=request.slot_id,
    )
    return IgnitionResponse(
        status=result["status"],
        session_id=result["session_id"],
        expires_at=result.get("expires_at"),
        message=result["message"],
    )


@router.post("/activate", response_model=ActivateResponse)
async def activate_session(
    request: ActivateRequest,
    board_data: dict = Depends(get_current_board),
):
    """Phase 2: Sentinel submits the OTP for verification.

    Lock 1 (network):  Sentinel's JWT / Firebase Auth is validated by get_current_board.
    Lock 2 (human):    OTP must match the value in Thundering Bird.

    On success: returns the session_secret immediately (HTTP 200) for
    instant QR generation. Faculty presence marking and session state
    hydration run as background tasks.
    """
    result = await IgnitionService.activate_session(
        session_id=request.session_id,
        otp=request.otp,
        device_id=board_data.get("board_id") or request.device_id,
    )
    return ActivateResponse(
        status=result["status"],
        session_id=result["session_id"],
        session_secret=result["session_secret"],
        server_timestamp_ms=result["server_timestamp_ms"],
        message=result["message"],
    )
