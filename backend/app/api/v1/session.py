"""
Session API routes
"""

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel

from app.core.security import role_checker
from app.schemas.auth_schema import UserProfile
from app.services.session_service import SessionService

router = APIRouter()


class OTPVerifyRequest(BaseModel):
    otp: str
    board_mac: str | None = None


class SessionCreateRequest(BaseModel):
    faculty_id: str
    course_id: str
    slot_id: str | None = None
    device_id: str | None = None
    biometric_verified: bool = False


class SessionStatusUpdate(BaseModel):
    status: str
    device_info: dict | None = None
    updated_at: str | None = None


class RescueSeedRequest(BaseModel):
    seed: str
    device_info: dict | None = None
    generated_at: str | None = None


class BatchAttendanceRecord(BaseModel):
    student_id: str
    session_id: str
    qr_token: str
    timestamp: str  # ISO string from offline vault
    proximity_data: dict | None = None


class BatchAttendanceSync(BaseModel):
    records: list[BatchAttendanceRecord]


@router.get("/time")
async def get_server_time():
    """
    Get high-precision server time for TOTP synchronization
    """
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    return {
        "status": "success",
        "server_time": now.isoformat(),
        "epoch_ms": int(now.timestamp() * 1000),
    }


@router.get("/active")
async def get_active_sessions():
    """
    Get all currently active sessions
    Used by Admin Portal for live monitoring
    """
    return await SessionService().get_active_sessions()


@router.get("/active/{room_id}")
async def get_active_session_by_room(room_id: str, device_hash: str | None = None):
    """
    Resume Flow for SmartBoard
    Returns session context if an active session exists for this room.
    Verifies hardware binding if device_hash is provided.
    """
    return await SessionService().get_active_session_by_room(room_id, device_hash)


@router.post("/sync/vault")
async def sync_offline_vault(request: BatchAttendanceSync):
    """
    Batch process offline attendance scans from SmartBoard Vault
    """
    from datetime import datetime

    from app.services.attendance_service import AttendanceService

    service = AttendanceService()

    results = []
    for record in request.records:
        try:
            # Convert ISO timestamp to ms
            ts_ms = int(
                datetime.fromisoformat(record.timestamp.replace("Z", "+00:00")).timestamp() * 1000
            )

            res = await service.mark_attendance(
                session_id=record.session_id,
                student_id=record.student_id,
                qr_token=record.qr_token,
                location_data=record.proximity_data,
                scan_timestamp=ts_ms,
            )
            results.append({"student_id": record.student_id, "status": "success"})
        except Exception as e:
            results.append({"student_id": record.student_id, "status": "failed", "error": str(e)})

    return {"status": "success", "processed_count": len(request.records), "results": results}


@router.post("/verify-otp")
async def verify_otp(
    request: OTPVerifyRequest, x_board_mac: str | None = Header(None, alias="X-Board-MAC")
):
    """
    Verify OTP entered on SmartBoard

    This endpoint:
    1. Validates the OTP against active sessions
    2. Marks faculty as PRESENT (attendance logging)
    3. Authorizes SmartBoard to display QR code (Identity Pinning)
    """
    # Prefer header if present, otherwise use payload
    board_mac = x_board_mac or request.board_mac

    return await SessionService().verify_otp_and_mark_faculty(otp=request.otp, board_mac=board_mac)


@router.post("/create", dependencies=[Depends(role_checker(["faculty", "admin"]))])
async def create_session(
    request: SessionCreateRequest,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin"])),
):
    """
    Create a new attendance session

    Faculty calls this from mobile app to start a session.
    Returns OTP that faculty must enter on SmartBoard.

    If slot_id is provided, validates schedule and time window.
    """
    return await SessionService().create_session(
        request.faculty_id,
        request.course_id,
        request.slot_id,
        request.device_id,
        request.biometric_verified,
    )


@router.get("/{session_id}")
async def get_session(session_id: str):
    """Get session details"""
    return await SessionService().get_session_details(session_id)


@router.post("/{session_id}/end")
async def end_session(session_id: str):
    """End an active session"""
    return await SessionService().end_session(session_id)


@router.patch("/{session_id}/status", dependencies=[Depends(role_checker(["faculty", "admin"]))])
async def update_session_status(
    session_id: str,
    request: SessionStatusUpdate,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin"])),
):
    """Update session status (active/paused/ended)"""
    return await SessionService().update_session_status(
        session_id, request.status, request.device_info
    )


@router.post("/{session_id}/rescue-seed", dependencies=[Depends(role_checker(["faculty", "admin"]))])
async def generate_rescue_seed(
    session_id: str,
    request: RescueSeedRequest,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin"])),
):
    """Generate a rescue seed for faculty device recovery"""
    return await SessionService().generate_rescue_seed(
        session_id, request.seed, request.device_info
    )
