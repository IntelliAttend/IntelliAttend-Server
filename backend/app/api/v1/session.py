"""
Session API routes
"""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from app.core.security import get_current_board_optional, get_current_user, role_checker
from app.schemas.auth_schema import UserProfile
from app.services.session_service import SessionService

router = APIRouter()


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
async def get_active_sessions(
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Get all currently active sessions
    Used by Admin Portal for live monitoring
    """
    if current_user.role not in ("faculty", "admin", "super_admin", "hod"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error_code": "FORBIDDEN", "message": "Only faculty and admins can view active sessions."},
        )
    return await SessionService().get_active_sessions()


@router.get("/active/{room_id}")
async def get_active_session_by_room(
    room_id: str,
    board_id: str | None = None,
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Resume Flow for SmartBoard
    Returns session context if an active session exists for this room.
    Verifies hardware binding if board_id is provided.
    """
    return await SessionService().get_active_session_by_room(room_id, board_id)


@router.post("/sync/vault")
async def sync_offline_vault(
    request: BatchAttendanceSync,
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Batch process offline attendance scans from SmartBoard Vault
    """
    from datetime import datetime

    from app.services.attendance_service import AttendanceService

    if current_user.role not in ("faculty", "admin", "super_admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only faculty and admins can sync attendance vault.",
        )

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


async def _verify_session_ownership(session_id: str, current_user: UserProfile):
    """Verify that the current user owns the session or is an admin."""
    session = await SessionService().get_session_details(session_id)
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error_code": "SESSION_NOT_FOUND", "message": "Session not found."},
        )
    if current_user.role in ("admin", "super_admin"):
        return session
    session_faculty = session.get("faculty_id", "")
    if current_user.id != session_faculty and current_user.email != session_faculty and current_user.user_id != session_faculty:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"error_code": "FORBIDDEN", "message": "You do not own this session."},
        )
    return session


@router.get("/{session_id}")
async def get_session(
    session_id: str,
    current_user: UserProfile = Depends(get_current_user),
):
    """Get session details"""
    await _verify_session_ownership(session_id, current_user)
    return await SessionService().get_session_details(session_id)


@router.post("/{session_id}/end")
async def end_session(
    session_id: str,
    current_user: UserProfile = Depends(get_current_user),
):
    """End an active session"""
    await _verify_session_ownership(session_id, current_user)
    return await SessionService().end_session(session_id)


@router.patch("/{session_id}/status")
async def update_session_status(
    session_id: str,
    request: SessionStatusUpdate,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin"])),
):
    """Update session status (active/paused/ended)"""
    await _verify_session_ownership(session_id, current_user)
    return await SessionService().update_session_status(
        session_id, request.status, request.device_info
    )


@router.post("/{session_id}/rescue-seed")
async def generate_rescue_seed(
    session_id: str,
    request: RescueSeedRequest,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin"])),
):
    """Generate a rescue seed for faculty device recovery"""
    await _verify_session_ownership(session_id, current_user)
    return await SessionService().generate_rescue_seed(
        session_id, request.seed, request.device_info
    )
