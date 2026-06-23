"""
Session API routes
"""

import logging
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel

from app.core.constants import SessionStatus
from app.core.limiter import limiter
from app.core.security import get_current_user, role_checker
from app.schemas.auth_schema import UserProfile
from app.services.session_service import SessionService

logger = logging.getLogger(__name__)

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
            detail="Only faculty and admins can view active sessions.",
        )
    return await SessionService().get_active_sessions()


@router.get("/active/{room_id}")
async def get_active_session_by_room(
    room_id: str,
    device_hash: str | None = None,
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Resume Flow for SmartBoard
    Returns session context if an active session exists for this room.
    Verifies hardware binding if device_hash is provided.
    """
    return await SessionService().get_active_session_by_room(room_id, device_hash)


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
    from app.services.session_service import SessionService

    if current_user.role not in ("faculty", "admin", "super_admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only faculty and admins can sync attendance vault.",
        )

    service = AttendanceService()

    results = []
    session_id = None
    for record in request.records:
        try:
            session_id = record.session_id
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

    # Look up current session state for response enrichment
    now = datetime.now(UTC)
    state_info = {"state": SessionStatus.ACTIVE, "version": 0}
    if session_id:
        try:
            session_obj = await SessionService().session_repo.get_by_id(session_id)
            if session_obj:
                state_info["state"] = getattr(session_obj, "status", SessionStatus.ACTIVE)
                state_info["version"] = getattr(session_obj, "version", 0)
        except Exception:
            pass

    return {
        "session_id": session_id,
        "state": state_info["state"],
        "version": state_info["version"],
        "server_time": now.isoformat(),
        "processed_count": len(request.records),
        "results": results,
    }


async def _verify_session_ownership(session_id: str, current_user: UserProfile):
    """Verify that the current user owns the session or is an admin."""
    session = await SessionService().get_session_details(session_id)
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Session not found.",
        )
    if current_user.role in ("admin", "super_admin"):
        return session
    session_faculty = session.get("faculty_id", "")
    if current_user.id != session_faculty and current_user.email != session_faculty and current_user.user_id != session_faculty:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to modify this session.",
        )
    return session


@router.post("/verify-otp")
@limiter.limit("5/minute")
async def verify_otp(
    request: Request,
    otp_request: OTPVerifyRequest, x_board_mac: str | None = Header(None, alias="X-Board-MAC")
):
    """
    Verify OTP entered on SmartBoard

    This endpoint:
    1. Validates the OTP against active sessions
    2. Marks faculty as PRESENT (attendance logging)
    3. Authorizes SmartBoard to display QR code (Identity Pinning)
    """
    # Prefer header if present, otherwise use payload
    board_mac = x_board_mac or otp_request.board_mac

    return await SessionService().verify_otp_and_mark_faculty(otp=otp_request.otp, board_mac=board_mac)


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


@router.get("/current-state")
async def get_current_session_state(
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Get the current session state for the authenticated device.

    This is the single source of truth for session state recovery.
    Every client must call this on boot, reconnect, foreground resume.

    SmartBoard: uses room_id from board profile.
    Faculty: uses faculty_id.
    Student: uses section_id from profile.

    Returns the canonical session state (IDLE, IGNITING, ACTIVE, CLOSED)
    with present/absent/total counts derived from the server-authoritative roster.
    """
    from app.repositories.session_repository import SessionRepository

    repo = SessionRepository()

    session = None

    # 1. Try room-based lookup (SmartBoard)
    room_id = getattr(current_user, "room_id", None) or getattr(current_user, "classroom_id", None)
    if room_id:
        session = await repo.get_session_by_room_and_statuses(
            room_id,
            [SessionStatus.IGNITING, SessionStatus.ACTIVE, SessionStatus.CLOSED],
        )

    # 2. Try section-based lookup (Student)
    if not session:
        section_id = getattr(current_user, "section_id", None)
        if section_id:
            session = await repo.get_session_by_section(
                section_id,
                [SessionStatus.IGNITING, SessionStatus.ACTIVE, SessionStatus.CLOSED],
            )

    # 3. Try faculty-based lookup
    if not session:
        session = await repo.get_active_session_by_faculty(current_user.id)
    if not session:
        session = await repo.find_one(faculty_id=current_user.id, status=SessionStatus.IGNITING)
    if not session:
        session = await repo.find_one(faculty_id=current_user.id, status=SessionStatus.CLOSED)

    if session:
        resp = await _build_state_response(session)
        logger.info("CURRENT_STATE: session=%s state=%s version=%s",
            resp.get("session_id"), resp.get("state"), resp.get("version"))
        return resp

    # No active session found — return idle state
    now = datetime.now(UTC)
    logger.info("CURRENT_STATE: session=None state=IDLE")
    return {
        "status": "success",
        "state": SessionStatus.IDLE,
        "session_id": None,
        "course_name": None,
        "section": None,
        "room": None,
        "present": 0,
        "absent": 0,
        "total": 0,
        "server_time": now.isoformat(),
        "version": 0,
    }


async def _build_state_response(session) -> dict:
    """Build enriched state response from session ORM object with roster counts."""
    from app.repositories.session_repository import SessionRepository

    repo = SessionRepository()
    now = datetime.now(UTC)
    raw_status = SessionStatus.normalize(session.status if hasattr(session, 'status') else None)

    present = 0
    total = 0
    absent = 0

    if raw_status == SessionStatus.ACTIVE:
        present = await repo.get_total_present_count(session.id)
        total = await repo.get_roster_count(session.id)
        absent = total - present
    elif raw_status in (SessionStatus.IGNITING, SessionStatus.CLOSED):
        total = await repo.get_roster_count(session.id) if hasattr(session, 'id') else 0

    version_val = getattr(session, "version", 0) or 0

    resp = {
        "status": "success",
        "state": raw_status,
        "session_id": session.id if hasattr(session, 'id') else None,
        "course_name": getattr(session, 'course_code', None),
        "section": getattr(session, 'section_id', None),
        "room": getattr(session, 'room_id', None),
        "present": present,
        "absent": absent,
        "total": total,
        "server_time": now.isoformat(),
        "version": version_val,
    }

    if raw_status == SessionStatus.IGNITING:
        resp["otp_required"] = True

    return resp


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


@router.patch("/{session_id}/status", dependencies=[Depends(role_checker(["faculty", "admin"]))])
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


@router.post("/{session_id}/rescue-seed", dependencies=[Depends(role_checker(["faculty", "admin"]))])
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
