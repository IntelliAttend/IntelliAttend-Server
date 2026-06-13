"""
SmartBoard API Routes — Firebase Auth (like mobile apps)
========================================================
The SmartBoard now authenticates EXACTLY like the faculty and student
mobile apps — via Firebase Auth with email/password.

Auth flow:
  1. Board signs in with its email + password via Firebase Auth
  2. Gets a Firebase ID Token (same as mobile apps)
  3. Sends it as `Authorization: Bearer <token>` on every request
  4. Server validates via firebase_admin.auth.verify_id_token() (same as mobile)
  5. Looks up board in smart_boards collection by email

This eliminates custom JWT management, refresh tokens, OTP registration,
and X-Board-MAC legacy auth — all replaced by Firebase's battle-tested
client SDK which handles token refresh automatically.

See: docs/smartboard/FIREBASE_AUTH_MIGRATION.md
"""

import json
import logging
import time
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.core.firebase import SERVER_TIMESTAMP, db
from app.core.json_serializer import safe_json_dumps
from app.core.redis import redis_client
from app.core.security import get_current_board

logger = logging.getLogger(__name__)
router = APIRouter()


# =========================================================================
# SCHEMAS
# =========================================================================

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


class TerminateSessionRequest(BaseModel):
    session_id: str


class VaultSyncRequest(BaseModel):
    session_id: str
    queued_scans: list[dict]


# =========================================================================
# INTERNAL HELPERS
# =========================================================================

async def _get_board_context(board_data: dict) -> dict[str, Any]:
    """Fetch the FULL weekly schedule context for a SmartBoard."""
    room_id = board_data.get("room_id") or board_data.get("classroom_id")
    if not room_id:
        raise HTTPException(status_code=400, detail="Board not bound to a room")

    room_doc = await db.collection("classrooms").document(room_id).get()
    if not room_doc.exists:
        room_doc = await db.collection("rooms").document(room_id).get()
    room_data = room_doc.to_dict() if room_doc.exists else {}
    room_name = room_data.get("name") or room_data.get("room_number") or room_id
    room_secret = room_data.get("room_secret")

    from app.core.config import settings
    from app.services.academic.timetable_assignment_service import TimetableAssignmentService

    try:
        new_assignments = await TimetableAssignmentService.get_all_by_classroom(room_id)
    except Exception:
        new_assignments = []

    all_slots = []
    if new_assignments:
        all_slots = new_assignments
    elif settings.LEGACY_FALLBACK_ENABLED:
        slots_query = db.collection("timetable_slots").where("classroom_id", "==", room_id)
        all_slots = [doc.to_dict() async for doc in slots_query.stream()]

    days_map = {"Monday": "monday", "Tuesday": "tuesday", "Wednesday": "wednesday",
                "Thursday": "thursday", "Friday": "friday", "Saturday": "saturday", "Sunday": "sunday"}
    weekly_schedule = {day: [] for day in days_map.values()}

    from app.core.doc_cache import get_cached_doc
    for data in all_slots:
        day_key = days_map.get(data.get("day_of_week"))
        if not day_key:
            continue
        subject_id = data.get("subject_id")
        subject_data = await get_cached_doc("subjects", subject_id) if subject_id else None
        subject_name = (subject_data.get("subject_name") or subject_data.get("name") or subject_id
                        if subject_data else subject_id or "Unknown")
        faculty_name = "Unknown"
        f_ids = data.get("faculty_ids") or data.get("faculty_emails") or (
            [data.get("faculty_id")] if data.get("faculty_id") else [])
        if f_ids:
            f_id = f_ids[0]
            f_data = await get_cached_doc("faculty_profiles", f_id)
            if not f_data:
                f_data = await get_cached_doc("faculties", f_id)
            if not f_data:
                f_data = await get_cached_doc("faculty", f_id)
            if f_data:
                faculty_name = f_data.get("name", f_id)
        weekly_schedule[day_key].append({
            "start_time": data.get("start_time", ""),
            "end_time": data.get("end_time", ""),
            "course_name": subject_name,
            "faculty_name": faculty_name,
            "slot_id": data.get("id") or data.get("slot_id", ""),
        })

    for day in weekly_schedule:
        weekly_schedule[day].sort(key=lambda x: x["start_time"])

    server_ts_ms = int(time.time() * 1000)
    server_time_iso = datetime.now(UTC).isoformat().replace("+00:00", "Z")

    from app.core.session_id import generate_deterministic_session_id
    now = datetime.now(UTC)
    current_day_str = now.strftime("%A")
    current_time_str = now.strftime("%H:%M")
    day_key = days_map.get(current_day_str)
    current_session = None
    if day_key:
        current_dt = datetime.strptime(current_time_str, "%H:%M")
        from datetime import timedelta
        for slot in weekly_schedule.get(day_key, []):
            start_dt = datetime.strptime(slot["start_time"], "%H:%M")
            end_dt = datetime.strptime(slot["end_time"], "%H:%M")
            if start_dt - timedelta(minutes=10) <= current_dt <= end_dt:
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
        "location": {"room_id": room_id, "room_name": f"Room {room_name}", "room_secret": room_secret},
        "schedule": weekly_schedule,
        "current_session": current_session,
    }


# =========================================================================
# LEGACY AUTH — KEPT FOR REFERENCE
# =========================================================================
#
# These were the previous authentication methods. They are commented out
# but preserved for reference in case Firebase Auth needs to be bypassed
# during prototyping or emergency fallback.
#
# 1. verify_board_signature — validated X-Board-MAC and X-Device-ID headers
#    by looking up the hardware ID directly in the smart_boards collection.
#    This had NO expiry — the board worked indefinitely once registered.
#    Replaced by: Firebase Auth (email/password) with auto-refresh tokens.
#
# 2. BoardAuthService — custom JWT + refresh token system with OTP-based
#    registration. Required the board to manage its own token lifecycle,
#    but the board firmware never implemented the refresh flow, causing
#    tokens to expire after 2 hours with no recovery.
#    Replaced by: Firebase Auth SDK handles refresh automatically.
#
# 3. GET /board/refresh — manual token refresh endpoint. Not needed because
#    Firebase SDK auto-refreshes tokens transparently.
#
# async def verify_board_signature(...)
# See: docs/smartboard/LEGACY_AUTH.md for the full archived implementation


# =========================================================================
# ENDPOINTS
# =========================================================================

@router.get("/time")
async def get_high_precision_time():
    """UTC Milliseconds source for SmartBoard clock synchronization."""
    return {
        "status": "success",
        "data": {"server_timestamp_ms": int(datetime.now(UTC).timestamp() * 1000)},
    }


@router.get("/ready")
async def board_ready(board_data: dict = Depends(get_current_board)):
    """
    Boot Canary — lightweight registration check.
    Board calls on every boot to verify it's registered and active.
    Auth: Firebase ID Token (Bearer token). Same as mobile apps.
    """
    return {
        "status": "registered",
        "board_id": board_data.get("board_id") or board_data.get("id") or board_data.get("device_id"),
    }


@router.get("/preflight")
async def board_preflight(
    slot_id: str,
    board_data: dict = Depends(get_current_board),
):
    """
    T-3 Pre-flight Check: Resolves deterministic session_id for upcoming class.
    Auth: Firebase ID Token (Bearer token). Same as mobile apps.
    """
    from app.core.session_id import generate_deterministic_session_id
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

    board_id = board_data.get("board_id") or board_data.get("id") or board_data.get("device_id")
    slot_classroom = slot_data.get("classroom_id")
    board_classroom = board_data.get("classroom_id") or board_data.get("room_id")
    if slot_classroom and board_classroom and slot_classroom != board_classroom:
        raise HTTPException(status_code=403, detail="SLOT_OWNERSHIP_MISMATCH")

    session_id = generate_deterministic_session_id(slot_id=slot_id)

    if redis_client:
        try:
            precreated = await redis_client.get(f"precreated:{session_id}")
            if precreated:
                return {"status": "ready", "server_timestamp_ms": int(time.time() * 1000), "session_id": session_id}
        except Exception:
            pass

    existing_doc = await db.collection("sessions").document(session_id).get()
    if existing_doc.exists:
        existing_status = (existing_doc.to_dict() or {}).get("status")
        if existing_status in ("scheduled", "pre-allocated", "igniting", "active"):
            return {"status": "ready", "server_timestamp_ms": int(time.time() * 1000), "session_id": session_id}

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
    classroom_id = slot_data.get("classroom_id")
    if classroom_id:
        gf = await fetch_room_geofence(classroom_id)
        if gf.get("lat") is not None and gf.get("lng") is not None:
            session_doc["geofence"] = {"lat": gf["lat"], "lng": gf["lng"], "radius_meters": gf.get("radius", 40)}

    await db.collection("sessions").document(session_id).set(session_doc, merge=True)
    return {"status": "ready", "server_timestamp_ms": int(time.time() * 1000), "session_id": session_id}


@router.post("/heartbeat")
async def board_heartbeat(
    body: HeartbeatRequest,
    board_data: dict = Depends(get_current_board),
):
    """
    Heartbeat — sent every 5 minutes from IdleScreen and AttendanceScreen.
    Auth: Firebase ID Token (Bearer token). Same as mobile apps.
    """
    board_id = board_data.get("board_id") or board_data.get("id") or board_data.get("device_id")
    board_doc_id = board_data.get("id") or board_data.get("device_id") or board_data.get("board_id")
    cache_key = f"board:heartbeat:{board_id}"

    try:
        if redis_client:
            cached = await redis_client.get(cache_key)
            prev_state = json.loads(cached).get("screen_state") if cached else None
            await redis_client.set(cache_key, safe_json_dumps({
                "screen_state": body.screenState, "uptime": body.uptimeSeconds,
                "app_version": body.appVersion, "last_seen": datetime.now(UTC).isoformat(),
            }), ex=600)
            if prev_state != body.screenState or prev_state is None:
                await db.collection("smart_boards").document(board_doc_id).update({
                    "last_seen_at": SERVER_TIMESTAMP, "telemetry.screen_state": body.screenState,
                    "telemetry.uptime_seconds": body.uptimeSeconds, "telemetry.app_version": body.appVersion,
                })
        else:
            await db.collection("smart_boards").document(board_doc_id).update({
                "last_seen_at": SERVER_TIMESTAMP, "telemetry.screen_state": body.screenState,
                "telemetry.uptime_seconds": body.uptimeSeconds, "telemetry.app_version": body.appVersion,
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

    return {"status": "ok", "server_time": datetime.now(UTC).isoformat(), "session": session_context}


@router.post("/telemetry")
async def board_telemetry(
    body: TelemetryRequest,
    board_data: dict = Depends(get_current_board),
):
    """
    Telemetry — sent on boot and periodically.
    Auth: Firebase ID Token (Bearer token). Same as mobile apps.
    """
    board_id = board_data.get("board_id") or board_data.get("id") or board_data.get("device_id")
    board_doc_id = board_data.get("id") or board_data.get("device_id") or board_data.get("board_id")

    try:
        updates = {"last_seen_at": SERVER_TIMESTAMP, "telemetry.app_version": body.app_version}
        if body.wifi_signal_dbm is not None:
            updates["telemetry.wifi_signal_dbm"] = body.wifi_signal_dbm
        if body.available_storage_gb is not None:
            updates["telemetry.available_storage_gb"] = body.available_storage_gb
        if body.timestamp_ms is not None:
            updates["telemetry.reported_at_ms"] = body.timestamp_ms
        await db.collection("smart_boards").document(board_doc_id).update(updates)
    except Exception as e:
        logger.warning("Telemetry: failed %s", e)

    return {"status": "ok"}


@router.get("/sync-context")
async def sync_board_context(board_data: dict = Depends(get_current_board)):
    """
    Daily context sync — returns weekly schedule + room info + server time.
    Auth: Firebase ID Token (Bearer token). Same as mobile apps.
    """
    return await _get_board_context(board_data)


@router.post("/session/initiate")
async def initiate_session(
    request: dict,
    board_data: dict = Depends(get_current_board),
):
    """
    Session OTP verification and ignition.
    Auth: Firebase ID Token (Bearer token). Same as mobile apps.

    Body: { "otp": "123456" }
    """
    from app.services.auth.ignition_service import IgnitionService

    board_id = board_data.get("board_id") or board_data.get("id") or board_data.get("device_id")

    try:
        handshake_data = await IgnitionService.activate_session(
            otp=request.get("otp", ""),
            board_id=board_id,
            hardware_id=board_id,
        )
        data_block = handshake_data.get("data", {})
        return {
            "status": "success",
            "session_id": data_block.get("session_id"),
            "session_secret_half1": data_block.get("session_secret_half1"),
            "websocket_url": data_block.get("websocket_url"),
            "websocket_protocol": data_block.get("websocket_protocol"),
            "server_timestamp_ms": int(time.time() * 1000),
            "course_name": data_block.get("course_name"),
            "faculty_name": data_block.get("faculty_name"),
            "roster_count": data_block.get("roster_count"),
            "access_token": data_block.get("access_token"),
            "context_ids": data_block.get("context_ids"),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Handshake failed: {e}")
        raise HTTPException(status_code=500, detail="Internal server error during handshake")


@router.post("/sync/vault")
async def sync_vault(
    request: VaultSyncRequest,
    board_data: dict = Depends(get_current_board),
):
    """
    Offline batch sync — processes queued scans from the board's local vault.
    Auth: Firebase ID Token (Bearer token). Same as mobile apps.
    """
    from app.services.attendance_service import AttendanceService

    service = AttendanceService()

    async def process_single_scan(scan: dict):
        try:
            ts_ms = int(datetime.fromisoformat(
                scan.get("timestamp", "").replace("Z", "+00:00")).timestamp() * 1000)
            await service.mark_attendance(
                session_id=request.session_id,
                student_id=scan.get("student_id", ""),
                qr_token=scan.get("hash", ""),
                scan_timestamp=ts_ms,
                is_offline=True,
            )
            return {"student_id": scan.get("student_id"), "status": "success"}
        except Exception as e:
            return {"student_id": scan.get("student_id"), "status": "failed", "error": str(e)}

    import asyncio
    all_results = []
    for i in range(0, len(request.queued_scans), 20):
        chunk = request.queued_scans[i:i + 20]
        results = await asyncio.gather(*[process_single_scan(s) for s in chunk])
        all_results.extend(results)

    return {"status": "success", "processed_count": len(request.queued_scans), "results": all_results}


@router.post("/session/attendance/record-live")
async def record_live_attendance(
    request: dict,
    board_data: dict = Depends(get_current_board),
):
    """
    Real-time attendance scan from SmartBoard.
    Auth: Firebase ID Token (Bearer token). Same as mobile apps.
    """
    from app.services.attendance_service import AttendanceService

    try:
        service = AttendanceService()
        result = await service.record_board_attendance(
            student_id=request.get("student_id", ""),
            session_id=request.get("session_id", ""),
            room_id=request.get("room_id", ""),
            entry_type=request.get("entry_type", "qr"),
            timestamp_ms=request.get("timestamp_ms"),
        )
        return {"status": "success", "message": "Registration recorded.", "attendance_id": result.get("id")}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail={"error_code": "LIVE_SCAN_FAILED", "message": str(e)})


@router.post("/session/terminate")
async def terminate_session(
    request: TerminateSessionRequest,
    board_data: dict = Depends(get_current_board),
):
    """
    End an active session from the SmartBoard.
    Auth: Firebase ID Token (Bearer token). Same as mobile apps.
    """
    from app.services.session_service import SessionService

    try:
        return await SessionService().end_session(request.session_id)
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Termination failed for session %s: %s", request.session_id, e)
        raise HTTPException(status_code=500, detail="Internal server error during termination")
