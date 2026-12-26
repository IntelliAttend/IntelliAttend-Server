from urllib.parse import urlparse

"""
SmartBoard API Routes — Firebase Auth
The SmartBoard authenticates via Firebase Auth with email/password,
same as faculty and student mobile apps.
"""

import asyncio
import json
import logging
import os
import time
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from starlette.responses import RedirectResponse

from app.core import redis as _redis_module
from app.core.authorization import AuthContext, authorize
from app.core.config import settings
from app.core.constants import SessionStatus, UserRole
from app.core.json_serializer import safe_json_dumps
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.core.timekernel.clock import context_clock, server_time_payload
from app.schemas.board_hydration_schema import BoardHydrateResponse
from app.services.board.board_hydration_service import BoardHydrationService
from app.services.runtime_state_store import runtime_state_store

logger = logging.getLogger(__name__)
router = APIRouter()


# ── SMARTBOARD-002 ownership guards ───────────────────────────────────────
def _require_board(ctx: AuthContext) -> None:
    """Attendance marking/termination is a board-only capability.

    A bare authorize() let any active faculty/student token forge attendance
    or terminate sessions. The board identity always comes from ctx, never
    from the request body.
    """
    if getattr(ctx, "role", "") != UserRole.BOARD:
        raise HTTPException(
            status_code=403,
            detail={
                "error_code": "BOARD_ONLY",
                "message": "Only a SmartBoard account may perform this action.",
            },
        )


async def _assert_board_owns_session(session: Any, ctx: AuthContext) -> None:
    """Refuse a session that is not bound to this board's id or room."""
    from app.services.board.board_mark_service import BoardMarkService

    try:
        await BoardMarkService.assert_board_session_binding(session, ctx.user_id)
    except ValueError as exc:
        if str(exc) in ("BOARD_SESSION_MISMATCH", "BOARD_ROOM_MISMATCH"):
            raise HTTPException(
                status_code=403,
                detail={"error_code": str(exc), "message": "Session does not belong to this board."},
            ) from None
        raise


# Background task tracking for graceful shutdown
_pending_tasks: set[asyncio.Task] = set()


def _background_task(coro):
    """Create a tracked background task. Ensures tasks complete on shutdown."""
    task = asyncio.create_task(coro)
    _pending_tasks.add(task)
    task.add_done_callback(_pending_tasks.discard)
    return task


def _clock_drift_ms(server_received_at_ms: int, board_timestamp_ms: int | None) -> int | None:
    """Server receipt minus the board's compensated clock; None if unsynced."""
    if board_timestamp_ms is None:
        return None
    return server_received_at_ms - board_timestamp_ms


def _reject_board_drift(drift_ms: int | None) -> None:
    """Fail closed on a drifted board clock.

    The board must be told *why* it was rejected and where to re-sync; an
    opaque 400 leaves it replaying the same bad timestamps.
    """
    threshold = settings.BOARD_CLOCK_DRIFT_THRESHOLD_MS
    if drift_ms is None or abs(drift_ms) <= threshold:
        return
    logger.warning("Clock drift rejected: drift=%dms threshold=%dms", drift_ms, threshold)
    raise HTTPException(
        status_code=400,
        detail={
            "error_code": "BOARD_CLOCK_DRIFT",
            "message": "Board clock drift exceeds the allowed threshold. Re-sync via POST /board/time.",
            "clock_drift_ms": drift_ms,
            "threshold_ms": threshold,
            "resync_endpoint": "/board/time",
        },
    )


# =========================================================================
# SCHEMAS
# =========================================================================


class HeartbeatSystemMetrics(BaseModel):
    cpu_load_percent: float | None = None
    memory_usage_mb: int | None = None
    network_latency_ms: int | None = None


class HeartbeatRequest(BaseModel):
    screenState: str
    uptimeSeconds: int
    appVersion: str
    timestamp: str | None = None
    board_timestamp_ms: int | None = None
    system_metrics: HeartbeatSystemMetrics | None = None


class TelemetryRequest(BaseModel):
    wifi_signal_dbm: int | None = None
    available_storage_gb: float | None = None
    app_version: str
    timestamp_ms: int | None = None
    screen_state: str | None = None
    uptime_seconds: int | None = None
    cpu_load_percent: float | None = None
    memory_usage_mb: int | None = None
    storage_free_gb: float | None = None
    ram_free_gb: float | None = None
    network_latency_ms: int | None = None
    security_posture: dict[str, Any] | None = None


class TerminateSessionRequest(BaseModel):
    session_id: str


class VaultSyncRequest(BaseModel):
    session_id: str
    queued_scans: list[dict]


class AttendanceSubmitRequest(BaseModel):
    session_id: str
    present_emails: list[str] = []
    absent_emails: list[str] = []


class OfflineAttendanceEntry(BaseModel):
    """Single attendance tap recorded while offline."""

    student_id: str
    status: str = "present"  # "present" or "absent"
    tapped_at_ms: int  # Board's local timestamp (Unix milliseconds)


class OfflineSyncRequest(BaseModel):
    """Batch of offline attendance entries to sync when connectivity returns."""

    session_id: str
    entries: list[OfflineAttendanceEntry]
    board_id: str | None = None  # Fallback if header not available


class TimeSyncRequest(BaseModel):
    client_timestamp_ms: int | None = None


# =========================================================================
# INTERNAL HELPERS
# =========================================================================


async def _log_heartbeat_to_db(
    board_id: str,
    screen_state: str,
    uptime_seconds: int,
    app_version: str,
    system_metrics: HeartbeatSystemMetrics | None = None,
) -> None:
    """Fire-and-forget: persist heartbeat to board_heartbeats + update BoardProfile."""
    from datetime import timezone

    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.board_heartbeat import BoardHeartbeat
    from app.models.board_profile import BoardProfile
    from app.models.user import User

    factory = get_session_factory()
    try:
        async with factory() as session:
            hb = BoardHeartbeat(
                board_id=board_id,
                screen_state=screen_state,
                uptime_seconds=uptime_seconds,
                app_version=app_version,
                last_heartbeat_at=datetime.now(UTC),
            )
            # Derive tenant from the board user row (device auth has no
            # request context). Unresolved boards keep NULL for the
            # validator instead of inheriting a default tenant.
            board_user = guard_fetch_or_none(await session.get(User, board_id))
            if board_user is not None:
                hb.institution_id = board_user.institution_id
            session.add(hb)

            stmt = scope_select(select(BoardProfile), BoardProfile).where(BoardProfile.user_id == board_id)
            bp = (await session.execute(stmt)).scalar_one_or_none()
            if bp:
                bp.last_heartbeat_at = datetime.now(UTC)
                bp.app_version = app_version
                bp.screen_state = screen_state
                if system_metrics:
                    if system_metrics.cpu_load_percent is not None:
                        bp.cpu_load_percent = system_metrics.cpu_load_percent
                    if system_metrics.memory_usage_mb is not None:
                        bp.memory_usage_mb = system_metrics.memory_usage_mb
                    if system_metrics.network_latency_ms is not None:
                        bp.network_latency_ms = system_metrics.network_latency_ms

            await session.commit()
    except Exception as e:
        logger.warning("Heartbeat DB: board=%s error=%s", board_id, str(e)[:150])


async def _log_drift_to_db(
    board_id: str,
    room_id: str | None,
    server_received_at_ms: int,
    board_timestamp_ms: int,
    drift_ms: int,
    uptime_seconds: int,
    app_version: str,
    screen_state: str,
    drift_detected: bool,
) -> None:
    """Fire-and-forget: persist drift reading to PostgreSQL."""
    from datetime import timezone

    from app.core.database import get_session_factory
    from app.models.board_drift_log import BoardDriftLog

    factory = get_session_factory()
    try:
        async with factory() as session:
            log = BoardDriftLog(
                board_id=board_id,
                room_id=room_id,
                server_received_at_ms=server_received_at_ms,
                board_timestamp_ms=board_timestamp_ms,
                drift_ms=drift_ms,
                uptime_seconds=uptime_seconds,
                app_version=app_version,
                screen_state=screen_state,
                drift_detected=drift_detected,
                recorded_at=datetime.now(UTC),
            )
            session.add(log)
            await session.commit()
    except Exception as e:
        logger.warning("Drift log DB: board=%s error=%s", board_id, str(e)[:150])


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


@router.post("/time")
async def sync_board_time(
    body: TimeSyncRequest,
    raw_request: Request,
    ctx: AuthContext = Depends(authorize()),
):
    """
    NTP-style clock synchronization with RTT compensation.

    Board usage:
      1. Record local time t0
      2. POST /board/time with {"client_timestamp_ms": t0}
      3. Record local time t1 when response arrives
      4. RTT = t1 - t0
      5. Estimated server time at ingress = server_received_at_ms
      6. Clock offset = server_received_at_ms - (t0 + RTT / 2)
      7. Compensated server time now = t1 + offset
    """
    ingress_raw = getattr(raw_request.state, "ingress_time", None)
    if ingress_raw is not None:
        server_received_at_ms = int(ingress_raw * 1000)
    else:
        server_received_at_ms = int(datetime.now(UTC).timestamp() * 1000)

    server_timestamp_ms = int(datetime.now(UTC).timestamp() * 1000)

    return {
        **server_time_payload(context_clock()),
        "server_timestamp_ms": server_timestamp_ms,
        "server_received_at_ms": server_received_at_ms,
        "client_timestamp_ms": body.client_timestamp_ms,
        "processing_duration_ms": server_timestamp_ms - server_received_at_ms,
        "realm": "UTC",
    }


@router.get("/ready")
async def board_ready(ctx: AuthContext = Depends(authorize())):
    """
    Boot Canary — lightweight registration check.
    Board calls on every boot to verify it's registered and active.
    Auth: Firebase ID Token (Bearer token). Same as mobile apps.
    """
    return {
        "status": "registered",
        "board_id": ctx.user_id,
    }


@router.get("/config")
async def get_board_config(
    ctx: AuthContext = Depends(authorize()),
):
    """
    Standalone config endpoint — returns the same config block as heartbeat.
    Useful for initial config fetch at startup or debugging without a full heartbeat.
    Auth: Firebase ID Token (Bearer token). Same as all board endpoints.
    """
    board_id = ctx.user_id
    from app.services.board.board_config_service import BoardConfigService

    return await BoardConfigService.resolve_config(
        board_id=board_id,
        institution_id=ctx.institution_id,
    )


@router.get("/preflight")
async def board_preflight(
    slot_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    from app.core.session_id import generate_deterministic_session_id
    from app.services.academic.timetable_assignment_service import TimetableAssignmentService

    assignment = await TimetableAssignmentService.get_by_id(slot_id)
    if not assignment:
        raise HTTPException(status_code=404, detail="Timetable slot not found")

    slot_data = assignment
    slot_classroom = slot_data.get("classroom_id")
    board_classroom = ctx.room_id
    if slot_classroom and board_classroom and slot_classroom != board_classroom:
        raise HTTPException(status_code=403, detail="SLOT_OWNERSHIP_MISMATCH")

    session_id = generate_deterministic_session_id(slot_id=slot_id)

    try:
        precreated = await runtime_state_store.get(f"precreated:{session_id}")
        if precreated:
            return {
                "status": "armed",
                "server_timestamp_ms": int(time.time() * 1000),
                "session_id": session_id,
            }
    except Exception as e:
        logger.warning("board_preflight precreated check failed: %s", e)

    return {
        "status": "armed",
        "server_timestamp_ms": int(time.time() * 1000),
        "session_id": session_id,
    }


@router.post("/heartbeat")
async def board_heartbeat(
    body: HeartbeatRequest,
    raw_request: Request,
    ctx: AuthContext = Depends(authorize()),
):
    """
    Heartbeat — sent every 60 seconds from IdleScreen and AttendanceScreen.
    Auth: Firebase ID Token (Bearer token). Same as mobile apps.

    Clock drift monitoring:
      When board_timestamp_ms is provided (the board's compensated server time),
      the server compares it with the authoritative receipt instant. Drift
      beyond the configured threshold fails closed with ``BOARD_CLOCK_DRIFT``
      and the board must re-sync through POST /board/time before retrying.

      Board firmware should:
        1. Call POST /board/time to compute clockOffset
        2. Include clockOffset compensated time as board_timestamp_ms in heartbeat
        3. On error_code BOARD_CLOCK_DRIFT, call POST /board/time and retry
    """
    board_id = ctx.user_id
    cache_key = f"board:heartbeat:{board_id}"

    drift_ms = None
    if body.board_timestamp_ms is not None:
        ingress_raw = getattr(raw_request.state, "ingress_time", None)
        server_now_ms = int(datetime.now(UTC).timestamp() * 1000)
        server_received_at_ms = (
            int(ingress_raw * 1000) if ingress_raw is not None else server_now_ms
        )
        drift_ms = _clock_drift_ms(server_received_at_ms, body.board_timestamp_ms)

        # Audit the reading even when we reject it, then fail closed.
        _background_task(
            _log_drift_to_db(
                board_id=board_id,
                room_id=ctx.room_id,
                server_received_at_ms=server_received_at_ms,
                board_timestamp_ms=body.board_timestamp_ms,
                drift_ms=drift_ms,
                uptime_seconds=body.uptimeSeconds,
                app_version=body.appVersion,
                screen_state=body.screenState,
                drift_detected=abs(drift_ms) > settings.BOARD_CLOCK_DRIFT_THRESHOLD_MS,
            )
        )
        _reject_board_drift(drift_ms)

    _background_task(
        _log_heartbeat_to_db(
            board_id=board_id,
            screen_state=body.screenState,
            uptime_seconds=body.uptimeSeconds,
            app_version=body.appVersion,
            system_metrics=body.system_metrics,
        )
    )

    try:
        heartbeat_data = {
            "screen_state": body.screenState,
            "uptime": body.uptimeSeconds,
            "app_version": body.appVersion,
            "last_seen": datetime.now(UTC).isoformat(),
        }
        if drift_ms is not None:
            heartbeat_data["clock_drift_ms"] = drift_ms
            drift_history_key = f"board:drift:{board_id}:history"
            now_iso = datetime.now(UTC).isoformat()
            await runtime_state_store.zadd(
                drift_history_key,
                {f"{now_iso}|{drift_ms}": server_now_ms},
            )
            await runtime_state_store.zremrangebyrank(drift_history_key, 0, -101)

        await runtime_state_store.set(cache_key, heartbeat_data, ttl=2700)
    except Exception as e:
        logger.warning("Heartbeat Redis: %s", e)

    session_context = None
    try:
        session_context = await runtime_state_store.get(f"board:session:{board_id}")
    except Exception as e:
        logger.warning("board_heartbeat session context lookup failed: %s", e)

    config = None
    try:
        from app.services.board.board_config_service import BoardConfigService

        config = await BoardConfigService.resolve_config(
            board_id=board_id,
            institution_id=ctx.institution_id,
        )
    except Exception as e:
        logger.warning("Failed to resolve board config for %s: %s", board_id, e)

    response: dict[str, Any] = {
        "status": "ok",
        "server_time": datetime.now(UTC).isoformat(),
        "session": session_context,
    }
    if drift_ms is not None:
        # Any drift beyond the threshold was already rejected above.
        response["clock_drift_ms"] = drift_ms

    if config:
        response["config"] = config

    return response


@router.post("/telemetry")
async def board_telemetry(
    body: TelemetryRequest,
    ctx: AuthContext = Depends(authorize()),
):
    """
    Telemetry — sent on boot and periodically.
    Auth: Firebase ID Token (Bearer token). Same as mobile apps.
    """
    board_id = ctx.user_id

    try:
        updates: dict[str, Any] = {"app_version": body.app_version}
        if body.wifi_signal_dbm is not None:
            updates["wifi_signal_dbm"] = body.wifi_signal_dbm
        if body.available_storage_gb is not None:
            updates["available_storage_gb"] = body.available_storage_gb
        if body.screen_state is not None:
            updates["screen_state"] = body.screen_state
        if body.uptime_seconds is not None:
            updates["uptime_seconds"] = str(body.uptime_seconds)
        await runtime_state_store.hset(f"board:telemetry:{board_id}", mapping=updates)
    except Exception as e:
        logger.warning("Telemetry: failed %s", e)

    _background_task(
        _log_telemetry_to_db(
            board_id=board_id,
            app_version=body.app_version,
            wifi_signal_dbm=body.wifi_signal_dbm,
            available_storage_gb=body.available_storage_gb,
            cpu_load_percent=body.cpu_load_percent,
            memory_usage_mb=body.memory_usage_mb,
            storage_free_gb=body.storage_free_gb,
            ram_free_gb=body.ram_free_gb,
            network_latency_ms=body.network_latency_ms,
            security_posture=body.security_posture,
        )
    )

    return {"status": "success"}


async def _log_telemetry_to_db(
    board_id: str,
    app_version: str,
    wifi_signal_dbm: int | None,
    available_storage_gb: float | None,
    cpu_load_percent: float | None = None,
    memory_usage_mb: int | None = None,
    storage_free_gb: float | None = None,
    ram_free_gb: float | None = None,
    network_latency_ms: int | None = None,
    security_posture: dict[str, Any] | None = None,
) -> None:
    """Fire-and-forget: persist telemetry data to BoardProfile."""
    from datetime import timezone

    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.board_profile import BoardProfile

    factory = get_session_factory()
    try:
        async with factory() as session:
            stmt = scope_select(select(BoardProfile), BoardProfile).where(BoardProfile.user_id == board_id)
            bp = (await session.execute(stmt)).scalar_one_or_none()
            if bp:
                bp.last_telemetry_at = datetime.now(UTC)
                bp.app_version = app_version
                if cpu_load_percent is not None:
                    bp.cpu_load_percent = cpu_load_percent
                if memory_usage_mb is not None:
                    bp.memory_usage_mb = memory_usage_mb
                if storage_free_gb is not None:
                    bp.storage_free_gb = storage_free_gb
                if ram_free_gb is not None:
                    bp.ram_free_gb = ram_free_gb
                if network_latency_ms is not None:
                    bp.network_latency_ms = network_latency_ms
                if security_posture is not None:
                    from app.core.time import utc_now

                    bp.security_posture = security_posture
                    bp.security_risk_level = security_posture.get("risk_level")
                    bp.security_checked_at = utc_now()
            await session.commit()
    except Exception as e:
        logger.warning("Telemetry DB: board=%s error=%s", board_id, str(e)[:150])


class UpdateStatusRequest(BaseModel):
    current_version: str
    previous_version: str | None = None
    status: str
    stable_startups: int = 0
    rollback_count: int = 0
    timestamp: str | None = None


@router.post("/update-status")
async def board_update_status(
    body: UpdateStatusRequest,
    ctx: AuthContext = Depends(authorize()),
):
    board_id = ctx.user_id

    _background_task(
        _log_update_to_db(
            board_id=board_id,
            current_version=body.current_version,
            previous_version=body.previous_version,
            status=body.status,
            stable_startups=body.stable_startups,
            rollback_count=body.rollback_count,
        )
    )

    return {"status": "ok"}


async def _log_update_to_db(
    board_id: str,
    current_version: str,
    previous_version: str | None,
    status: str,
    stable_startups: int,
    rollback_count: int,
) -> None:
    from datetime import timezone

    from app.core.database import get_session_factory
    from app.models.board_update_log import BoardUpdateLog

    factory = get_session_factory()
    try:
        async with factory() as session:
            log = BoardUpdateLog(
                board_id=board_id,
                current_version=current_version,
                previous_version=previous_version,
                status=status,
                stable_startups=stable_startups,
                rollback_count=rollback_count,
                recorded_at=datetime.now(UTC),
            )
            session.add(log)
            await session.commit()
    except Exception as e:
        logger.warning("Update log DB: board=%s error=%s", board_id, str(e)[:150])


@router.get("/hydrate", response_model=BoardHydrateResponse)
async def hydrate_board(ctx: AuthContext = Depends(authorize())):
    """
    Board hydration endpoint — canonical source of truth for board context.

    Returns board profile, full weekly schedule (grouped by day + flat list),
    student rosters per section+course, and slot definitions.
    Client uses manifest_hash for cache-first behavior (same as mobile apps).

    First call (fresh install / reinstall): always returns full payload.
    Subsequent calls: compare manifest_hash client-side; if unchanged skip persist.

    Auth: Firebase ID Token (Bearer token). Same as mobile apps.
    """
    room_id = ctx.room_id or ""
    if not room_id:
        raise HTTPException(status_code=400, detail="Board not bound to a room")
    try:
        return await BoardHydrationService.get_hydration_data(
            board_user_id=ctx.user_id,
            room_id=room_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/hydration-version")
async def get_hydration_version(ctx: AuthContext = Depends(authorize())):
    """
    Lightweight version check — board calls on every boot.

    If the version hasn't changed since last hydration, the board uses
    its local data. If changed, it downloads the full package via
    GET /board/hydration-package.

    Auth: Firebase ID Token (Bearer token).
    """
    room_id = ctx.room_id or ""
    if not room_id:
        raise HTTPException(status_code=400, detail="Board not bound to a room")

    version_info = await BoardHydrationService.get_hydration_version_info(room_id)
    if not version_info:
        raise HTTPException(
            status_code=404, detail="No hydration version found. Call /hydration-package first."
        )

    return version_info


@router.get("/hydration-package")
async def get_hydration_package(ctx: AuthContext = Depends(authorize())):
    """
    Full hydration package — board downloads this once and stores locally.

    Contains everything needed for a class period:
    - Board profile (identity, room info)
    - Weekly timetable (grouped by day)
    - Student rosters per section+course
    - Section metadata (academic_year, semester)
    - Slot definitions
    - Version info for cache validation

    Board should:
    1. On boot: call GET /hydration-version
    2. If version changed: call this endpoint to download new package
    3. If version same: use local data

    Auth: Firebase ID Token (Bearer token).
    """
    room_id = ctx.room_id or ""
    if not room_id:
        raise HTTPException(status_code=400, detail="Board not bound to a room")
    try:
        return await BoardHydrationService.get_hydration_package(
            board_user_id=ctx.user_id,
            room_id=room_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


async def _handle_pin_ignition(
    pin: str,
    board_id: str,
    ignition_engine,
    session_engine,
):
    """Handle the PIN-based ignition flow (same as OTP, just 6-digit PIN with TTL).

    1. Identify faculty from PIN (fast lookup via pin_lookup_hash)
    2. Get board's room from BoardProfile
    3. Find current timetable slot (faculty + room + current day/time)
    4. Internally run request_ignition (generates OTP + session)
    5. Internally run verify_otp (activates session)
    6. Return OtpResult (same shape as OTP flow)
    """
    from app.services.pin_service import pin_service

    # Step 1: Identify faculty from PIN
    faculty_id = await pin_service.find_faculty_by_pin(pin=pin, board_id=board_id)

    # Step 2: Get board's room
    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.board_profile import BoardProfile

    factory = get_session_factory()
    async with factory() as db:
        bp_result = await db.execute(
            scope_select(select(BoardProfile), BoardProfile)
            .where(BoardProfile.user_id == board_id, BoardProfile.status == "active")
            .limit(1)
        )
        board_profile = bp_result.scalar_one_or_none()

    if not board_profile:
        raise HTTPException(
            status_code=403,
            detail={
                "error_code": "BOARD_NOT_REGISTERED",
                "message": "This SmartBoard is not registered.",
            },
        )

    classroom_id = board_profile.room_id
    if not classroom_id:
        raise HTTPException(
            status_code=409,
            detail={
                "error_code": "BOARD_NO_ROOM",
                "message": "SmartBoard is not assigned to a room.",
            },
        )

    # Step 3: Find current timetable slot for this faculty in this room
    from app.api.v1.session import _now_day_of_week, _now_minutes

    current_day = _now_day_of_week()
    current_minutes = _now_minutes()

    async with factory() as db:
        from app.models.enrollment import TimetableSlot

        slot_result = await db.execute(
            scope_select(select(TimetableSlot), TimetableSlot).where(
                TimetableSlot.faculty_id == faculty_id,
                TimetableSlot.room_id == classroom_id,
                TimetableSlot.day_of_week == current_day,
            )
        )
        slots = slot_result.scalars().all()

    if not slots:
        raise HTTPException(
            status_code=409,
            detail={
                "error_code": "NO_ACTIVE_SLOT",
                "message": "No timetable slot found for this faculty in this room at this time.",
            },
        )

    # Find the slot whose time window includes now
    # Allow ±3 minute grace period for board clock drift
    CLOCK_DRIFT_TOLERANCE_MINUTES = 3
    matched_slot = None
    for slot in slots:
        start = slot.start_time
        end = slot.end_time
        start_min = start.hour * 60 + start.minute if hasattr(start, "hour") else 0
        end_min = end.hour * 60 + end.minute if hasattr(end, "hour") else 0
        if (
            (start_min - CLOCK_DRIFT_TOLERANCE_MINUTES)
            <= current_minutes
            <= (end_min + CLOCK_DRIFT_TOLERANCE_MINUTES)
        ):
            matched_slot = slot
            break

    if not matched_slot:
        raise HTTPException(
            status_code=409,
            detail={
                "error_code": "SLOT_TIME_MISMATCH",
                "message": "No active timetable slot at this time.",
            },
        )

    section_id = matched_slot.section_id
    subject_id = matched_slot.course_code
    slot_id = str(matched_slot.id)

    if not (section_id and subject_id):
        raise HTTPException(
            status_code=409,
            detail={
                "error_code": "SLOT_INCOMPLETE",
                "message": "Timetable slot is missing section or subject.",
            },
        )

    # Step 4: Internally run request_ignition (generates OTP + creates session)
    ignition_handle = await ignition_engine.request_ignition(
        smartboard_id=board_id,
        faculty_id=faculty_id,
        classroom_id=classroom_id,
        section_id=section_id,
        subject_id=subject_id,
        slot_id=slot_id,
    )

    # Step 4.5: Wait for background task to create session in PG
    # request_ignition fires _background_ignite which creates the session.
    # verify_otp needs the session to exist in PG, so poll until it's ready.
    import asyncio as _aio

    for _attempt in range(10):
        session_handle = await session_engine.get_session(ignition_handle.session_id)
        if session_handle and session_handle.status in (
            SessionStatus.PREPARING,
            SessionStatus.IGNITING,
        ):
            break
        await _aio.sleep(0.1)

    # Step 5: Internally run verify_otp (activates session, returns OtpResult)
    otp_result = await ignition_engine.verify_otp(
        otp=ignition_handle.otp,
        board_id=board_id,
        hardware_id=board_id,
    )

    return otp_result


@router.post("/session/initiate")
async def initiate_session(
    request: dict,
    ctx: AuthContext = Depends(authorize()),
):
    """
    Session ignition via OTP or faculty PIN.

    Auth: Firebase ID Token (Bearer token). Same as mobile apps.

    OTP flow (existing):  { "otp": "1234" }
    PIN flow (new):       { "pin": "482917", "faculty_id": "...", "slot_id": "..." }
    """
    from app.services.ignition_engine import ignition_engine
    from app.services.session_engine import session_engine

    board_id = ctx.user_id

    pin = request.get("pin")
    otp = request.get("otp")

    if not pin and not otp:
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "MISSING_CREDENTIAL",
                "message": "Provide either 'otp' or 'pin' in the request body.",
            },
        )

    try:
        # ── Session binding: close any existing active session on this board ──
        # Atomic GETDEL: only one concurrent request will get the value,
        # preventing the race where two PINs on the same board both see the
        # old session and both try to close it.
        try:
            from app.core.redis import redis_client as _redis

            if _redis:
                old_data_raw = await _redis.getdel(f"board:session:{board_id}")
                if old_data_raw:
                    old_data = json.loads(old_data_raw)
                    old_sid = old_data.get("session_id")
                    if old_sid:
                        logger.info(
                            "Board %s has existing session %s — closing before new initiation",
                            board_id,
                            old_sid,
                        )
                        try:
                            await session_engine.end_session(old_sid, force=True)
                        except Exception as close_err:
                            logger.warning("Failed to close old session %s: %s", old_sid, close_err)
        except Exception:
            pass  # Non-critical — proceed with new session

        # ── PIN flow ──────────────────────────────────────────────────
        if pin:
            otp_result = await _handle_pin_ignition(
                pin=pin,
                board_id=board_id,
                ignition_engine=ignition_engine,
                session_engine=session_engine,
            )
        # ── OTP flow (existing) ───────────────────────────────────────
        else:
            assert otp is not None
            otp_result = await ignition_engine.verify_otp(
                otp=otp,
                board_id=board_id,
                hardware_id=board_id,
            )

        session_id = otp_result.session_id

        # Persist state transition via single authority
        version = 0
        try:
            transition_result = await session_engine.transition(session_id, SessionStatus.ACTIVE)
            version = transition_result.version
        except HTTPException as e:
            if e.status_code == 410:
                logger.info(
                    "PG session record not found for %s (410) — returning success anyway",
                    session_id,
                )
            else:
                raise
        except Exception as e:
            if "ACTIVE -> ACTIVE" in str(e):
                logger.info("Session %s already ACTIVE — using current version", session_id)
                try:
                    current = await session_engine._repo.get_by_id(session_id)
                    version = current.version if current else 0
                except Exception:
                    version = 0
            else:
                raise

        # Fetch student roster for the board's seat map
        roster = []
        try:
            context_ids = otp_result.context_ids if hasattr(otp_result, "context_ids") else {}
            section_id = context_ids.get("section_id") if context_ids else None
            course_code = context_ids.get("subject_id") if context_ids else None
            if section_id and course_code and ctx.institution_id:
                from sqlalchemy import select

                from app.core.database import get_session_factory
                from app.models.enrollment import Enrollment
                from app.models.student_profile import StudentProfile
                from app.models.user import User

                factory = get_session_factory()
                async with factory() as db:
                    # A section id and a course code are only unique *within*
                    # a campus. Without the tenant filter on every joined
                    # table this returns the roster of whichever other
                    # campus happens to use the same identifiers.
                    stmt = (
                        scope_select(select(User.id, User.name, StudentProfile.roll_number), User)
                        .join(Enrollment, User.id == Enrollment.student_id)
                        .join(StudentProfile, User.id == StudentProfile.user_id)
                        .where(
                            Enrollment.status == "active",
                            Enrollment.course_code == course_code,
                            StudentProfile.section_id == section_id,
                            User.institution_id == ctx.institution_id,
                            Enrollment.institution_id == ctx.institution_id,
                            StudentProfile.institution_id == ctx.institution_id,
                        )
                        .order_by(User.name)
                    )
                    rows = await db.execute(stmt)
                    roster = [
                        {
                            "student_id": str(row.id),
                            "name": row.name,
                            "roll_number": row.roll_number,
                        }
                        for row in rows
                    ]
        except Exception as e:
            logger.warning("Failed to fetch roster for session %s: %s", session_id, e)

        return {
            "session_id": session_id,
            "state": SessionStatus.ACTIVE,
            "version": version,
            "server_time": datetime.now(UTC).isoformat(),
            "access_token": otp_result.access_token,
            "session_secret": otp_result.session_secret,
            "websocket_url": otp_result.websocket_url,
            "websocket_protocol": "v3.1",
            "course_name": otp_result.course_name,
            "faculty_name": otp_result.faculty_name,
            "section_id": otp_result.context_ids.get("section_id", ""),
            "roster_count": otp_result.roster_count,
            "roster": roster,
            "context_ids": otp_result.context_ids,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Handshake failed: {e}")
        raise HTTPException(status_code=500, detail="Internal server error during handshake")


@router.post("/sync/vault")
async def sync_vault(
    request: VaultSyncRequest,
    ctx: AuthContext = Depends(authorize()),
):
    """
    Offline batch sync — processes queued scans from the board's local vault.
    Auth: Firebase ID Token (Bearer token). Same as mobile apps.
    """
    from app.services.board.board_mark_service import BoardMarkService
    from app.services.session_engine import session_engine

    board_id = ctx.user_id
    present_ids = [
        scan.get("student_id", "") for scan in request.queued_scans if scan.get("student_id")
    ]

    try:
        await BoardMarkService.mark_students(
            session_id=request.session_id,
            present_student_ids=present_ids,
            absent_student_ids=[],
            board_id=board_id,
            finalize=False,
        )
        results = [{"student_id": sid, "status": "success"} for sid in present_ids]
    except Exception as e:
        results = [{"student_id": sid, "status": "failed", "error": str(e)} for sid in present_ids]

    now = datetime.now(UTC)
    state_version = 0
    try:
        session_obj = await session_engine.get_session(request.session_id)
        if session_obj:
            state_version = getattr(session_obj, "version", 0)
    except Exception as e:
        logger.warning("sync_vault session version lookup failed: %s", e)

    return {
        "session_id": request.session_id,
        "state": SessionStatus.ACTIVE,
        "version": state_version,
        "server_time": now.isoformat(),
        "processed_count": len(request.queued_scans),
        "results": results,
    }


@router.post("/session/attendance/submit")
async def submit_attendance(
    request: AttendanceSubmitRequest,
    ctx: AuthContext = Depends(authorize()),
):
    """
    REST fallback for attendance submission when WebSocket is unavailable.

    Writes to AttendanceRecord (PostgreSQL) — same correct table as faculty
    manual marks — via BoardMarkService.
    """
    from app.services.board.board_mark_service import BoardMarkService

    _require_board(ctx)
    board_id = ctx.user_id

    try:
        result = await BoardMarkService.mark_students(
            session_id=request.session_id,
            present_student_ids=request.present_emails,
            absent_student_ids=request.absent_emails,
            board_id=board_id,
            enforce_binding=True,
        )

        logger.info(
            "REST attendance submitted: session=%s present=%d absent=%d failed=%d",
            request.session_id,
            result["present"],
            result["absent"],
            result.get("failed_count", 0),
        )

        return {
            "status": "success" if result.get("success") else "partial_failure",
            "present": result["present"],
            "absent": result["absent"],
            "requested_total": result.get("requested_total", 0),
            "failed_count": result.get("failed_count", 0),
        }

    except ValueError as e:
        error_code = str(e)
        if error_code == "SESSION_NOT_FOUND":
            raise HTTPException(status_code=404, detail="Session not found")
        elif error_code in ("BOARD_SESSION_MISMATCH", "BOARD_ROOM_MISMATCH"):
            raise HTTPException(status_code=403, detail=error_code)
        elif error_code == "SESSION_INACTIVE":
            raise HTTPException(status_code=400, detail="Session is not active")
        else:
            raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error("REST attendance submit failed: %s", e)
        raise HTTPException(status_code=500, detail="Internal server error")


class AttendanceTapRequest(BaseModel):
    """Single attendance tap via REST — reliable alternative to WebSocket."""

    session_id: str
    student_id: str
    status: str = "present"  # "present" or "absent"


@router.post("/session/attendance/tap")
async def tap_attendance(
    request: AttendanceTapRequest,
    ctx: AuthContext = Depends(authorize()),
):
    """
    REST endpoint for individual student attendance tap.

    This is the PRIMARY mechanism for marking attendance from SmartBoard.
    Uses PostgreSQL with ON CONFLICT DO NOTHING for idempotency.
    Broadcasts to faculty app via WebSocket for real-time updates.

    Fallback: If this fails, the tap is queued locally and synced via
    /session/attendance/offline-sync when connectivity returns.
    """
    from app.repositories.attendance_repository import AttendanceRepository
    from app.repositories.session_repository import SessionRepository
    from app.services.system.broadcast_helper import build_student_verified_payload
    from app.services.system.websocket_manager import manager

    _require_board(ctx)
    board_id = ctx.user_id

    # Validate session exists and is ACTIVE/IGNITING, or CLOSED within grace period
    session = await SessionRepository().find_one(id=request.session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    await _assert_board_owns_session(session, ctx)

    is_active = session.status in ("active", "ACTIVE", "igniting", "IGNITING")
    is_recently_closed = False
    if not is_active and session.status in ("closed", "CLOSED") and session.ended_at:
        from datetime import timedelta as _td

        from app.core.timekernel.policy import session_time_policy

        ended = session.ended_at
        if ended.tzinfo is None:
            ended = ended.replace(tzinfo=UTC)
        grace_window = ended + _td(minutes=session_time_policy().closed_session_grace_minutes)
        if datetime.now(UTC) <= grace_window:
            is_recently_closed = True

    if not is_active and not is_recently_closed:
        raise HTTPException(status_code=400, detail="Session is not active")

    # Write attendance record (idempotent — ON CONFLICT DO NOTHING)
    repo = AttendanceRepository()
    try:
        record_id = await repo.create_attendance_record_pg(
            session_id=request.session_id,
            student_id=request.student_id,
            status=request.status,
            confidence_score=1.0,
            device_id=f"SMARTBOARD_{board_id}",
        )
    except Exception as e:
        logger.error("REST tap failed for %s: %s", request.student_id, e)
        raise HTTPException(status_code=500, detail="Failed to record attendance")

    # Broadcast to faculty app for real-time update
    try:
        from app.repositories.user_repository import UserRepository

        user = await UserRepository().get_by_id(request.student_id)
        resolved_name = (
            user.name if user and hasattr(user, "name") and user.name else request.student_id
        )
    except Exception:
        resolved_name = request.student_id

    try:
        payload = build_student_verified_payload(
            student_id=request.student_id,
            student_name=resolved_name,
            source="smartboard_tap",
            status=request.status.upper() if isinstance(request.status, str) else "PRESENT",
        )
        await manager.broadcast_to_attendance(request.session_id, payload)
    except Exception as e:
        logger.warning("Broadcast failed for tap %s: %s", request.student_id, e)
        # Broadcast failure is non-fatal — attendance is already saved

    logger.debug(
        "REST tap: student=%s session=%s status=%s record=%s",
        request.student_id,
        request.session_id,
        request.status,
        record_id,
    )

    return {
        "status": "success",
        "student_id": request.student_id,
        "attendance_status": request.status,
        "record_id": record_id,
        "already_exists": record_id is None,  # True if ON CONFLICT DO NOTHING fired
    }


@router.post("/session/attendance/offline-sync")
async def offline_sync_attendance(
    request: OfflineSyncRequest,
    ctx: AuthContext = Depends(authorize()),
):
    """
    Offline queue sync — processes timestamped attendance entries recorded
    while the board was offline.

    The board stores each tap locally with a timestamp. When connectivity
    returns, it sends all queued entries via this endpoint. Each entry is
    processed idempotently (ON CONFLICT DO NOTHING).

    Returns per-student results so the board knows which entries succeeded
    and can clean up its local queue.

    Auth: Firebase ID Token (Bearer token).
    """
    from app.repositories.attendance_repository import AttendanceRepository
    from app.repositories.session_repository import SessionRepository

    _require_board(ctx)
    # SMARTBOARD-002/003: identity comes from the authenticated context only.
    # A client-supplied board_id was a spoof vector.
    board_id = ctx.user_id

    # 1. Validate session exists and is ACTIVE/IGNITING, or CLOSED within grace period
    session = await SessionRepository().find_one(id=request.session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    await _assert_board_owns_session(session, ctx)

    is_active = session.status in ("active", "ACTIVE", "igniting", "IGNITING")
    is_recently_closed = False
    if not is_active and session.status in ("closed", "CLOSED") and session.ended_at:
        from datetime import timedelta as _td

        from app.core.timekernel.policy import session_time_policy

        ended = session.ended_at
        if ended.tzinfo is None:
            ended = ended.replace(tzinfo=UTC)
        grace_window = ended + _td(minutes=session_time_policy().closed_session_grace_minutes)
        if datetime.now(UTC) <= grace_window:
            is_recently_closed = True
            logger.info(
                "Offline sync: accepting submission for recently-closed session %s",
                request.session_id,
            )

    if not is_active and not is_recently_closed:
        raise HTTPException(status_code=400, detail="Session is not active")

    repo = AttendanceRepository()
    results = []
    synced_present = 0
    synced_absent = 0
    skipped = 0

    # 2. Process each entry idempotently
    for entry in request.entries:
        try:
            record_id = await repo.create_attendance_record_pg(
                session_id=request.session_id,
                student_id=entry.student_id,
                status=entry.status,
                confidence_score=1.0,
                device_id=f"SMARTBOARD_OFFLINE_{board_id}",
            )
            if record_id:
                results.append(
                    {
                        "student_id": entry.student_id,
                        "status": "synced",
                        "server_status": entry.status,
                    }
                )
                if entry.status == "present":
                    synced_present += 1
                else:
                    synced_absent += 1
            else:
                # Record already existed (idempotent skip)
                results.append(
                    {
                        "student_id": entry.student_id,
                        "status": "already_exists",
                        "server_status": entry.status,
                    }
                )
                skipped += 1
        except Exception as e:
            results.append(
                {
                    "student_id": entry.student_id,
                    "status": "error",
                    "error": str(e),
                }
            )

    # 3. Broadcast events for synced students (so faculty phone updates)
    try:
        from app.services.system.broadcast_helper import (
            build_count_update_payload,
            build_student_verified_payload,
        )
        from app.services.system.websocket_manager import manager

        synced_ids = [r["student_id"] for r in results if r["status"] == "synced"]
        for sid in synced_ids:
            try:
                from app.repositories.user_repository import UserRepository

                user = await UserRepository().get_by_id(sid)
                name = user.name if user and hasattr(user, "name") else sid
            except Exception as e:
                logger.warning("offline_sync name resolution failed for %s: %s", sid, e)
                name = sid

            payload = build_student_verified_payload(
                student_id=sid,
                student_name=name,
                source="smartboard_offline",
            )
            await manager.broadcast_to_attendance(request.session_id, payload)

        if synced_ids:
            count_payload = build_count_update_payload(
                present=synced_present,
                absent=synced_absent,
                pending=0,
            )
            await manager.broadcast_to_attendance(request.session_id, count_payload)
    except Exception as e:
        logger.warning("Offline sync broadcast failed: %s", e)

    logger.info(
        "Offline sync: session=%s present=%d absent=%d skipped=%d total=%d",
        request.session_id,
        synced_present,
        synced_absent,
        skipped,
        len(request.entries),
    )

    return {
        "status": "success",
        "session_id": request.session_id,
        "synced_present": synced_present,
        "synced_absent": synced_absent,
        "skipped": skipped,
        "total": len(request.entries),
        "results": results,
        "server_time": datetime.now(UTC).isoformat(),
    }


@router.post("/session/terminate")
async def terminate_session(
    request: TerminateSessionRequest,
    ctx: AuthContext = Depends(authorize()),
):
    """
    End an active session from the SmartBoard.
    Auth: Firebase ID Token (Bearer token). Same as mobile apps.
    Always uses force=True — the board is the authority on slot schedules.
    Idempotent: if session is already CLOSED, returns current state.
    """
    from app.repositories.session_repository import SessionRepository
    from app.services.session_engine import session_engine

    _require_board(ctx)
    session = await SessionRepository().find_one(id=request.session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    await _assert_board_owns_session(session, ctx)

    try:
        result = await session_engine.end_session(request.session_id, force=True)
        return {
            "session_id": result.id,
            "status": result.status,
            "version": result.version,
            "ended_at": result.ended_at.isoformat() if result.ended_at else None,
            "already_ended": result.status == "CLOSED" and result.ended_at is not None,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Termination failed for session %s: %s", request.session_id, e)
        raise HTTPException(status_code=500, detail="Internal server error during termination")


@router.get("/session/{session_id}/present-students")
async def get_session_present_students(
    session_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    """
    Reconciliation endpoint — returns server-authoritative list of present/absent
    students for a session. Board calls this on WS reconnect to self-correct.

    Auth: Firebase ID Token (Bearer token). Same as mobile apps.
    """
    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.attendance_session import AttendanceRecord

    factory = get_session_factory()
    async with factory() as db:
        result = await db.execute(
            scope_select(select(AttendanceRecord), AttendanceRecord).where(AttendanceRecord.session_id == session_id)
        )
        records = result.scalars().all()

    present = []
    absent = []
    for r in records:
        entry = {
            "student_id": r.student_id,
            "status": r.status,
            "confidence_score": r.confidence_score,
            "scanned_at": r.scanned_at.isoformat() if r.scanned_at else None,
        }
        if r.status == "present":
            present.append(entry)
        elif r.status == "absent":
            absent.append(entry)

    return {
        "session_id": session_id,
        "present_count": len(present),
        "absent_count": len(absent),
        "total_count": len(records),
        "present": [e["student_id"] for e in present],
        "absent": [e["student_id"] for e in absent],
        "server_time": datetime.now(UTC).isoformat(),
    }


# ── WebSocket Ticket ────────────────────────────────────────────────────


class WSTicketRequest(BaseModel):
    session_id: str | None = None
    purpose: str = "web"


class WSTicketResponse(BaseModel):
    ticket: str
    url: str
    expires_in: int = 120


@router.post("/websocket/ticket")
async def create_ws_ticket(
    body: WSTicketRequest,
    request: Request,
    ctx: AuthContext = Depends(authorize()),
):
    """
    Generate a short-lived WebSocket ticket for the SmartBoard.

    The Flutter client calls this after Firebase auth to obtain a ticket,
    then uses it to connect to /ws?ticket=<ticket>.
    Ticket expires in 25 seconds.
    """
    import uuid as _uuid

    ticket = _uuid.uuid4().hex[:16]
    ticket_data = json.dumps(
        {
            "user_id": ctx.user_id,
            "board_id": ctx.user_id,
            "role": "board",
            "session_id": body.session_id or "",
        }
    )

    try:
        await runtime_state_store.set_raw(f"ws_ticket:{ticket}", ticket_data, ttl=120)
    except Exception as e:
        logger.warning("Redis error for WS ticket: %s", e)
        raise HTTPException(
            status_code=503,
            detail={
                "error": "service_unavailable",
                "message": "Ticket service unavailable. Try again.",
            },
        )

    from app.core.config import settings

    ws_url = f"{settings.WS_BASE_URL}/ws?ticket={ticket}"
    return WSTicketResponse(ticket=ticket, url=ws_url)


@router.get("/notifications")
async def get_board_notifications(
    limit: int = 20,
    offset: int = 0,
    ctx: AuthContext = Depends(authorize()),
):
    """Return notification history for the authenticated SmartBoard.

    Used at boot time and for pull-to-refresh fallback when WebSocket
    delivery is unavailable. Ordered by created_at DESC.
    """
    board_id = ctx.user_id

    from app.core.database import get_session_factory
    from app.models.notification import StoredNotification

    factory = get_session_factory()
    async with factory() as session:
        stmt = (
            scope_select(select(StoredNotification), StoredNotification)
            .where(StoredNotification.user_id == board_id)
            .order_by(StoredNotification.created_at.desc())
            .offset(offset)
            .limit(limit)
        )
        result = await session.execute(stmt)
        notifications = result.scalars().all()

        return [
            {
                "notification_id": n.notification_id or n.id,
                "id": n.id,
                "title": n.title,
                "body": n.body,
                "type": n.type,
                "priority": n.priority or "P3",
                "display_mode": (n.data or {}).get("display_mode", "default"),
                "duration_seconds": (n.data or {}).get("duration_seconds"),
                "requires_acknowledgement": n.requires_acknowledgement,
                "read": n.read,
                "location": (n.data or {}).get("location"),
                "safe_exit": (n.data or {}).get("safe_exit"),
                "assembly_point": (n.data or {}).get("assembly_point"),
                "precautionary_steps": (n.data or {}).get("precautionary_steps"),
                "timestamp": n.created_at.isoformat() if n.created_at else None,
            }
            for n in notifications
        ]


@router.get("/active-session")
async def get_board_active_session(
    ctx: AuthContext = Depends(authorize()),
):
    """Return the currently active session for this board, if any.

    Checks Redis first (fast path). If Redis is empty (e.g. after server
    restart), falls back to PostgreSQL by querying for any active session
    linked to this board_id. Re-populates Redis so subsequent calls are fast.
    """
    board_id = ctx.user_id

    # Fast path: check Redis
    try:
        data = await runtime_state_store.get(f"board:session:{board_id}")
        if data:
            result = {
                "active": True,
                "session_id": data["session_id"],
                "status": data.get("status", "active"),
            }
            # Include extra fields if available (set during activation)
            for key in ("section_id", "course_code", "faculty_id", "room_id", "slot_id"):
                if key in data:
                    result[key] = data[key]
            return result
    except Exception as e:
        logger.warning("Failed to check active session for board=%s: %s", board_id, e)

    # Slow path: Redis empty — check PostgreSQL for active session on this board
    try:
        from sqlalchemy import select as _sel

        from app.core.database import get_session_factory as _gf
        from app.models.attendance_session import AttendanceSession as AttendanceSessionModel

        _factory = _gf()
        async with _factory() as _db:
            result = await _db.execute(
                _sel(AttendanceSessionModel).where(
                    AttendanceSessionModel.board_id == board_id,
                    AttendanceSessionModel.status.in_(["active", "ACTIVE", "igniting", "IGNITING"]),
                )
            )
            session = result.scalar_one_or_none()
            if session:
                # Re-populate Redis so next call is fast
                try:
                    await runtime_state_store.set(
                        f"board:session:{board_id}",
                        {"session_id": session.id, "status": session.status},
                    )
                except Exception:
                    pass
                logger.info(
                    "Board %s: recovered active session %s from PostgreSQL after Redis miss",
                    board_id,
                    session.id,
                )
                return {
                    "active": True,
                    "session_id": session.id,
                    "status": session.status,
                    "section_id": session.section_id,
                    "course_code": session.course_code,
                    "faculty_id": session.faculty_id,
                    "room_id": session.room_id,
                    "slot_id": session.slot_id,
                }
    except Exception as e:
        logger.warning("PG fallback failed for board=%s: %s", board_id, e)

    return {"active": False, "session_id": None, "status": None}


@router.get("/session/resources")
async def get_board_session_resources(
    ctx: AuthContext = Depends(authorize()),
):
    """Return resources for the board's currently active session.

    Looks up the session from Redis, then returns all active resources
    linked to the session's section.
    """
    from app.core.database import get_session_factory
    from app.models.attendance_session import AttendanceSession
    from app.models.resource import Resource
    from app.services.resource_service import get_resources_for_sections

    board_id = ctx.user_id
    try:
        data = await runtime_state_store.get(f"board:session:{board_id}")
        if not data:
            return {"active": False, "resources": []}
        session_id = data.get("session_id")
        if not session_id:
            return {"active": False, "resources": []}

        # Use SessionEngine to get session details
        from app.services.session_engine import session_engine

        session_handle = await session_engine.get_session(session_id)
        if not session_handle:
            return {"active": False, "resources": []}

        section_id = session_handle.section_id
        if not section_id:
            return {"active": False, "resources": []}

        resources = await get_resources_for_sections(ctx.institution_id or "", [section_id])
        return {"active": True, "resources": resources}

    except Exception as exc:
        logger.exception("Failed to fetch board session resources: %s", exc)
        return {"active": False, "resources": []}


# ── SmartBoard Release Info ──────────────────────────────────────────────────
# Fetches latest release info from the server's own storage (authoritative source).
# No GitHub API dependency — version, commit, and release notes all come from
# the manifest stored during CI upload or admin upload.


@router.get("/release/latest")
async def get_latest_release():
    """
    Get latest SmartBoard release info.
    Reads from the server's DB manifest + filesystem — no GitHub API call.
    """
    from app.core.config import settings
    from app.services.board.board_update_service import BoardUpdateService

    manifest = await BoardUpdateService.get_latest_manifest()
    if not manifest:
        raise HTTPException(status_code=404, detail="No releases available")

    base_url = os.environ.get(
        "SERVER_PUBLIC_URL",
        settings.WS_BASE_URL.replace("wss://", "https://").replace("ws://", "http://"),
    )

    # Derive tag from minimum_version
    minimum_version = manifest.get("minimum_version", "0.0.0")
    tag = f"v{minimum_version}"

    # Find installer on disk for accurate name + size
    dots_version = minimum_version.replace("+", ".")
    installer_name = f"IntelliAttendSmartBoard-{dots_version}-Setup.exe"
    installer_size = 0
    sha256 = manifest.get("sha256", "")

    search_dirs = [
        os.environ.get("SMARTBOARD_STATIC_DIR", "/app/static/smartboard"),
        "updates",
    ]
    for search_dir in search_dirs:
        if os.path.exists(search_dir):
            installers = sorted(
                [
                    f
                    for f in os.listdir(search_dir)
                    if f.endswith(".exe") and f.startswith("IntelliAttendSmartBoard-")
                ],
                key=lambda f: os.path.getmtime(os.path.join(search_dir, f)),
                reverse=True,
            )
            if installers:
                installer_name = installers[0]
                installer_size = os.path.getsize(os.path.join(search_dir, installers[0]))
                break

    return {
        "tag_name": tag,
        "name": f"Release {tag}",
        "published_at": manifest.get("published_at", datetime.now(UTC).isoformat()),
        "body": manifest.get("release_notes", "Latest stable release"),
        "commit_hash": manifest.get("commit_hash", ""),
        "sha256": sha256,
        "assets": [
            {
                "name": installer_name,
                "size": installer_size,
                "download_url": f"{base_url}/api/v1/board/download/latest",
                "content_type": "application/x-msdownload",
            }
        ],
    }


# ── SmartBoard Download ──────────────────────────────────────────────────────
# Serves the latest installer directly from the server.
# The file is always the most recent upload (CI or manual).

import httpx
from fastapi.responses import FileResponse

STATIC_DIR = os.environ.get("SMARTBOARD_STATIC_DIR", "/app/static/smartboard")
GITHUB_REPO = "IntelliAttend/IntelliAttend-SmartBoard"
GITHUB_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"


@router.get("/download/latest")
async def download_latest_installer():
    """
    Download the latest SmartBoard installer (.exe).
    Serves the newest installer file found in the static/smartboard or updates directory.

    If no local installer is found, falls back to a 307 redirect to the latest
    GitHub release asset (worst-case safety net so the admin download page never
    dead-ends while a release exists on GitHub).
    """
    search_dirs = [STATIC_DIR, "updates"]
    for search_dir in search_dirs:
        if os.path.exists(search_dir):
            installer_files = sorted(
                [
                    f
                    for f in os.listdir(search_dir)
                    if f.endswith(".exe") and f.startswith("IntelliAttendSmartBoard-")
                ],
                key=lambda f: os.path.getmtime(os.path.join(search_dir, f)),
                reverse=True,
            )
            if installer_files:
                latest = installer_files[0]
                download_filename = latest.replace("+", ".")
                return FileResponse(
                    path=os.path.join(search_dir, latest),
                    filename=download_filename,
                    media_type="application/octet-stream",
                )

    # ── Worst-case fallback: redirect to the latest GitHub release asset ──────
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            gh_response = await client.get(
                GITHUB_API_URL,
                headers={
                    "Accept": "application/vnd.github.v3+json",
                    "User-Agent": "IntelliAttend-AdminPanel",
                },
            )
            if gh_response.status_code == 200:
                for asset in gh_response.json().get("assets", []):
                    name = asset.get("name", "")
                    if name.endswith("-Setup.exe"):
                        url = asset.get("browser_download_url")
                        if url:
                            logger.warning(
                                "No local installer found — redirecting to GitHub release asset %s",
                                name,
                            )
                            return RedirectResponse(url=url, status_code=307)
    except Exception:
        logger.exception("GitHub fallback redirect failed")

    raise HTTPException(status_code=404, detail="No installer found")


def _ws_base_url(request: Request) -> str:
    """Derive the WS origin from the caller, never from a hardcoded host."""
    origin = request.headers.get("origin")
    if origin:
        parsed = urlparse(origin)
        if parsed.scheme in ("http", "https") and parsed.netloc:
            return f"{'wss' if parsed.scheme == 'https' else 'ws'}://{parsed.netloc}"
    forwarded = request.headers.get("x-forwarded-host")
    if forwarded:
        proto = request.headers.get("x-forwarded-proto", request.url.scheme)
        return f"{'wss' if proto == 'https' else 'ws'}://{forwarded.split(',')[0].strip()}"
    proto = request.url.scheme
    return f"{'wss' if proto == 'https' else 'ws'}://{request.headers.get('host', 'localhost:8000')}"


STATIC_DIR = os.environ.get("SMARTBOARD_STATIC_DIR", "/app/static/smartboard")
GITHUB_REPO = "IntelliAttend/IntelliAttend-SmartBoard"
GITHUB_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"


