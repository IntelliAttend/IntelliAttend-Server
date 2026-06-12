"""
SmartBoard Specific API Routes (v3.1 Protocol + Secure Auth v2.0)
Handles specialized native-app handshake, time-sync, and offline vault synchronization.
UPDATED: Now uses JWT + Refresh Token authentication instead of static X-Board-MAC.
Implements Section 3 of SECURE_AUTH_ARCHITECTURE.md
"""

import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request
from pydantic import BaseModel

from app.schemas.smartboard_schema import SmartBoardLiveScanRequest
from app.services.attendance_service import AttendanceService
from app.services.auth.ignition_service import IgnitionService
from app.services.session_service import SessionService

logger = logging.getLogger(__name__)
router = APIRouter()

# --- New Schemas for Secure Auth ---
from app.schemas.board_auth_schema import (
    BoardRefreshRequest,
    BoardRefreshResponse,
    BoardRegisterRequest,
    BoardRegisterResponse,
)
from app.services.board_auth_service import BoardAuthService


# --- Legacy Schemas ---
class InitiateRequest(BaseModel):
    otp: str
    board_mac: str | None = None


class QueuedScan(BaseModel):
    student_id: str
    hash: str
    timestamp: str  # ISO Date


class VaultSyncRequest(BaseModel):
    session_id: str
    queued_scans: list[QueuedScan]


class TerminateSessionRequest(BaseModel):
    session_id: str


class HeartbeatRequest(BaseModel):
    screenState: str
    uptimeSeconds: int
    appVersion: str
    timestamp: str | None = None


class TelemetryRequest(BaseModel):
    wifi_signal_dbm: int | None = None
    available_storage_gb: float | None = None
    app_version: str
    timestamp_ms: int | None = None


# --- Dependencies ---
from app.core.firebase import db
from app.core.security import get_current_board, get_current_board_optional


async def verify_board_signature(
    x_board_mac: str = Header(None, alias="X-Board-MAC"),
    x_device_id: str = Header(None, alias="X-Device-ID"),
):
    """
    Legacy Security Guard (Deprecated): 
    This dependency is kept for backward compatibility during transition.
    Supports both X-Board-MAC (v5.3) and X-Device-ID (v5.4) headers.
    NEW: Use get_current_board dependency for JWT-based auth.
    """
    hardware_id = x_board_mac or x_device_id
    
    if not hardware_id or hardware_id in ["MISSING", "null", "undefined"]:
        logger.warning("🚨 SECURITY BREACH: Request blocked - No Hardware Identity (MAC/Device-ID missing)")
        raise HTTPException(
            status_code=401, 
            detail={
                "error_code": "MISSING_HARDWARE_SIGNATURE",
                "message": "X-Board-MAC or X-Device-ID header is required for this operation."
            }
        )

    from app.services.smartboard_service import SmartBoardService

    # Look up the hash in our "smart_boards" vault
    board_doc = await db.collection(SmartBoardService.COLLECTION_NAME).document(hardware_id).get()


    if not board_doc.exists:
        logger.error(f"🚨 SECURITY ALERT: Unregistered hardware {x_board_mac} tried to access SmartBoard API!")
        raise HTTPException(
            status_code=403, 
            detail={
                "error_code": "UNREGISTERED_DEVICE",
                "message": "This hardware device is not registered in the system."
            }
        )

    return board_doc.to_dict()


# --- Internal Helpers ---
async def _get_board_context(board_data: dict):
    """
    Internal helper to fetch the FULL weekly schedule for a SmartBoard.
    Used by both /sync-context and /register/verify-otp (v5.3 Handshake).
    """
    from app.core.firebase import db

    room_id = board_data.get("room_id") or board_data.get("classroom_id")
    if not room_id:
        raise HTTPException(status_code=400, detail="Board not bound to a room")

    # 1. Fetch Room Details
    room_doc = await db.collection("classrooms").document(room_id).get()
    if not room_doc.exists:
        room_doc = await db.collection("rooms").document(room_id).get()

    room_data = room_doc.to_dict() if room_doc.exists else {}
    room_name = room_data.get("name") or room_data.get("room_number") or room_id
    room_secret = room_data.get("room_secret")

    from app.core.config import settings
    from app.services.academic.timetable_assignment_service import TimetableAssignmentService

    # Try new schema first
    try:
        new_assignments = await TimetableAssignmentService.get_all_by_classroom(room_id)
    except Exception as e:
        import logging
        logging.getLogger(__name__).debug("New schema board schedule query failed: %s", e)
        new_assignments = []

    all_slots = []
    if new_assignments:
        all_slots = new_assignments
    elif settings.LEGACY_FALLBACK_ENABLED:
        # Legacy fallback
        slots_query = db.collection("timetable_slots").where("classroom_id", "==", room_id)
        slots_stream = slots_query.stream()
        all_slots = [doc.to_dict() async for doc in slots_stream]

    # Initialize schedule structure for all days
    days_map = {
        "Monday": "monday",
        "Tuesday": "tuesday",
        "Wednesday": "wednesday",
        "Thursday": "thursday",
        "Friday": "friday",
        "Saturday": "saturday",
        "Sunday": "sunday",
    }

    weekly_schedule = {day: [] for day in days_map.values()}

    from app.core.doc_cache import get_cached_doc

    for data in all_slots:
        day_key = days_map.get(data.get("day_of_week"))

        if not day_key:
            continue

        # Resolve Subject & Faculty Name using cache
        subject_id = data.get("subject_id")
        subject_data = await get_cached_doc("subjects", subject_id) if subject_id else None
        subject_name = (
            subject_data.get("subject_name") or subject_data.get("name") or subject_id
            if subject_data
            else subject_id or "Unknown"
        )

        faculty_name = "Unknown"
        # Support faculty_ids (legacy), faculty_emails (new), or faculty_id (new)
        f_ids = data.get("faculty_ids") or data.get("faculty_emails") or ( [data.get("faculty_id")] if data.get("faculty_id") else [] )
        if f_ids:
            f_id = f_ids[0]
            # Try fetching from faculty_profiles, then faculties, then faculty
            f_data = await get_cached_doc("faculty_profiles", f_id)
            if not f_data:
                f_data = await get_cached_doc("faculties", f_id)
            if not f_data:
                f_data = await get_cached_doc("faculty", f_id)

            if f_data:
                faculty_name = f_data.get("name", f_id)

        weekly_schedule[day_key].append(
            {
                "start_time": data.get("start_time", ""),
                "end_time": data.get("end_time", ""),
                "course_name": subject_name,
                "faculty_name": faculty_name,
                "slot_id": data.get("id") or data.get("slot_id", ""),
            }
        )

    # Sort each day by start_time
    for day in weekly_schedule:
        weekly_schedule[day].sort(key=lambda x: x["start_time"])

    # 3. Add Server Time for Clock Sync
    import time
    server_ts_ms = int(time.time() * 1000)
    server_time_iso = datetime.now(UTC).isoformat().replace("+00:00", "Z")

    # 4. Resolve the current/upcoming session (session_id, NO secret)
    from app.core.session_id import generate_deterministic_session_id

    now = datetime.now(UTC)
    current_day_str = now.strftime("%A")
    current_time_str = now.strftime("%H:%M")
    day_key = days_map.get(current_day_str)

    current_session = None
    if day_key:
        current_dt = datetime.strptime(current_time_str, "%H:%M")
        buffer_minutes = 10
        from datetime import timedelta
        for slot in weekly_schedule.get(day_key, []):
            start_dt = datetime.strptime(slot["start_time"], "%H:%M")
            end_dt = datetime.strptime(slot["end_time"], "%H:%M")
            if start_dt - timedelta(minutes=buffer_minutes) <= current_dt <= end_dt:
                slot_id = slot.get("slot_id")
                if slot_id:
                    sid = generate_deterministic_session_id(slot_id=slot_id)
                    session_doc = await db.collection("sessions").document(sid).get()
                    if session_doc.exists:
                        s_data = session_doc.to_dict()
                        if s_data.get("status") in ("scheduled", "active"):
                            current_session = {
                                "session_id": sid,
                                "section_id": s_data.get("section_id", ""),
                                "start_time": slot["start_time"],
                                "end_time": slot["end_time"],
                                "course_name": slot["course_name"],
                                "faculty_name": slot["faculty_name"],
                            }
                break

    return {
        "board_status": board_data.get("status", "active"),
        "reaching_status": "SUCCESS",
        "server_time": server_time_iso,
        "server_timestamp_ms": server_ts_ms,
        "location": {
            "room_id": room_id,
            "room_name": f"Room {room_name}",
            "room_secret": room_secret,
        },
        "schedule": weekly_schedule,
        "current_session": current_session,
    }


# --- NEW SECURE AUTH ENDPOINTS (Section 3 of SECURE_AUTH_ARCHITECTURE.md) ---

@router.post("/register", response_model=BoardRegisterResponse)
async def register_board_secure(request: BoardRegisterRequest):
    """
    NEW SECURE REGISTRATION (v2.0):
    Implements JWT + Refresh Token authentication.
    - Accepts fingerprint + OTP + metadata
    - Returns board_id + refresh_token + access_token (JWT)
    - Implements "Force Re-bind" logic to prevent deadlocks
    """
    try:
        # v5.4 alignment: Support both 'fingerprint' and 'hardware_fingerprint'
        fingerprint = request.fingerprint or request.hardware_fingerprint
        if not fingerprint:
            raise HTTPException(status_code=422, detail="Hardware fingerprint is required")

        result = await BoardAuthService.register_board_with_otp(
            fingerprint=fingerprint,
            otp=request.otp,
            classroom_id=request.classroom_id,
            device_name=request.device_name,
            metadata=request.metadata,
        )

        # Log the registration
        from app.services.audit_service import AuditService
        await AuditService.log_action(
            actor_id="SYSTEM_IT_ADMIN",
            action_type="BOARD_REGISTRATION_SECURE",
            resource="INFRASTRUCTURE",
            resource_id=request.classroom_id,
            details={
                "fingerprint": request.fingerprint[:16],
                "method": "JWT_AUTH",
                "board_id": result.get("board_id"),
            },
        )

        return BoardRegisterResponse(**result)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Secure registration failed: {e}")
        raise HTTPException(status_code=500, detail=f"Registration failed: {str(e)}")


@router.post("/register/verify-otp", response_model=BoardRegisterResponse, include_in_schema=False)
async def register_board_verify_otp_alias(request: BoardRegisterRequest):
    """v5.4 Alias for /register"""
    return await register_board_secure(request)


@router.post("/refresh", response_model=BoardRefreshResponse)
async def refresh_token(request: BoardRefreshRequest):
    """
    NEW SECURE AUTH (v2.0):
    Exchange refresh token for new access token (JWT).
    - Implements token rotation (optional)
    - Returns new access_token with short expiry
    """
    try:
        result = await BoardAuthService.refresh_access_token(request.refresh_token)
        return BoardRefreshResponse(**result)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Token refresh failed: {e}")
        raise HTTPException(status_code=500, detail="Internal server error during token refresh")


@router.post("/auth/refresh", response_model=BoardRefreshResponse, include_in_schema=False)
async def refresh_token_alias(request: BoardRefreshRequest):
    """v5.4 Alias for /refresh"""
    return await refresh_token(request)


@router.get("/preflight")
async def board_preflight(
    slot_id: str,
    board_data: dict = Depends(get_current_board),
):
    """
    T-3 Pre-flight Check: Resolves deterministic session_id for the upcoming class.

    Auth: Bearer token required.
    Cost: 0 Firestore reads in the common case (Redis fast path via precreated key).
    Returns session_id — NO session_secret (delivered at T+1 after OTP verify).
    """
    import time

    from app.core.redis import redis_client
    from app.core.session_id import generate_deterministic_session_id

    # 1. Resolve slot data
    from app.services.academic.timetable_assignment_service import TimetableAssignmentService

    assignment = await TimetableAssignmentService.get_by_id(slot_id)
    slot_data = None

    if assignment:
        slot_data = assignment
    else:
        from app.core.config import settings
        if settings.LEGACY_FALLBACK_ENABLED:
            slot_doc = await db.collection("timetable_slots").document(slot_id).get()
            if slot_doc.exists:
                slot_data = slot_doc.to_dict()
                slot_data["id"] = slot_doc.id

    if not slot_data:
        raise HTTPException(status_code=404, detail="Timetable slot not found")

    # 2. Verify board owns this classroom
    board_id = board_data.get("board_id") or board_data.get("id") or board_data.get("device_id")
    slot_classroom = slot_data.get("classroom_id")
    board_classroom = board_data.get("classroom_id") or board_data.get("room_id")

    if slot_classroom and board_classroom and slot_classroom != board_classroom:
        logger.warning("Board %s denied preflight for slot %s: classroom mismatch", board_id, slot_id)
        raise HTTPException(
            status_code=403,
            detail="SLOT_OWNERSHIP_MISMATCH: This timetable slot does not belong to this board's classroom",
        )

    # 3. Generate deterministic session_id
    session_id = generate_deterministic_session_id(slot_id=slot_id)

    # 4. Fast path: Redis precreated key (0 Firestore reads)
    if redis_client:
        try:
            precreated = await redis_client.get(f"precreated:{session_id}")
            if precreated:
                logger.debug("Preflight: session %s found in Redis (precreated)", session_id)
                return {
                    "status": "ready",
                    "server_timestamp_ms": int(time.time() * 1000),
                    "session_id": session_id,
                }
        except Exception as e:
            logger.debug("Preflight: Redis precreated check failed: %s", e)

    # 5. Check Firestore for existing session
    existing_doc = await db.collection("sessions").document(session_id).get()
    if existing_doc.exists:
        existing_status = (existing_doc.to_dict() or {}).get("status")
        if existing_status in ("scheduled", "pre-allocated", "igniting", "active"):
            logger.debug("Preflight: session %s already %s — no-op", session_id, existing_status)
            return {
                "status": "ready",
                "server_timestamp_ms": int(time.time() * 1000),
                "session_id": session_id,
            }

    # 6. Pre-allocate session (edge case: WarmingService didn't fire)
    from app.core.firebase import SERVER_TIMESTAMP
    from app.core.geofence import fetch_room_geofence

    session_doc = {
        "session_id": session_id,
        "status": "scheduled",
        "smart_board_id": board_id,
        "slot_id": slot_id,
        "classroom_id": slot_data.get("classroom_id"),
        "section_id": slot_data.get("section_id"),
        "subject_id": slot_data.get("subject_id"),
        "subject_name": slot_data.get("subject_name"),
        "faculty_id": slot_data.get("faculty_id"),
        "faculty_name": slot_data.get("faculty_name"),
        "faculty_emails": slot_data.get("faculty_emails", []),
        "preflighted_at": SERVER_TIMESTAMP,
    }

    try:
        classroom_id = slot_data.get("classroom_id")
        if classroom_id:
            gf = await fetch_room_geofence(classroom_id)
            if gf.get("lat") is not None and gf.get("lng") is not None:
                session_doc["geofence"] = {
                    "lat": gf["lat"],
                    "lng": gf["lng"],
                    "radius_meters": gf.get("radius", 40),
                }
    except Exception as e:
        logger.debug("Preflight: geofence unavailable for %s: %s", session_id, e)

    try:
        await db.collection("sessions").document(session_id).set(session_doc, merge=True)
        logger.info("Preflight: pre-allocated session %s for board %s slot %s", session_id, board_id, slot_id)
    except Exception as e:
        logger.error("Preflight: failed to create session %s: %s", session_id, e)
        raise HTTPException(status_code=500, detail="Failed to pre-allocate session")

    return {
        "status": "ready",
        "server_timestamp_ms": int(time.time() * 1000),
        "session_id": session_id,
    }


@router.get("/ready")
async def board_ready(
    board_data: dict = Depends(get_current_board),
):
    """
    Boot Canary — lightweight registration check (v5.8+).

    Board calls on every boot:
    - 200 + board_id → transitions to IdleScreen
    - 403 BOARD_NOT_FOUND → stays on BootScreen
    - 401 → refresh token and retry

    Cost: 0 Firestore reads (JWT decode + in-memory board_data only).
    """
    return {
        "status": "registered",
        "board_id": board_data.get("board_id") or board_data.get("id") or board_data.get("device_id"),
    }


@router.post("/heartbeat")
async def board_heartbeat(
    body: HeartbeatRequest,
    board_data: dict = Depends(get_current_board),
):
    """
    Heartbeat — sent every 5 minutes from IdleScreen and AttendanceScreen.

    200: status ok (includes authoritative session context)
    Uses Redis for heartbeat storage (10-min TTL). Firestore write ONLY on
    screen state change (rare) to save costs.

    Returns authoritative session context from board:session:{board_id} Redis
    key so the board always knows if its session is still active, even if it
    missed a WebSocket message.
    """
    import json

    from app.core.firebase import SERVER_TIMESTAMP
    from app.core.redis import redis_client

    board_id = board_data.get("board_id") or board_data.get("id") or board_data.get("device_id")
    logger.debug("Heartbeat: board=%s state=%s uptime=%ds app=%s", board_id, body.screenState, body.uptimeSeconds, body.appVersion)

    cache_key = f"board:heartbeat:{board_id}"
    try:
        if redis_client:
            cached = await redis_client.get(cache_key)
            prev_state = json.loads(cached).get("screen_state") if cached else None
            await redis_client.set(
                cache_key,
                json.dumps({
                    "screen_state": body.screenState,
                    "uptime": body.uptimeSeconds,
                    "app_version": body.appVersion,
                    "last_seen": datetime.now(UTC).isoformat(),
                }),
                ex=600,
            )
            if prev_state != body.screenState or prev_state is None:
                await db.collection("smart_boards").document(board_data["id"]).update({
                    "last_seen_at": SERVER_TIMESTAMP,
                    "telemetry.screen_state": body.screenState,
                    "telemetry.uptime_seconds": body.uptimeSeconds,
                    "telemetry.app_version": body.appVersion,
                })
        else:
            await db.collection("smart_boards").document(board_data["id"]).update({
                "last_seen_at": SERVER_TIMESTAMP,
                "telemetry.screen_state": body.screenState,
                "telemetry.uptime_seconds": body.uptimeSeconds,
                "telemetry.app_version": body.appVersion,
            })
    except Exception as e:
        logger.warning("Heartbeat: failed %s", e)

    session_context = None
    try:
        if redis_client:
            raw = await redis_client.get(f"board:session:{board_id}")
            if raw:
                session_context = json.loads(raw)
    except Exception:
        pass

    return {
        "status": "ok",
        "server_time": datetime.now(UTC).isoformat(),
        "session": session_context,
    }


@router.post("/telemetry")
async def board_telemetry(
    body: TelemetryRequest,
    board_data: dict = Depends(get_current_board),
):
    """
    Telemetry — sent on boot and periodically (v5.8+).

    Reports hardware health: wifi signal strength, available storage, app version.
    Cost: 1 Firestore write per board per boot (~3/day).
    200: status ok
    """
    from app.core.firebase import SERVER_TIMESTAMP

    board_id = board_data.get("board_id") or board_data.get("id") or board_data.get("device_id")
    logger.debug("Telemetry: board=%s signal=%s storage=%s app=%s", board_id, body.wifi_signal_dbm, body.available_storage_gb, body.app_version)

    try:
        updates = {
            "last_seen_at": SERVER_TIMESTAMP,
            "telemetry.app_version": body.app_version,
        }
        if body.wifi_signal_dbm is not None:
            updates["telemetry.wifi_signal_dbm"] = body.wifi_signal_dbm
        if body.available_storage_gb is not None:
            updates["telemetry.available_storage_gb"] = body.available_storage_gb
        if body.timestamp_ms is not None:
            updates["telemetry.reported_at_ms"] = body.timestamp_ms

        await db.collection("smart_boards").document(board_data["id"]).update(updates)
    except Exception as e:
        logger.warning("Telemetry: failed to update smart_boards doc: %s", e)

    return {"status": "ok"}


# --- LEGACY ENDPOINTS (Updated for backward compatibility) ---

@router.get("/sync-context")
async def sync_board_context(
    request: Request,
    board_data: dict | None = Depends(get_current_board_optional),
):

    """
    Step 2: The Daily Context Sync (v5.4)
    Supports both JWT (v5.4) and Legacy MAC (v5.3) headers.
    """
    # 1. Try JWT Auth first (get_current_board handles this)
    if board_data:
        return await _get_board_context(board_data)

    # 2. Fallback to Legacy MAC / Device-ID
    x_board_mac = request.headers.get("X-Board-MAC")
    x_device_id = request.headers.get("X-Device-ID")
    hardware_id = x_board_mac or x_device_id
    
    if hardware_id:
        legacy_data = await verify_board_signature(x_board_mac=x_board_mac, x_device_id=x_device_id)
        return await _get_board_context(legacy_data)


    raise HTTPException(
        status_code=401,
        detail={"error_code": "AUTH_REQUIRED", "message": "JWT or X-Board-MAC required"}
    )


@router.post("/session/initiate")
async def initiate_session(
    request: InitiateRequest,
    board_data: dict | None = Depends(get_current_board_optional),
    x_board_mac: str = Header(None, alias="X-Board-MAC"),
    x_device_id: str = Header(None, alias="X-Device-ID"),
):

    """
    Verifies OTP and ignites the native SmartBoard application (v3.2)
    UPDATED: Now uses JWT authentication via get_current_board.
    Supports legacy X-Board-MAC header for backward compatibility.
    """
    try:
        # For legacy support: if no JWT, fall back to X-Board-MAC or X-Device-ID
        hardware_id = x_board_mac or x_device_id or request.board_mac
        if not board_data and hardware_id:
            board_data = await verify_board_signature(x_board_mac=x_board_mac, x_device_id=x_device_id)


        board_id = (
            board_data.get("board_id")
            or board_data.get("id")
            or board_data.get("device_id")
        ) if board_data else None

        # Delegate to IgnitionService
        handshake_data = await IgnitionService.activate_session(
            otp=request.otp,
            board_id=board_id,
            hardware_id=hardware_id,
        )


        # High-Precision Handshake Alignment (v5.2)
        import time
        server_ts_ms = int(time.time() * 1000)

        # Flattened for SmartBoard UI
        data_block = handshake_data.get("data", {})

        return {
            "status": "success",
            "session_id": data_block.get("session_id"),
            "session_secret_half1": data_block.get("session_secret_half1"),
            "websocket_url": data_block.get("websocket_url"),
            "websocket_protocol": data_block.get("websocket_protocol"),
            "server_timestamp_ms": server_ts_ms,
            "course_name": data_block.get("course_name"),
            "faculty_name": data_block.get("faculty_name"),
            "roster_count": data_block.get("roster_count"),
            "access_token": data_block.get("access_token"),
            "context_ids": data_block.get("context_ids"),
        }
    except HTTPException as e:
        raise e
    except Exception as e:
        logger.error(f"Handshake failed: {e}")
        raise HTTPException(status_code=500, detail="Internal server error during handshake")


@router.get("/time")
async def get_high_precision_time():
    """
    UTC Milliseconds source for SmartBoard clock synchronization.
    """
    return {
        "status": "success",
        "data": {
            "server_timestamp_ms": int(datetime.now(UTC).timestamp() * 1000)
        }
    }


@router.post("/sync/vault")
async def sync_vault(
    request: VaultSyncRequest, 
    board_data: dict | None = Depends(get_current_board_optional),
    legacy_board_data: dict = Depends(verify_board_signature),
):

    """
    Offline-Resilience Batch Sync (v5.2):
    UPDATED: Now uses JWT authentication via get_current_board.
    Supports legacy X-Board-MAC header for backward compatibility.
    - HANDLES: QueuedScan list from local Isar Vault.
    """
    # Prefer JWT auth, fall back to legacy
    if not board_data and legacy_board_data:
        board_data = legacy_board_data

    """
    Offline-Resilience: Process batch attendance scans from local Isar Vault.
    REACTIVE v3.1: Writes to Firestore, which streams back to the SmartBoard.
    """
    service = AttendanceService()

    async def process_single_scan(scan: QueuedScan):
        try:
            # Convert ISO to ms for our TOTP validator
            ts_ms = int(
                datetime.fromisoformat(scan.timestamp.replace("Z", "+00:00")).timestamp() * 1000
            )

            await service.mark_attendance(
                session_id=request.session_id,
                student_id=scan.student_id,
                qr_token=scan.hash,
                scan_timestamp=ts_ms,
                is_offline=True,
            )
            return {"student_id": scan.student_id, "status": "success"}
        except Exception as e:
            return {"student_id": scan.student_id, "status": "failed", "error": str(e)}

    # Process in chunks of 20 to avoid Firestore contention
    import asyncio

    all_results = []
    chunk_size = 20

    for i in range(0, len(request.queued_scans), chunk_size):
        chunk = request.queued_scans[i:i + chunk_size]
        tasks = [process_single_scan(scan) for scan in chunk]
        chunk_results = await asyncio.gather(*tasks)
        all_results.extend(chunk_results)

    return {
        "status": "success",
        "processed_count": len(request.queued_scans),
        "results": all_results,
    }


@router.post("/session/attendance/record-live")
async def record_live_attendance(
    request: SmartBoardLiveScanRequest, 
    board_data: dict | None = Depends(get_current_board_optional),
    legacy_board_data: dict = Depends(verify_board_signature),
):

    """
    Step 4: The Live Pulse (v5.2)
    UPDATED: Now uses JWT authentication via get_current_board.
    Supports legacy X-Board-MAC header for backward compatibility.
    Processes a single, real-time registration attempt from the SmartBoard.
    """
    # Prefer JWT auth, fall back to legacy
    if not board_data and legacy_board_data:
        board_data = legacy_board_data

    try:
        service = AttendanceService()

        # Room matching is handled inside the service logic with session verification
        result = await service.record_board_attendance(
            student_id=request.student_id,
            session_id=request.session_id,
            room_id=request.room_id,
            entry_type=request.entry_type,
            timestamp_ms=request.timestamp_ms,
        )

        return {
            "status": "success",
            "message": "Registration attempt successfully recorded.",
            "attendance_id": result.get("id"),
            "student_id": request.student_id,
        }
    except HTTPException as e:
        raise e
    except Exception as e:
        logger.error(f"Live scan failed for student {request.student_id}: {e}")
        raise HTTPException(
            status_code=500, detail={"error_code": "LIVE_SCAN_FAILED", "message": str(e)}
        )


@router.post("/session/terminate")
async def terminate_session(
    request: TerminateSessionRequest, 
    board_data: dict | None = Depends(get_current_board_optional),
    legacy_board_data: dict = Depends(verify_board_signature),
):

    """
    SmartBoard-compatible bridge to the canonical session ending workflow.
    UPDATED: Now uses JWT authentication via get_current_board.
    """
    # Prefer JWT auth, fall back to legacy
    if not board_data and legacy_board_data:
        board_data = legacy_board_data

    try:
        return await SessionService().end_session(request.session_id)
    except HTTPException as e:
        raise e
    except Exception as e:
        logger.error("SmartBoard termination failed for session %s: %s", request.session_id, e)
        raise HTTPException(status_code=500, detail="Internal server error during termination")


# --- LEGACY ENDPOINTS (Deprecated) ---

@router.post("/register/request-otp")
async def request_registration_otp(request: BoardRegisterRequest):
    """
    Administrative Handshake Step 1 (Deprecated):
    Trigger an OTP to the IT Admin to authorize a new hardware registration.
    NEW: Use /register endpoint with JWT auth instead.
    """
    from app.core.firebase import db
    from app.services.otp_service import OTPService

    # 1. Validate Classroom
    classroom_doc = await db.collection("classrooms").document(request.classroom_id).get()
    if not classroom_doc.exists:
        raise HTTPException(status_code=404, detail=f"Classroom {request.classroom_id} not found")

    # 2. Generate and Dispatch OTP
    try:
        otp = await OTPService.generate_otp(
            user_id="SYSTEM_IT_ADMIN",
            email="ITadmin@mrcet.ac.in",
            purpose="board_registration",
        )

        logger.info(
            f"OTP Flow: Registration challenge issued for Room {request.classroom_id} -> ITadmin@mrcet.ac.in"
        )

        return {
            "status": "success",
            "message": "Registration OTP sent to the IT Administrator email.",
        }
    except Exception as e:
        logger.error(f"OTP Generation failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to dispatch security PIN")
