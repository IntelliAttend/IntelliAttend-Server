"""
SmartBoard Specific API Routes (v3.1 Protocol)
Handles specialized native-app handshake, time-sync, and offline vault synchronization.
"""

import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Depends
from pydantic import BaseModel

from app.services.attendance_service import AttendanceService
from app.services.session_service import SessionService
from app.schemas.smartboard_schema import SmartBoardLiveScanRequest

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
    os_version: str | None = None

class VaultSyncRequest(BaseModel):
    session_id: str
    queued_scans: list[QueuedScan]

class AdminOTPRequest(BaseModel):
    hardware_fingerprint: str
    classroom_id: str

class AdminOTPVerify(BaseModel):
    otp: str
    hardware_fingerprint: str
    classroom_id: str
    device_name: str | None = None

# --- Dependencies ---

from app.core.firebase import db

async def verify_board_signature(x_board_mac: str = Header(None, alias="X-Board-MAC")):
    """
    Security Guard (Dependency): Verifies the hardware signature from headers.
    """
    if not x_board_mac:
        logger.warning("ALARM: Request blocked - No Hardware Signature (X-Board-MAC missing)")
        raise HTTPException(status_code=401, detail="No Hardware Signature")

    from app.services.smartboard_service import SmartBoardService
    # Look up the hash in our "smartboards" vault
    board_doc = await db.collection(SmartBoardService.COLLECTION_NAME).document(x_board_mac).get()

    if not board_doc.exists:
        logger.error(f"ALARM: Unregistered hardware {x_board_mac} tried to access SmartBoard API!")
        raise HTTPException(status_code=403, detail="Device Unregistered")

    return board_doc.to_dict()

# --- REST Endpoints ---

from app.core.security import role_checker, get_current_user, UserProfile
from app.services.audit_service import AuditService

@router.get("/sync-context")
async def sync_board_context(
    board_data: dict = Depends(verify_board_signature)
):
    """
    Step 2: The Daily Context Sync (v5.2)
    Figures out the room and returns the day's schedule.
    """
    from app.services.schedule_service import ScheduleService
    from app.core.firebase import db
    
    room_id = board_data.get("room_id")
    if not room_id:
        raise HTTPException(status_code=400, detail="Board not bound to a room")

    # 1. Fetch Room Details
    room_doc = await db.collection("rooms").document(room_id).get()
    room_data = room_doc.to_dict() if room_doc.exists else {}
    room_name = room_data.get("room_number", room_id)
    room_secret = room_data.get("room_secret")

    # 2. Fetch Today's Schedule for this Room
    # We need a specialized method or query in ScheduleService for Room-based schedule
    # For now, we'll query timetable_slots directly for the room
    now = datetime.now()
    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    day_name = days[now.weekday()]

    slots_query = (
        db.collection("timetable_slots")
        .where("classroom_id", "==", room_id)
        .where("day_of_week", "==", day_name)
    )
    
    slots_stream = slots_query.stream()
    today_schedule = []
    
    async for doc in slots_stream:
        data = doc.to_dict()
        
        # Resolve Subject & Faculty Name
        subject_doc = await db.collection("subjects").document(data["subject_id"]).get()
        subject_name = subject_doc.to_dict().get("subject_name", "Unknown") if subject_doc.exists else "Unknown"
        
        # Resolve Faculty Name (First one in list)
        faculty_name = "Unknown"
        faculty_email = "unknown@mrcet.ac.in"
        if data.get("faculty_ids"):
            f_id = data["faculty_ids"][0]
            f_doc = await db.collection("faculty_profiles").document(f_id).get()
            if f_doc.exists:
                f_data = f_doc.to_dict()
                faculty_name = f_data.get("name", f_id)
                faculty_email = f_data.get("email", f"{f_id}@mrcet.ac.in")

        today_schedule.append({
            "session_id": doc.id,
            "start_time": data["start_time"],
            "end_time": data["end_time"],
            "course_name": subject_name,
            "faculty_name": faculty_name,
            "faculty_email": faculty_email
        })

    # Sort by time
    today_schedule.sort(key=lambda x: x["start_time"])

    return {
        "board_status": board_data.get("status", "active"),
        "location": {
            "room_id": room_id,
            "room_name": f"Room {room_name}",
            "room_secret": room_secret # Critical for offline alphanumeric ignition (v4.1)
        },
        "today_schedule": today_schedule
    }
@router.post("/register", dependencies=[Depends(role_checker(["admin", "super_admin"]))])
async def register_smartboard(
    request: BoardRegistrationRequest,
    current_admin: UserProfile = Depends(get_current_user)
) -> dict:
    """
    Legacy Registration (v2 protocol): Still supported for direct admin bypass.
    """
    try:
        success = await SessionService().register_board(
            classroom_id=request.classroom_id,
            fingerprint=request.hardware_fingerprint,
            device_name=request.device_name,
            roster_count=request.roster_count,
            os_version=request.os_version
        )
        
        await AuditService.log_action(
            actor_id=current_admin.id,
            action_type="BOARD_REGISTRATION",
            resource="INFRASTRUCTURE",
            resource_id=request.classroom_id,
            details={"fingerprint": request.hardware_fingerprint}
        )

        return {"status": "success", "message": "Registered via Admin Bypass"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# IT Admin flow constants (v5.3 Security Hardening)
SMARTBOARD_ADMIN_EMAIL = "ITadmin@mrcet.ac.in"
SMARTBOARD_ADMIN_USER_ID = "SYSTEM_IT_ADMIN"

@router.post("/register/request-otp")
async def request_registration_otp(request: AdminOTPRequest):
    """
    Administrative Handshake Step 1:
    Trigger an OTP to the IT Admin to authorize a new hardware registration.
    """
    from app.services.otp_service import OTPService
    from app.core.firebase import db

    # 1. Validate Classroom
    classroom_doc = await db.collection("classrooms").document(request.classroom_id).get()
    if not classroom_doc.exists:
        raise HTTPException(status_code=404, detail=f"Classroom {request.classroom_id} not found")

    from app.services.smartboard_service import SmartBoardService
    # 2. Check for existing registration (Prevent accidental hijacking)
    board_ref = db.collection(SmartBoardService.COLLECTION_NAME).document(request.hardware_fingerprint)
    board_doc = await board_ref.get()
    
    if board_doc.exists:
        data = board_doc.to_dict()
        if data.get("room_id") != request.classroom_id:
             logger.warning(f"Registration Alert: Device {request.hardware_fingerprint[:8]} is already assigned to {data.get('room_id')}")

    # 3. Generate and Dispatch OTP
    try:
        otp = await OTPService.generate_otp(
            user_id=SMARTBOARD_ADMIN_USER_ID,
            email=SMARTBOARD_ADMIN_EMAIL,
            purpose="board_registration"
        )
        
        logger.info(f"OTP Flow: Registration challenge issued for Room {request.classroom_id} -> {SMARTBOARD_ADMIN_EMAIL}")
        
        return {
            "status": "success",
            "message": "Registration OTP sent to the IT Administrator email."
        }
    except Exception as e:
        logger.error(f"OTP Generation failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to dispatch security PIN")

@router.post("/register/verify-otp")
async def verify_registration_otp(request: AdminOTPVerify):
    """
    Administrative Handshake Step 2:
    Verify the IT Admin's PIN and complete hardware binding.
    """
    from app.services.otp_service import OTPService
    
    # 1. Verify OTP
    is_valid = await OTPService.verify_otp(
        user_id=SMARTBOARD_ADMIN_USER_ID,
        otp=request.otp,
        purpose="board_registration"
    )
    
    if not is_valid:
        raise HTTPException(status_code=401, detail="Invalid or expired registration PIN")

    # 2. Execute Registration
    try:
        success = await SessionService().register_board(
            classroom_id=request.classroom_id,
            fingerprint=request.hardware_fingerprint,
            device_name=request.device_name
        )
        
        if success:
            await AuditService.log_action(
                actor_id=SMARTBOARD_ADMIN_USER_ID,
                action_type="BOARD_REGISTRATION_OTP",
                resource="INFRASTRUCTURE",
                resource_id=request.classroom_id,
                details={
                    "fingerprint": request.hardware_fingerprint,
                    "method": "OTP_VERIFIED"
                }
            )
            
            return {
                "status": "success",
                "message": f"SmartBoard hardware securely bound to classroom {request.classroom_id}",
                "fingerprint": request.hardware_fingerprint
            }
        else:
            raise Exception("Registration logic returned failure")
            
    except Exception as e:
        logger.error(f"OTP Completion failed: {e}")
        raise HTTPException(status_code=500, detail=f"Final registration phase failed: {str(e)}")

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


@router.post("/session/attendance/record-live")
async def record_live_attendance(
    request: SmartBoardLiveScanRequest,
    board_data: dict = Depends(verify_board_signature)
):
    """
    Step 4: The Live Pulse (v5.2)
    Processes a single, real-time registration attempt from the SmartBoard.
    - Zero-Trust: Hardware PIN/MAC must match.
    - Speed: Uses record_board_attendance (Trust-Bypass logic).
    """
    try:
        service = AttendanceService()
        
        # Room matching is handled inside the service logic with session verification
        result = await service.record_board_attendance(
            student_id=request.student_id,
            session_id=request.session_id,
            room_id=request.room_id,
            entry_type=request.entry_type,
            timestamp_ms=request.timestamp_ms
        )
        
        return {
            "status": "success",
            "message": "Registration attempt successfully recorded.",
            "attendance_id": result.get("id"),
            "student_id": request.student_id
        }
    except HTTPException as e:
        raise e
    except Exception as e:
        logger.error(f"Live scan failed for student {request.student_id}: {e}")
        raise HTTPException(
            status_code=500, 
            detail={"error_code": "LIVE_SCAN_FAILED", "message": str(e)}
        )
