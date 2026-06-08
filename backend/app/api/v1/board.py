"""
SmartBoard API Routes — SmartBoard ↔ Server Integration (v5.8+)
Auth Model: Firebase Bearer Token only (no X-Device-ID, no hardware binding)
"""

import json
import logging
import secrets
import time
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status
from google.cloud.firestore_v1.base_query import FieldFilter
from pydantic import BaseModel

from app.core.constants import SessionStatus
from app.core.firebase import SERVER_TIMESTAMP, db
from app.core.geofence import fetch_room_geofence
from app.core.redis import redis_client
from app.core.security import get_current_board
from app.schemas.smartboard_schema import SmartBoardLiveScanRequest
from app.services.attendance_service import AttendanceService

logger = logging.getLogger(__name__)
router = APIRouter()


class BoardInitiateRequest(BaseModel):
    otp: str


class HeartbeatRequest(BaseModel):
    boardId: str
    screenState: str
    uptimeSeconds: int
    appVersion: str
    timestamp: str | None = None


class TelemetryRequest(BaseModel):
    boardId: str
    wifi_signal_dbm: int | None = None
    available_storage_gb: float | None = None
    app_version: str
    timestamp_ms: int | None = None


# ──────────────────────────────────────────────
# 6.2 GET /api/v1/board/timetable
# ──────────────────────────────────────────────
@router.get("/timetable")
async def get_board_timetable(
    classroom_id: str,
    day_of_week: str | None = None,
    board_data: dict = Depends(get_current_board),
):
    """Returns today's slots for the board's classroom.

    Auth: Bearer token required (SmartBoard identity).
    Uses timetable_assignments (new schema) with legacy timetable_slots fallback.
    """
    from app.services.timetable_assignment_service import TimetableAssignmentService

    day = day_of_week or datetime.now().strftime("%A")

    try:
        enriched = await TimetableAssignmentService.get_by_classroom_and_day(
            classroom_id, day
        )
    except Exception:
        enriched = []

    if enriched:
        slots = []
        for a in enriched:
            slots.append({
                "slot_id": a.get("id", ""),
                "subject_id": a.get("subject_id"),
                "subject_name": a.get("subject_name"),
                "section_id": a.get("section_id"),
                "classroom_id": a.get("classroom_id"),
                "faculty_emails": a.get("faculty_emails", []),
                "faculty_name": a.get("faculty_name"),
                "day_of_week": day,
                "start_time": a.get("start_time"),
                "end_time": a.get("end_time"),
                "is_lab": a.get("is_lab", False),
            })
        return {
            "classroom_id": classroom_id,
            "day_of_week": day,
            "server_timestamp_ms": int(time.time() * 1000),
            "slots": slots,
        }

    # Legacy fallback
    query = db.collection("timetable_slots").where(filter=FieldFilter("classroom_id", "==", classroom_id))
    if day_of_week:
        query = query.where(filter=FieldFilter("day_of_week", "==", day_of_week))

    slots: list[dict] = []
    async for doc in query.stream():
        data = doc.to_dict() or {}
        slots.append({
            "slot_id": doc.id,
            "subject_id": data.get("subject_id"),
            "subject_name": data.get("subject_name"),
            "section_id": data.get("section_id"),
            "classroom_id": data.get("classroom_id"),
            "faculty_emails": data.get("faculty_emails", []),
            "faculty_name": data.get("faculty_name"),
            "day_of_week": data.get("day_of_week"),
            "start_time": data.get("start_time"),
            "end_time": data.get("end_time"),
            "is_lab": data.get("is_lab", False),
        })

    return {
        "classroom_id": classroom_id,
        "day_of_week": day_of_week,
        "server_timestamp_ms": int(time.time() * 1000),
        "slots": slots,
    }


# ──────────────────────────────────────────────
# 6.3 GET /api/v1/board/preflight
# ──────────────────────────────────────────────
@router.get("/preflight")
async def get_board_preflight(
    slot_id: str,
    board_data: dict = Depends(get_current_board),
):
    """Pre-allocates a session ID for the upcoming class.

    Auth: Bearer token required.
    Side effect: Creates active_sessions doc with status "pre-allocated".
    Returns deterministic session ID for zero-latency ignition.
    """
    from app.services.timetable_assignment_service import TimetableAssignmentService

    assignment = await TimetableAssignmentService.get_by_id(slot_id)
    slot_data = None

    if assignment:
        slot_data = assignment
    else:
        slot_doc = await db.collection("timetable_slots").document(slot_id).get()
        if slot_doc.exists:
            slot_data = slot_doc.to_dict()
            slot_data["id"] = slot_doc.id

    if not slot_data:
        raise HTTPException(status_code=404, detail="Timetable slot not found")

    board_id = board_data.get("board_id") or board_data.get("id")
    slot_classroom = slot_data.get("classroom_id")
    board_classroom = board_data.get("classroom_id")

    if slot_classroom and board_classroom and slot_classroom != board_classroom:
        logger.warning(
            "Board %s denied preflight for slot %s: classroom mismatch",
            board_id, slot_id,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="SLOT_OWNERSHIP_MISMATCH: This timetable slot does not belong to this board's classroom",
        )

    from app.core.session_id import generate_deterministic_session_id
    pre_allocated_id = generate_deterministic_session_id(slot_id=slot_id)

    # ── Check for pre-created session (v5.4) ─────────────────────────────
    # WarmingService may have already pre-created this session from the
    # timetable with session_secret_half1, full metadata, and hydrated Redis.
    # If so, skip redundant doc writes and OTP generation — just return the ID.
    existing_doc = await db.collection("sessions").document(pre_allocated_id).get()
    if existing_doc.exists:
        existing_status = (existing_doc.to_dict() or {}).get("status")
        if existing_status in ("scheduled", "pre-allocated", "igniting", "active"):
            logger.info(
                "Preflight: session %s already %s — skipping pre-allocation",
                pre_allocated_id, existing_status,
            )
            return {
                "status": "ready",
                "server_timestamp": int(time.time() * 1000),
                "pre_allocated_session_id": pre_allocated_id,
            }

    otp = "".join(secrets.choice("0123456789") for _ in range(6))
    session_secret_half1 = secrets.token_urlsafe(16)

    active_session_data = {
        "session_id": pre_allocated_id,
        "status": SessionStatus.PRE_ALLOCATED,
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
        active_session_data["geofence"] = await _build_geofence_for_preflight(
            slot_data.get("classroom_id"),
        )
    except Exception as e:
        logger.warning("Preflight: geofence unavailable for %s: %s", pre_allocated_id, e)

    try:
        await db.collection("sessions").document(pre_allocated_id).set(
            active_session_data, merge=True,
        )
        logger.info(
            "Preflight: pre-allocated session %s for board %s slot %s",
            pre_allocated_id, board_id, slot_id,
        )
    except Exception as e:
        logger.error("Preflight: failed to write ActiveSession %s: %s", pre_allocated_id, e)

    if redis_client:
        try:
            otp_index_key = f"session_auth:otp:{otp}"
            auth_key = f"session_auth:{pre_allocated_id}"
            auth_payload = json.dumps({
                "otp": otp,
                "session_secret_half1": session_secret_half1,
                "smartboard_id": board_id,
                "faculty_id": slot_data.get("faculty_id"),
                "classroom_id": slot_data.get("classroom_id"),
                "section_id": slot_data.get("section_id"),
                "subject_id": slot_data.get("subject_id"),
                "created_at": time.time(),
            })
            pipe = redis_client.pipeline()
            pipe.setex(otp_index_key, 180, pre_allocated_id)
            pipe.setex(auth_key, 180, auth_payload)
            await pipe.execute()
        except Exception as e:
            logger.error("Preflight: failed to write OTP to Redis: %s", e)

    return {
        "status": "ready",
        "server_timestamp": int(time.time() * 1000),
        "pre_allocated_session_id": pre_allocated_id,
    }


# ──────────────────────────────────────────────
# 6.1 GET /api/v1/board/time
# ──────────────────────────────────────────────
@router.get("/time")
async def get_high_precision_time(
    board_data: dict = Depends(get_current_board),
):
    """Clock sync.

    Auth: Bearer token required.
    Returns server time in milliseconds.
    """
    return {
        "serverTime": int(datetime.now(UTC).timestamp() * 1000),
    }


# ──────────────────────────────────────────────
# 6.1b GET /api/v1/board/ready (boot canary)
# ──────────────────────────────────────────────
@router.get("/ready")
async def board_ready(
    board_data: dict = Depends(get_current_board),
):
    """Boot canary — lightweight registration check.

    Board calls this on every boot:
    - 200 → transitions to IdleScreen
    - 403 BOARD_NOT_FOUND → stays on BootScreen, shows "BOARD NOT REGISTERED"
    - 401 → refresh token and retry
    """
    return {
        "status": "registered",
        "board_id": board_data.get("board_id") or board_data.get("id"),
    }


# ──────────────────────────────────────────────
# 7.1 POST /api/v1/board/heartbeat
# ──────────────────────────────────────────────
@router.post("/heartbeat")
async def board_heartbeat(
    body: HeartbeatRequest,
    board_data: dict = Depends(get_current_board),
):
    """Sent every 5 minutes from IdleScreen and AttendanceScreen.

    200: status ok
    403 BOARD_NOT_FOUND: server MUST return 403, not 401 — board redirects to registration
    """
    board_id = board_data.get("board_id") or board_data.get("id")
    logger.debug(
        "Heartbeat: board=%s state=%s uptime=%ds app=%s",
        board_id, body.screenState, body.uptimeSeconds, body.appVersion,
    )

    # Write heartbeat to Redis (P2 — Firestore writes every 5 min per board add up)
    # Only writes to Firestore when screen state changes (rare) to save costs.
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
            # Firestore write only on state change or if no prior heartbeat
            if prev_state != body.screenState or prev_state is None:
                await db.collection("smart_boards").document(board_data["id"]).update({
                    "last_seen_at": SERVER_TIMESTAMP,
                    "telemetry.screen_state": body.screenState,
                    "telemetry.uptime_seconds": body.uptimeSeconds,
                    "telemetry.app_version": body.appVersion,
                })
        else:
            # Fallback: write directly to Firestore if Redis unavailable
            await db.collection("smart_boards").document(board_data["id"]).update({
                "last_seen_at": SERVER_TIMESTAMP,
                "telemetry.screen_state": body.screenState,
                "telemetry.uptime_seconds": body.uptimeSeconds,
                "telemetry.app_version": body.appVersion,
            })
    except Exception as e:
        logger.warning("Heartbeat: failed %s", e)

    # ── Session context awareness ────────────────────────────────────────
    # Return authoritative session state so the board always knows whether
    # its current session is still active, even if it missed a WebSocket
    # message or the screen is showing stale data.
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


# ──────────────────────────────────────────────
# 7.2 POST /api/v1/board/telemetry
# ──────────────────────────────────────────────
@router.post("/telemetry")
async def board_telemetry(
    body: TelemetryRequest,
    board_data: dict = Depends(get_current_board),
):
    """Sent on boot and periodically.

    200: status ok
    404: acceptable if endpoint not deployed — board logs and ignores
    """
    board_id = board_data.get("board_id") or board_data.get("id")
    logger.debug(
        "Telemetry: board=%s signal=%s storage=%s app=%s",
        board_id, body.wifi_signal_dbm, body.available_storage_gb, body.app_version,
    )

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


# ──────────────────────────────────────────────
# 6.4 POST /api/v1/board/session/initiate
# ──────────────────────────────────────────────
@router.post("/session/initiate")
async def initiate_board_session(
    request: BoardInitiateRequest,
    board_data: dict = Depends(get_current_board),
):
    """Activates a session with faculty OTP.

    Auth: Bearer token required.
    Board identity resolved from Firebase token → email → smart_boards lookup.
    No X-Board-ID / X-Device-ID headers needed.
    """
    from app.services.ignition_service import IgnitionService

    board_id = board_data["id"]
    hardware_id = board_data.get("hardware_id")
    return await IgnitionService.activate_session(
        otp=request.otp, board_id=board_id, hardware_id=hardware_id,
    )


# ──────────────────────────────────────────────
# 6.5 POST /api/v1/board/session/attendance/record-live
# ──────────────────────────────────────────────
@router.post("/session/attendance/record-live")
async def record_live_attendance(
    request: SmartBoardLiveScanRequest,
    board_data: dict = Depends(get_current_board),
):
    """Records a single student scan from the SmartBoard.

    Auth: Bearer token required.
    """
    service = AttendanceService()

    result = await service.record_board_attendance(
        student_id=request.student_id,
        session_id=request.session_id,
        room_id=request.room_id,
        entry_type=request.entry_type,
        timestamp_ms=request.timestamp_ms,
    )

    return {
        "status": result.get("status", "queued"),
        "student_id": request.student_id,
    }


# ──────────────────────────────────────────────
# 6.6 POST /api/v1/board/session/terminate
# ──────────────────────────────────────────────
@router.post("/session/terminate")
async def terminate_session(
    request: Request,
    board_data: dict = Depends(get_current_board),
):
    """Ends an active session.

    Auth: Bearer token required.
    Reads from ActiveSessions (source of truth for live sessions).
    Delegates to ActiveSessionsService.end_active_session() which atomically:
      - Deletes all Redis keys (session:{id}, roster:{id}, devices:{id}, etc.)
      - Marks ActiveSessions doc → terminal status
      - Archives final state to sessions collection
    """
    body = await request.json()
    session_id = body.get("session_id", "")

    session_doc = await db.collection("sessions").document(session_id).get()
    if not session_doc.exists:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Session not found",
        )

    session_data = session_doc.to_dict()
    board_id = board_data.get("board_id") or board_data.get("id")
    board_classroom = board_data.get("classroom_id")
    session_classroom = session_data.get("classroom_id")
    if session_classroom and board_classroom and board_classroom != session_classroom:
        logger.warning(
            "Board %s denied terminate of session %s: classroom mismatch",
            board_id, session_id,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="SESSION_OWNERSHIP_MISMATCH: This board does not own this session",
        )

    from app.services.active_sessions_service import ActiveSessionsService
    await ActiveSessionsService.end_active_session(session_id, completion_status="ended")

    return {"status": "success", "message": "Session ended", "session_id": session_id}


# ──────────────────────────────────────────────
# Sync vault (offline queue) — remains optional auth
# ──────────────────────────────────────────────
@router.post("/sync/vault")
async def sync_vault(
    request: Request,
    board_data: dict = Depends(get_current_board),
):
    """Process batch attendance scans from local Isar Vault (offline-resilience)."""
    body = await request.json()
    session_id = body.get("session_id", "")
    queued_scans = body.get("queued_scans", [])

    # Verify board owns the session
    session_doc = await db.collection("sessions").document(session_id).get()
    if session_doc.exists:
        session_data = session_doc.to_dict()
        board_classroom = board_data.get("classroom_id")
        session_classroom = session_data.get("classroom_id")
        if board_classroom and session_classroom and board_classroom != session_classroom:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="SESSION_OWNERSHIP_MISMATCH: This board does not own this session",
            )
    elif db.collection("ActiveSessions"):
        active_doc = await db.collection("ActiveSessions").document(session_id).get()
        if active_doc.exists:
            active_data = active_doc.to_dict()
            board_classroom = board_data.get("classroom_id")
            session_classroom = active_data.get("classroom_id")
            if board_classroom and session_classroom and board_classroom != session_classroom:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="SESSION_OWNERSHIP_MISMATCH: This board does not own this session",
                )

    service = AttendanceService()

    async def process_single_scan(scan: dict) -> dict:
        try:
            ts_ms = int(
                datetime.fromisoformat(scan["timestamp"].replace("Z", "+00:00")).timestamp() * 1000
            )
            await service.mark_attendance(
                session_id=session_id,
                student_id=scan["student_id"],
                qr_token=scan["hash"],
                scan_timestamp=ts_ms,
                is_offline=True,
            )
            return {"student_id": scan["student_id"], "status": "success"}
        except Exception as e:
            return {"student_id": scan.get("student_id"), "status": "failed", "error": str(e)}

    import asyncio

    all_results = []
    chunk_size = 20
    for i in range(0, len(queued_scans), chunk_size):
        chunk = queued_scans[i:i + chunk_size]
        tasks = [process_single_scan(scan) for scan in chunk]
        chunk_results = await asyncio.gather(*tasks)
        all_results.extend(chunk_results)

    return {"status": "success", "processed_count": len(queued_scans), "results": all_results}


async def _build_geofence_for_preflight(classroom_id: str | None) -> dict | None:
    """Fetch classroom geofence in the Firestore wire format.

    Returns ``None`` when the classroom has no surveyed coordinates — the
    mobile Bouncer degrades gracefully (disables GPS check) and the server
    Trust Engine handles the missing data with a GPS_UNAVAILABLE flag.
    """
    if not classroom_id:
        return None
    gf = await fetch_room_geofence(classroom_id)
    if gf["lat"] is None or gf["lng"] is None:
        return None
    return {"lat": gf["lat"], "lng": gf["lng"], "radius_meters": gf["radius"]}



