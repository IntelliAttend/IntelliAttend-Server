import logging

from fastapi import APIRouter, Depends, HTTPException, status

from app.schemas.smartboard_schema import (
    SmartBoardRegistrationRequest,
    SmartBoardTelemetry,
    SmartBoardVerificationRequest,
)
from app.services.smartboard_service import SmartBoardService

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register_smartboard(request: SmartBoardRegistrationRequest):
    """
    Endpoint for the Native SmartBoard (.EXE) to register its hardware fingerprint.
    Binds the device to a specific classroom.
    """
    try:
        result = await SmartBoardService.register_smartboard(
            room_id=request.room_id,
            institution_id=request.institution_id,
            hardware=request.hardware,
        )
        return result
    except Exception as e:
        logger.error("🛑 SmartBoard Registration Failed: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error_code": "REGISTRATION_FAILED", "message": str(e)},
        )


@router.post("/verify")
async def verify_smartboard(request: SmartBoardVerificationRequest):
    """
    Security check: Verifies if the board ID matches the room assignment.
    Used by the SmartBoard app on startup.
    """
    is_valid = await SmartBoardService.verify_device_binding(request.room_id, request.board_id)
    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": "UNAUTHORIZED_HARDWARE",
                "message": f"SmartBoard '{request.board_id}' is not authorized for Room {request.room_id}.",
            },
        )
    return {"status": "authorized", "room_id": request.room_id}


@router.post("/heartbeat")
async def smartboard_heartbeat(telemetry: SmartBoardTelemetry):
    """
    Periodic health report from the SmartBoard.
    Tracks CPU, RAM, and App Version for the Admin Dashboard.
    """
    success = await SmartBoardService.record_telemetry(
        telemetry.board_id, telemetry.model_dump(exclude={"board_id"})
    )
    if not success:
        raise HTTPException(status_code=404, detail="SmartBoard not found.")
    return {"status": "ok", "timestamp": datetime.utcnow()}
