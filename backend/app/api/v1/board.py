"""
SmartBoard API Routes - JWT + Refresh Token Authentication
Implements Section 3 of SECURE_AUTH_ARCHITECTURE.md
"""

import hashlib
import hmac as hmac_lib
import json
import logging
import time
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.core.config import settings
from app.core.redis import redis_client

from app.core.firebase import db
from app.core.security import get_current_board, get_current_board_optional
from app.schemas.board_auth_schema import (
    BoardOtpRequest,
    BoardRegisterRequest,
    BoardRegisterResponse,
    BoardRefreshRequest,
    BoardRefreshResponse,
    BoardTelemetryRequest,
    PreFlightResponse,
    PreFlightSlotVerification,
)
import hashlib
from app.schemas.smartboard_schema import SmartBoardLiveScanRequest
from app.services.active_sessions_service import ActiveSessionsService
from app.services.attendance_service import AttendanceService
from app.services.board_auth_service import BoardAuthService
from app.services.session_service import SessionService
from app.services.smartboard_service import SmartBoardService

logger = logging.getLogger(__name__)
router = APIRouter()


# ─────────────────────────────────────────────────────────────
# Legacy Schemas (kept for backward compatibility)
# ─────────────────────────────────────────────────────────────

class InitiateRequest:
    otp: str
    board_id: str | None = None


class QueuedScan:
    student_id: str
    hash: str
    timestamp: str


class VaultSyncRequest:
    session_id: str
    queued_scans: list[QueuedScan]


class TerminateSessionRequest:
    session_id: str


# ─────────────────────────────────────────────────────────────
# Internal Helpers
# ─────────────────────────────────────────────────────────────

async def _get_board_context(board_data: dict) -> dict:
    """Fetch the full weekly schedule for a SmartBoard."""
    board_id = board_data.get("board_id")
    classroom_id = board_data.get("classroom_id")

    if not classroom_id:
        raise HTTPException(status_code=400, detail="Board not bound to a classroom")

    cache_key = f"board_context:v2:{board_id}"
    if redis_client:
        try:
            cached = await redis_client.get(cache_key)
            if cached:
                context = json.loads(cached)
                context["server_time"] = datetime.now(UTC).isoformat().replace("+00:00", "Z")
                context["server_timestamp_ms"] = int(time.time() * 1000)
                logger.debug("Board context cache HIT for %s", board_id)
                return context
        except Exception:
            logger.warning("Redis read failed for board_context:%s, falling back to Firestore", board_id)

    room_doc = await db.collection("classrooms").document(classroom_id).get()
    if not room_doc.exists:
        raise HTTPException(
            status_code=400,
            detail=f"Classroom '{classroom_id}' not found. Run migrate_rooms_to_classrooms.py if this board was mapped to a legacy room.",
        )

    room_data = room_doc.to_dict()
    section_id = room_data.get("section_id")
    room_name = room_data.get("name") or room_data.get("room_number") or classroom_id
    room_secret = room_data.get("room_secret")

    days_map = {
        "Monday": "monday", "Tuesday": "tuesday", "Wednesday": "wednesday",
        "Thursday": "thursday", "Friday": "friday", "Saturday": "saturday",
        "Sunday": "sunday",
    }
    weekly_schedule: dict[str, list] = {day: [] for day in days_map.values()}

    # Query timetable by section_id (not classroom_id) — matches our data model
    slots_query = db.collection("timetable_slots").where("section_id", "==", section_id) if section_id else None
    if slots_query:
        async for doc in slots_query.stream():
            data = doc.to_dict()
            if not data:
                continue
            day_key = days_map.get(data.get("day_of_week"))
            if not day_key:
                continue

            subject_id = data.get("subject_id") or data.get("subject_code")
            if subject_id:
                subject_doc = await db.collection("subjects").document(subject_id).get()
                subject_name = (
                    subject_doc.to_dict().get("name", "Unknown")
                    if subject_doc.exists
                    else subject_id
                )
            else:
                subject_name = "Unknown"

            faculty_name = "Unknown"
            f_emails = data.get("faculty_emails")
            if f_emails:
                f_id = f_emails[0]
                f_doc = await db.collection("faculties").document(f_id).get()
                if not f_doc.exists:
                    f_doc = await db.collection("users").document(f_id).get()
                if f_doc.exists:
                    faculty_name = f_doc.to_dict().get("name", f_id)

            weekly_schedule[day_key].append({
                "start_time": data["start_time"],
                "end_time": data["end_time"],
                "course_name": subject_name,
                "faculty_name": faculty_name,
            })

    for day in weekly_schedule:
        weekly_schedule[day].sort(key=lambda x: x["start_time"])

    # ── Fetch today's timetable overrides (Ghost Class support) ──
    today_str = datetime.now(UTC).strftime("%Y-%m-%d")
    today_overrides = []
    try:
        override_docs = (
            db.collection("timetable_overrides")
            .where("date", "==", today_str)
            .where("slot_room_id", "==", classroom_id)
            .stream()
        )
        async for doc in override_docs:
            data = doc.to_dict()
            data["id"] = doc.id
            today_overrides.append(data)
    except Exception as e:
        logger.warning("Failed to fetch overrides for %s: %s", classroom_id, e)

    server_ts_ms = int(time.time() * 1000)
    server_time_iso = datetime.now(UTC).isoformat().replace("+00:00", "Z")

    context = {
        "board_status": board_data.get("status", "active"),
        "reaching_status": "SUCCESS",
        "server_time": server_time_iso,
        "server_timestamp_ms": server_ts_ms,
        "location": {
            "room_id": classroom_id,
            "room_name": f"Room {room_name}",
            "room_secret": room_secret,
            "section_id": section_id,
        },
        "schedule": weekly_schedule,
        "overrides": today_overrides,
    }

    if redis_client:
        try:
            now = datetime.now(UTC)
            midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            ttl_seconds = int((midnight - now).total_seconds())
            await redis_client.set(cache_key, json.dumps(context), ex=ttl_seconds)
            logger.debug("Board context cache SET for %s (TTL=%ds)", board_id, ttl_seconds)
        except Exception:
            logger.warning("Failed to cache board context for %s in Redis", board_id)

    return context


async def _verify_board_signature(
    x_board_id: str | None = None,
    x_device_id: str | None = None,
) -> dict:
    """SmartBoard identity verification — resolves by board name (e.g. IASB-4208)."""
    board_id = x_board_id or x_device_id
    if not board_id or board_id in ("MISSING", "null", "undefined"):
        raise HTTPException(
            status_code=401,
            detail={
                "error_code": "MISSING_BOARD_ID",
                "message": "X-Board-ID or X-Device-ID header is required.",
            },
        )

    board_doc = await db.collection(SmartBoardService.COLLECTION_NAME).document(board_id).get()
    if not board_doc.exists:
        logger.warning("Unregistered SmartBoard %s tried to access API", board_id)
        raise HTTPException(
            status_code=403,
            detail={
                "error_code": "UNREGISTERED_DEVICE",
                "message": f"SmartBoard '{board_id}' is not registered in the system.",
            },
        )

    return board_doc.to_dict() or {}


# ─────────────────────────────────────────────────────────────
# Secure Auth Endpoints (Primary)
# ─────────────────────────────────────────────────────────────

@router.post("/register/request-otp")
async def request_registration_otp(request: BoardOtpRequest):
    """Step 1: Trigger an OTP to the IT Admin to authorize a new hardware registration.
    
    Accepts smartboard_id (device name) and resolves classroom_id internally.
    The SmartBoard only knows its own ID — the server maps it to the correct room.
    """
    smartboard_id = request.classroom_id  # App sends SmartBoard ID here

    # Resolve classroom_id from SmartBoard ID
    board_doc = await db.collection(SmartBoardService.COLLECTION_NAME).document(smartboard_id).get()
    if board_doc.exists:
        board_data = board_doc.to_dict()
        if board_data.get("status") == "ACTIVE":
            logger.warning(
                "Re-registration blocked: SmartBoard %s is already ACTIVE",
                smartboard_id,
            )
            raise HTTPException(
                status_code=409,
                detail={
                    "error_code": "ALREADY_REGISTERED",
                    "message": f"SmartBoard '{smartboard_id}' is already registered.",
                },
            )
        classroom_id = board_data.get("classroom_id")
        if classroom_id:
            classroom_doc = await db.collection("classrooms").document(classroom_id).get()
            if classroom_doc.exists:
                from app.services.otp_service import OTPService
                otp = await OTPService.generate_otp(
                    user_id="SYSTEM_IT_ADMIN",
                    email="ITadmin@mrcet.ac.in",
                    purpose="board_registration",
                )
                logger.debug(
                    "Registration OTP issued: SmartBoard %s → Room %s",
                    smartboard_id, classroom_id,
                )
                resp = {
                    "status": "success",
                    "message": f"Registration OTP sent for SmartBoard {smartboard_id}.",
                    "smartboard_id": smartboard_id,
                    "classroom_id": classroom_id,
                }
                return resp

    # Fallback: try direct classroom lookup (backward compat)
    classroom_doc = await db.collection("classrooms").document(smartboard_id).get()
    if classroom_doc.exists:
        from app.services.otp_service import OTPService
        otp = await OTPService.generate_otp(
            user_id="SYSTEM_IT_ADMIN",
            email="ITadmin@mrcet.ac.in",
            purpose="board_registration",
        )
        logger.info(
            "Registration OTP issued: Room %s -> ITadmin@mrcet.ac.in (PIN: %s)",
            smartboard_id, otp,
        )
        resp = {
            "status": "success",
            "message": "Registration OTP sent to the IT Administrator email.",
            "classroom_id": smartboard_id,
        }
        return resp

    raise HTTPException(
        status_code=404,
        detail=f"SmartBoard '{smartboard_id}' is not configured. Contact IT to assign this board to a classroom.",
    )


@router.post("/register", response_model=BoardRegisterResponse)
async def register_board_secure(request: BoardRegisterRequest):
    """
    Step 2: Complete SmartBoard registration with OTP verification.
    Accepts smartboard_id (device name) — resolves classroom_id internally.
    Returns board_id + refresh_token + access_token (JWT).
    """
    smartboard_id = request.classroom_id  # App sends SmartBoard ID here

    # Resolve classroom from SmartBoard mapping
    classroom_id = None
    board_doc = await db.collection(SmartBoardService.COLLECTION_NAME).document(smartboard_id).get()
    if board_doc.exists:
        classroom_id = board_doc.to_dict().get("classroom_id")

    if not classroom_id:
        # Fallback: direct classroom lookup
        classroom_doc = await db.collection("classrooms").document(smartboard_id).get()
        if classroom_doc.exists:
            classroom_id = smartboard_id

    if not classroom_id:
        raise HTTPException(
            status_code=404,
            detail=f"SmartBoard '{smartboard_id}' is not mapped to any classroom.",
        )

    result = await BoardAuthService.register_board_with_otp(
        fingerprint=request.hardware_fingerprint,
        otp=request.otp,
        classroom_id=classroom_id,
        smartboard_id=smartboard_id,
        device_name=request.device_name,
        metadata=request.metadata,
    )

    from app.services.audit_service import AuditService

    await AuditService.log_action(
        actor_id="SYSTEM_IT_ADMIN",
        action_type="BOARD_REGISTRATION_SECURE",
        resource="INFRASTRUCTURE",
        resource_id=request.classroom_id,
        details={
            "fingerprint": request.hardware_fingerprint[:16],
            "method": "JWT_AUTH",
            "board_id": result["board_id"],
        },
    )

    return BoardRegisterResponse(**result)


@router.post("/register/verify-otp", response_model=BoardRegisterResponse, include_in_schema=False)
async def register_board_verify_otp_alias(request: BoardRegisterRequest):
    """Alias for /register (backward compatibility)."""
    return await register_board_secure(request)


@router.post("/refresh", response_model=BoardRefreshResponse)
async def refresh_token(request: BoardRefreshRequest):
    """Exchange refresh token for a new access token (JWT)."""
    result = await BoardAuthService.refresh_access_token(request.refresh_token)
    return BoardRefreshResponse(**result)


@router.post("/auth/refresh", response_model=BoardRefreshResponse, include_in_schema=False)
async def refresh_token_alias(request: BoardRefreshRequest):
    """Alias for /refresh (backward compatibility)."""
    return await refresh_token(request)


# ─────────────────────────────────────────────────────────────
# Pre-Flight Protocol Endpoints (v6.0)
# ─────────────────────────────────────────────────────────────

@router.post("/telemetry")
async def push_board_telemetry(
    request: BoardTelemetryRequest,
    board_data: dict = Depends(get_current_board),
):
    """
    Phase 1: Proactive hardware telemetry (Daily Boot).
    Updates board document with health stats (WiFi, Storage, Version).
    """
    board_id = board_data.get("board_id")
    if not board_id:
        raise HTTPException(status_code=400, detail="Board ID not found in token")

    await db.collection(SmartBoardService.COLLECTION_NAME).document(board_id).update({
        "wifi_signal_dbm": request.wifi_signal_dbm,
        "storage_gb": request.storage_gb,
        "app_version": request.app_version,
        "last_telemetry_at": datetime.now(UTC),
    })

    return {"status": "success", "message": "Telemetry received"}


@router.get("/preflight", response_model=PreFlightResponse)
async def get_board_preflight(
    slot_id: str,
    board_data: dict = Depends(get_current_board),
):
    """
    Phase 2: Per-session warm-up and clock sync.
    Provides server time and deterministic session ID for zero-latency ignition.
    """
    # 1. Verify Slot
    slot_doc = await db.collection("timetable_slots").document(slot_id).get()
    if not slot_doc.exists:
        raise HTTPException(status_code=404, detail="Timetable slot not found")
    
    data = slot_doc.to_dict()
    
    # 2. Resolve Names
    faculty_id = data.get("faculty_id")
    subject_id = data.get("subject_id")
    
    faculty_name = "Unknown Faculty"
    if faculty_id:
        f_doc = await db.collection("users").document(faculty_id).get()
        if f_doc.exists:
            faculty_name = f_doc.to_dict().get("name", faculty_id)

    subject_name = data.get("subject_name") or subject_id or "Unknown Subject"

    # 3. Compute Deterministic Session ID (unified KDF)
    from app.core.session_id import generate_deterministic_session_id
    pre_allocated_id = generate_deterministic_session_id(slot_id=slot_id)

    return PreFlightResponse(
        status="ready",
        server_timestamp=int(time.time() * 1000),
        pre_allocated_session_id=pre_allocated_id,
        slot_verification=PreFlightSlotVerification(
            subject_id=subject_id or "UNKNOWN",
            subject_name=subject_name,
            faculty_id=faculty_id or "UNKNOWN",
            faculty_name=faculty_name,
        )
    )


# ─────────────────────────────────────────────────────────────
# Session & Operational Endpoints
# ─────────────────────────────────────────────────────────────

@router.get("/sync-context")
async def sync_board_context(
    request: Request,
    board_data: dict | None = Depends(get_current_board_optional),
):
    """Daily context sync — supports both JWT and legacy MAC authentication.
    
    NOTE: The SmartBoard app uses Firebase Firestore listeners directly after
    registration. This endpoint is kept for admin dashboard use only.
    """
    if board_data:
        return await _get_board_context(board_data)

    x_board_id = request.headers.get("X-Board-ID")
    x_device_id = request.headers.get("X-Device-ID")

    if x_board_id or x_device_id:
        legacy_data = await _verify_board_signature(
            x_board_id=x_board_id,
            x_device_id=x_device_id,
        )
        return await _get_board_context(legacy_data)

    raise HTTPException(
        status_code=401,
        detail={"error_code": "AUTH_REQUIRED", "message": "JWT or X-Board-ID required"},
    )


@router.get("/time")
async def get_high_precision_time():
    """UTC milliseconds source for SmartBoard clock synchronization."""
    return {
        "status": "success",
        "data": {
            "server_timestamp_ms": int(datetime.now(UTC).timestamp() * 1000),
        },
    }


@router.get("/overrides")
async def get_board_overrides(board=Depends(get_current_board)):
    """
    Return today's timetable overrides for this board's classroom.

    Enables the "Ghost Class" feature: if a class was moved or cancelled,
    the SmartBoard displays the override message immediately.
    The board should also attach a Firestore listener to
    timetable_overrides for real-time updates.
    """
    classroom_id = board.get("classroom_id")
    if not classroom_id:
        raise HTTPException(status_code=400, detail="Board has no assigned classroom.")

    today_str = datetime.now(UTC).strftime("%Y-%m-%d")

    docs = (
        db.collection("timetable_overrides")
        .where("date", "==", today_str)
        .where("slot_room_id", "==", classroom_id)
        .stream()
    )

    overrides = []
    async for doc in docs:
        data = doc.to_dict()
        data["id"] = doc.id
        overrides.append(data)

    return {"status": "success", "data": overrides}


# ─────────────────────────────────────────────────────────────
# Legacy Endpoints (Deprecated — kept for backward compatibility)
# ─────────────────────────────────────────────────────────────

@router.post("/session/initiate")
async def initiate_session(request: Request):
    """Verifies OTP, derives HMAC-split secret, and ignites the SmartBoard.

    SECURITY — HMAC Split-Knowledge Protocol:
      The response returns only `session_secret_half1` (22 chars of base64).
      half2 = HMAC-SHA256(device_id, half1)[:16] is derived server-side from
      the board's hardware fingerprint (X-Device-ID / board_id lookup).
      The full_secret = half1 + half2 is stored in Firestore and used for
      QR token generation/verification — but never returned over the wire.

      Anyone who intercepts the API response gets half1 only — insufficient
      to forge QR codes without the device fingerprint. Logs, error reports,
      and monitoring dashboards also see only half1.
    """
    # ──────────────────────────────────────────────────────
    # HTTPS / TLS gate — refuse to release secrets over HTTP
    # ──────────────────────────────────────────────────────
    if settings.ENVIRONMENT == "production":
        # FastAPI exposes the original scheme via request.url.scheme. When
        # behind a reverse proxy, also honor X-Forwarded-Proto.
        scheme = request.url.scheme
        forwarded_proto = request.headers.get("x-forwarded-proto", "").lower()
        is_https = scheme == "https" or forwarded_proto == "https"
        if not is_https:
            logger.error(
                "🚫 SECURITY: /board/session/initiate refused over HTTP "
                "(scheme=%s, xfp=%s, ip=%s). Session secret would have "
                "been leaked in clear text.",
                scheme, forwarded_proto, request.client.host if request.client else "?",
            )
            raise HTTPException(
                status_code=status.HTTP_426_UPGRADE_REQUIRED,
                detail={
                    "error_code": "TLS_REQUIRED",
                    "message": "Session initiation must occur over HTTPS.",
                },
            )

    body = await request.json()
    otp = body.get("otp", "")
    board_id = body.get("board_id") or request.headers.get("X-Board-ID") or request.headers.get("X-Device-ID")

    board_data = await _verify_board_signature(x_board_id=board_id)

    device_id = board_data.get("device_id") or board_data.get("fingerprint")
    if not device_id:
        logger.error("🚫 Board %s has no device_id — cannot derive half2", board_id)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": "MISSING_DEVICE_ID",
                "message": "Board has no hardware fingerprint. Complete OTP registration first.",
            },
        )

    handshake_data = await SessionService().verify_otp_and_mark_faculty(
        otp=otp, board_id=board_id,
    )

    data_block = handshake_data.get("data", {})
    half1 = data_block.get("session_secret_half1") or (
        data_block.get("session_secret", "")[:22] if data_block.get("session_secret") else None
    )
    if not half1:
        logger.error("🚫 No session_secret_half1 in handshake data for board %s", board_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error_code": "MISSING_SECRET", "message": "Session secret not found."},
        )

    session_id = data_block.get("session_id")

    # Derive half2 from hardware fingerprint — this is the HMAC split
    half2 = hmac_lib.new(
        device_id.encode("utf-8"),
        half1.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()[:16]
    full_secret = half1 + half2

    # Activate the session with the full derived secret
    await ActiveSessionsService.activate_session(session_id, full_secret)

    return {
        "status": "success",
        "session_id": session_id,
        "session_secret_half1": half1,
        "server_timestamp_ms": int(time.time() * 1000),
        "course_name": data_block.get("course_name"),
        "faculty_name": data_block.get("faculty_name"),
        "roster_count": data_block.get("roster_count"),
        "access_token": data_block.get("access_token"),
        "context_ids": data_block.get("context_ids"),
    }


@router.get("/session/resume/{room_id}")
async def resume_session(
    room_id: str,
    board_data: dict | None = Depends(get_current_board_optional),
    x_board_id: str | None = None,
    x_device_id: str | None = None,
):
    """Re-attach to an active session in the assigned room without a new OTP."""
    if not board_data and (x_board_id or x_device_id):
        board_data = await _verify_board_signature(
            x_board_id=x_board_id,
            x_device_id=x_device_id,
        )

    if board_data.get("classroom_id") != room_id and board_data.get("room_id") != room_id:
        raise HTTPException(
            status_code=403,
            detail={
                "error_code": "ROOM_MISMATCH",
                "message": f"This hardware is registered to {board_data.get('room_id')}, not {room_id}",
            },
        )

    session_service = SessionService()
    handshake_data = await session_service.get_active_session_by_room(room_id)
    handshake_data.pop("status", None)
    handshake_data.pop("message", None)

    return {"status": "success", "message": "Session recovered", "data": handshake_data}


@router.post("/sync/vault")
async def sync_vault(
    request: Request,
    board_data: dict | None = Depends(get_current_board_optional),
):
    """Process batch attendance scans from local Isar Vault (offline-resilience)."""
    body = await request.json()
    session_id = body.get("session_id", "")
    queued_scans = body.get("queued_scans", [])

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


@router.post("/session/attendance/record-live")
async def record_live_attendance(
    request: SmartBoardLiveScanRequest,
    board_data: dict | None = Depends(get_current_board_optional),
):
    """Process a single real-time registration attempt from the SmartBoard."""
    service = AttendanceService()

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


@router.post("/session/terminate")
async def terminate_session(
    request: Request,
    board_data: dict | None = Depends(get_current_board_optional),
):
    """SmartBoard-compatible bridge to the canonical session ending workflow."""
    body = await request.json()
    session_id = body.get("session_id", "")

    return await SessionService().end_session(session_id)
