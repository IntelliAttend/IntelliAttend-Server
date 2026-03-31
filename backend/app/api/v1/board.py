"""
SmartBoard Specific API Routes (v3.1 Protocol)
Handles specialized native-app handshake, time-sync, and offline vault synchronization.
"""

import logging
from datetime import UTC, datetime

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Depends
from pydantic import BaseModel

from app.services.attendance_service import AttendanceService
from app.services.session_service import SessionService

logger = logging.getLogger(__name__)
router = APIRouter()

# --- Schemas ---

class InitiateRequest(BaseModel):
    otp: str
    board_mac: str | None = None

class QueuedScan(BaseModel):
    student_id: str
    hash: str
    timestamp: str  # ISO Date

class BoardRegistrationRequest(BaseModel):
    classroom_id: str
    hardware_fingerprint: str  # The SHA-256 hash of SMBIOS + MachineGUID + CPU ID
    device_name: str | None = None
    roster_count: int | None = 60 # Default capacity for attendance grid

class VaultSyncRequest(BaseModel):
    session_id: str
    queued_scans: list[QueuedScan]

# --- Dependencies ---

from app.core.firebase import db

async def verify_board_signature(x_board_mac: str = Header(None, alias="X-Board-MAC")):
    """
    Security Guard (Dependency): Verifies the hardware signature from headers.
    """
    if not x_board_mac:
        logger.warning("ALARM: Request blocked - No Hardware Signature (X-Board-MAC missing)")
        raise HTTPException(status_code=401, detail="No Hardware Signature")

    # Look up the hash in our "smartboards" vault
    board_doc = await db.collection("smartboards").document(x_board_mac).get()

    if not board_doc.exists:
        logger.error(f"ALARM: Unregistered hardware {x_board_mac} tried to access SmartBoard API!")
        raise HTTPException(status_code=403, detail="Device Unregistered")

    return board_doc.to_dict()

# --- REST Endpoints ---

from app.core.security import role_checker, get_current_user, UserProfile
from app.services.audit_service import AuditService

@router.post("/register", dependencies=[Depends(role_checker(["admin", "super_admin"]))])
async def register_smartboard(
    request: BoardRegistrationRequest,
    current_admin: UserProfile = Depends(get_current_user)
):
    """
    Step 1: Register the physical SmartBoard hardware with its classroom.
    - REQUIRES: Admin/Super Admin authentication.
    - BINDING: SHA-256 Silicon Fingerprint to ClassroomID.
    """
    try:
        success = await SessionService().register_board(
            classroom_id=request.classroom_id,
            fingerprint=request.hardware_fingerprint,
            device_name=request.device_name,
            roster_count=request.roster_count
        )
        
        # Log the registration for security auditing
        await AuditService.log_action(
            actor_id=current_admin.id,
            action_type="BOARD_REGISTRATION",
            resource="INFRASTRUCTURE",
            resource_id=request.classroom_id,
            details={
                "fingerprint": request.hardware_fingerprint,
                "device_name": request.device_name,
                "admin_id": current_admin.id
            }
        )

        return {
            "status": "success",
            "message": f"SmartBoard hardware successfully bound to classroom {request.classroom_id}",
            "fingerprint": request.hardware_fingerprint
        }
    except Exception as e:
        logger.error(f"Registration failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/session/initiate")
async def initiate_session(
    request: InitiateRequest,
    board_data: dict = Depends(verify_board_signature),
    x_board_mac: str = Header(None, alias="X-Board-MAC")
):
    """
    Verifies OTP and ignites the native SmartBoard application (v3.2)
    Uses verify_board_signature dependency for Zero-Trust.
    """
    try:
        # Delegate to SessionService
        handshake = await SessionService().verify_otp_and_mark_faculty(
            otp=request.otp,
            board_mac=x_board_mac
        )

        # High-Precision Handshake Alignment (v5.2)
        import time
        server_ts_ms = int(time.time() * 1000)

        return {
            "status": "success",
            "data": {
                **handshake,
                "server_timestamp_ms": server_ts_ms  # Anchor for SmartBoard Drift Offset
            }
        }
    except HTTPException as e:
        raise e
    except Exception as e:
        logger.error(f"Handshake failed: {e}")
        raise HTTPException(status_code=500, detail="Internal server error during handshake")



@router.get("/session/resume/{room_id}")
async def resume_session(
    room_id: str,
    board_data: dict = Depends(verify_board_signature),
    x_board_mac: str = Header(None, alias="X-Board-MAC")
):
    """
    Recovery Flow: Allows a SmartBoard to re-attach to an active session 
    in its assigned room without a new OTP.
    Uses verify_board_signature for Zero-Trust.
    """
    try:
        # Check if the board is actually assigned to this room
        if board_data.get("classroom_id") != room_id:
             raise HTTPException(
                status_code=403,
                detail={
                    "error_code": "ROOM_MISMATCH",
                    "message": f"This hardware is registered to {board_data.get('classroom_id')}, not {room_id}"
                }
            )

        # Delegate to SessionService
        session_service = SessionService()
        handshake_data = await session_service.get_active_session_by_room(room_id)
        
        return {
            "status": "success",
            "message": "Session recovered",
            "data": handshake_data
        }
    except HTTPException as e:
        raise e
    except Exception as e:
        logger.error(f"Session recovery failed for room {room_id}: {e}")
        raise HTTPException(status_code=500, detail="Internal server error during session recovery")


@router.get("/time")
async def get_high_precision_time():
    """
    UTC Milliseconds source for SmartBoard clock synchronization.
    """
    return { "timestamp": int(datetime.now(UTC).timestamp() * 1000) }

@router.post("/sync/vault")
async def sync_vault(
    request: VaultSyncRequest,
    board_data: dict = Depends(verify_board_signature)
):
    """
    Offline-Resilience Batch Sync (v5.2): 
    - REQUIRES: X-Board-MAC hardware header (Zero-Trust).
    - HANDLES: QueuedScan list from local Isar Vault.
    """
    """
    Offline-Resilience: Process batch attendance scans from local Isar Vault.
    REACTIVE v3.1: Writes to Firestore, which streams back to the SmartBoard.
    """
    service = AttendanceService()

    async def process_single_scan(scan: QueuedScan):
        try:
            # Convert ISO to ms for our TOTP validator
            ts_ms = int(datetime.fromisoformat(scan.timestamp.replace("Z", "+00:00")).timestamp() * 1000)

            await service.mark_attendance(
                session_id=request.session_id,
                student_id=scan.student_id,
                qr_token=scan.hash,
                scan_timestamp=ts_ms,
                is_offline=True
            )
            return {"student_id": scan.student_id, "status": "success"}
        except Exception as e:
            return {"student_id": scan.student_id, "status": "failed", "error": str(e)}

    # Process in chunks of 20 to avoid Firestore contention
    import asyncio
    all_results = []
    chunk_size = 20

    for i in range(0, len(request.queued_scans), chunk_size):
        chunk = request.queued_scans[i:i+chunk_size]
        tasks = [process_single_scan(scan) for scan in chunk]
        chunk_results = await asyncio.gather(*tasks)
        all_results.extend(chunk_results)

    return {
        "status": "success",
        "processed_count": len(request.queued_scans),
        "results": all_results
    }
