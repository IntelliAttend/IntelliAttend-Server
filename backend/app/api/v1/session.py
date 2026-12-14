"""
Session API routes
"""

import json
import logging
from datetime import UTC, datetime
from datetime import time as dt_time
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel

from app.core import time as time_mod
from app.core.authorization import AuthContext, authorize
from app.core.constants import SessionStatus
from app.core.rbac.permissions import Permission
from app.core.limiter import limiter
from app.core.timekernel.clock import server_time_payload
from app.services.runtime_state_store import runtime_state_store

# New architecture engines
from app.services.session_engine import session_engine

logger = logging.getLogger(__name__)

# Grace period (minutes) before a slot starts that the session is considered valid
_SLOT_START_GRACE_MINUTES = 30
# Grace period (minutes) after a slot ends that the session is still considered valid
_SLOT_END_GRACE_MINUTES = 30
# Minutes after a CLOSED session ended before it's considered stale
_CLOSED_SESSION_STALE_MINUTES = 30


def _parse_time_to_minutes(time_val) -> int:
    """Convert a time value (string 'HH:MM', datetime.time, or datetime) to minutes since midnight."""
    try:
        if isinstance(time_val, dt_time):
            return time_val.hour * 60 + time_val.minute
        if isinstance(time_val, datetime):
            return time_val.hour * 60 + time_val.minute
        if isinstance(time_val, str):
            parts = time_val.strip().split(" ")
            time_parts = parts[0].split(":")
            hour = int(time_parts[0])
            minute = int(time_parts[1])
            if len(parts) > 1:
                meridian = parts[1].upper()
                if meridian == "PM" and hour < 12:
                    hour += 12
                if meridian == "AM" and hour == 12:
                    hour = 0
            return hour * 60 + minute
    except Exception as e:
        logger.warning("Failed to parse time value: %s", e)
    return 0


def _now_minutes() -> int:
    """Current time as minutes since midnight, in the institution's timezone."""
    return time_mod.minutes_since_midnight()


def _now_day_of_week() -> int:
    """Current day of week in the institution's timezone (1=Monday, 7=Sunday)."""
    return time_mod.day_of_week()


def _now_date():
    """Current date in the institution's timezone."""
    return time_mod.today()


async def _is_slot_current(slot_id, grace_minutes: int = _SLOT_END_GRACE_MINUTES) -> bool:
    """Check if a timetable slot's time window is currently active.

    Returns True if the current local time falls within:
        [slot.start_time - START_GRACE, slot.end_time + grace_minutes]

    Args:
        slot_id: The timetable slot ID to check.
        grace_minutes: Grace period after slot end (default=30 for freshness,
            pass 0 for strict expiry/session-creation checks).

    Uses PostgreSQL timetable_slots as the source of truth (not Firestore)
    to avoid day_of_week mismatches between the two data stores.

    Fails closed on errors: if we cannot prove the class is live, the session
    must not be treated as current. The old fail-open path allowed a stale
    session whenever the DB hiccuped.
    """
    try:
        from sqlalchemy import text

        from app.core.database import get_session_factory
        from app.core.tenancy.context import get_tenant_context

        # `timetable_slots.id` comes from one shared sequence, so the id
        # is unique across every campus. The campus filter is still added
        # when a campus is on the stack - but it is not required, because
        # this check runs on paths (websocket, session creation) that have
        # no campus yet, and it fails open by design.
        ctx = get_tenant_context()
        sql = "SELECT day_of_week, start_time, end_time FROM timetable_slots WHERE id = :id"
        params: dict[str, Any] = {"id": int(slot_id)}
        if ctx is not None and ctx.tenant_id:
            sql += " AND institution_id = :campus"
            params["campus"] = ctx.tenant_id

        factory = get_session_factory()
        async with factory() as session:
            result = await session.execute(text(sql), params)
            row = result.fetchone()

        if not row:
            logger.debug("Slot %s not found in PG — treating as stale", slot_id)
            return False

        slot_day_int, start_time_raw, end_time_raw = row

        # Validate day of week (PG stores 1=Monday..7=Sunday)
        current_day = _now_day_of_week()
        if slot_day_int is not None and int(slot_day_int) != current_day:
            logger.debug("Slot %s day=%s but today=%s — stale", slot_id, slot_day_int, current_day)
            return False

        # Validate time window with grace periods
        def _fmt_time(t) -> str:
            if hasattr(t, "strftime"):
                return t.strftime("%H:%M")  # type: ignore[no-any-return]
            return str(t)[:5]

        start_str = _fmt_time(start_time_raw) if start_time_raw else ""
        end_str = _fmt_time(end_time_raw) if end_time_raw else ""
        if not start_str or not end_str:
            return True  # Can't validate — allow

        start_minutes = _parse_time_to_minutes(start_str)
        end_minutes = _parse_time_to_minutes(end_str)
        current_minutes = _now_minutes()

        window_start = start_minutes - _SLOT_START_GRACE_MINUTES
        window_end = end_minutes + grace_minutes

        is_current = window_start <= current_minutes <= window_end
        if not is_current:
            logger.info(
                "Slot %s time window [%s-%s] does not include current time %d min "
                "(window: %d-%d with grace)",
                slot_id,
                start_str,
                end_str,
                current_minutes,
                window_start,
                window_end,
            )
        return is_current

    except Exception as e:
        logger.warning("Slot validation failed for %s: %s — denying", slot_id, e)
        return False  # Fail closed: no proof of a live class means no session


async def _validate_session_freshness(session, repo) -> object:
    """Validate a session is still contextually relevant (not stale).

    Checks:
    1. Session must be from today (institution timezone)
    2. CLOSED sessions must have ended within the stale threshold
    3. ACTIVE/IGNITING sessions must have a slot that matches current time

    Returns the session if valid, None if stale (and auto-closes if needed).
    """
    now = datetime.now(UTC)

    # Check 1: Session must be from today (institution timezone).
    # Use the tenant's IANA zone, never a fixed +05:30 offset: a second
    # tenant in another timezone would otherwise be judged by India time.
    created_at = getattr(session, "created_at", None)
    if created_at:
        from app.core.timekernel import context_clock

        created_date = context_clock().local_date(created_at)
        today_local_date = _now_date()
        if created_date < today_local_date:
            status_val_early = SessionStatus.normalize(getattr(session, "status", None))
            if status_val_early in (SessionStatus.ACTIVE, SessionStatus.IGNITING):
                logger.info(
                    "CURRENT_STATE: auto-closing stale session %s from %s (today local=%s)",
                    session.id,
                    created_date,
                    today_local_date,
                )
                try:
                    await session_engine.end_session(session.id, force=True)
                except Exception as e:
                    logger.warning("Failed to auto-close stale session %s: %s", session.id, e)
            return None

    # Check 2: If CLOSED, must be recent
    status_val = SessionStatus.normalize(getattr(session, "status", None))
    if status_val == SessionStatus.CLOSED:
        ended_at = getattr(session, "ended_at", None)
        if ended_at:
            ended_utc = ended_at if ended_at.tzinfo else ended_at.replace(tzinfo=UTC)
            minutes_since_end = (now - ended_utc).total_seconds() / 60
            if minutes_since_end > _CLOSED_SESSION_STALE_MINUTES:
                logger.info(
                    "CURRENT_STATE: stale CLOSED session %s (ended %.0f min ago)",
                    session.id,
                    minutes_since_end,
                )
                return None

    # Check 3: If ACTIVE/IGNITING, verify slot matches current time
    if status_val in (SessionStatus.ACTIVE, SessionStatus.IGNITING):
        slot_id = getattr(session, "slot_id", None)
        if slot_id and not await _is_slot_current(slot_id):
            logger.info(
                "CURRENT_STATE: auto-closing stale session %s (slot %s expired)",
                session.id,
                slot_id,
            )
            try:
                # Force is required: a stale session may have no submitted
                # roster yet, and end_session() refuses otherwise, which
                # silently left stale ACTIVE sessions alive.
                await session_engine.end_session(session.id, force=True)
            except Exception as e:
                logger.warning("Failed to auto-close stale session %s: %s", session.id, e)
            return None

    return session


router = APIRouter()


class SessionStatusUpdate(BaseModel):
    status: str
    device_info: dict | None = None
    updated_at: str | None = None


class StartExistingSessionRequest(BaseModel):
    session_id: str
    force: bool = False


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
    return {"status": "success", **server_time_payload()}


@router.get("/active")
async def get_active_sessions(
    ctx: AuthContext = Depends(authorize()),
):
    """
    Get all currently active sessions
    Used by Admin Portal for live monitoring
    """
    if ctx.role not in ("faculty", "admin", "super_admin", "hod"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only faculty and admins can view active sessions.",
        )
    return await session_engine.get_active_sessions()


@router.get("/active/{room_id}")
async def get_active_session_by_room(
    room_id: str,
    device_hash: str | None = None,
    ctx: AuthContext = Depends(authorize()),
):
    """
    Resume Flow for SmartBoard
    Returns session context if an active session exists for this room.
    Verifies hardware binding if device_hash is provided.
    """
    return await session_engine.get_active_session_by_room(room_id, device_hash)


@router.post("/sync/vault")
async def sync_offline_vault(
    request: BatchAttendanceSync,
    ctx: AuthContext = Depends(authorize()),
):
    """
    Batch process offline attendance scans from SmartBoard Vault
    """
    from datetime import datetime

    from app.services.board.board_mark_service import BoardMarkService

    if ctx.role not in ("faculty", "admin", "super_admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only faculty and admins can sync attendance vault.",
        )

    # Group records by session_id and batch-mark
    session_groups: dict[str, list[str]] = {}
    for record in request.records:
        session_groups.setdefault(record.session_id, []).append(record.student_id)

    results = []
    for sid, students in session_groups.items():
        try:
            await BoardMarkService.mark_students(
                session_id=sid,
                present_student_ids=students,
                absent_student_ids=[],
                finalize=False,
            )
            results.extend([{"student_id": s, "status": "success"} for s in students])
        except Exception as e:
            results.extend(
                [{"student_id": s, "status": "failed", "error": str(e)} for s in students]
            )

    # Look up current session state for response enrichment
    now = datetime.now(UTC)
    state_info = {"state": SessionStatus.ACTIVE, "version": 0}

    return {
        "state": state_info["state"],
        "version": state_info["version"],
        "server_time": now.isoformat(),
        "processed_count": len(request.records),
        "results": results,
    }


async def _verify_session_ownership(session_id: str, ctx: AuthContext):
    """Verify that the current user owns the session or may override it."""
    session = await session_engine.get_session(session_id)
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Session not found.",
        )
    if can_override_session_ownership(ctx):
        return session
    session_faculty = session.get("faculty_id", "")
    if ctx.user_id != session_faculty and ctx.email != session_faculty:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to modify this session.",
        )
    return session


def can_override_session_ownership(ctx: AuthContext) -> bool:
    """Session-ownership override is a resolved permission, not a role name.

    Admin holds ``attendance:override``; a tenant may grant it to any role.
    A platform super-admin is exempt. The legacy ``users.role`` value (which
    a custom role such as ``exam_cell`` may set to ``admin``) never grants it.
    """
    return (
        ctx.role == "super_admin"
        or Permission.ATTENDANCE_OVERRIDE.value in ctx.permissions
    )


# REMOVED: POST /verify-otp — broken legacy endpoint (searched wrong status).
# Use POST /board/session/initiate instead (via ignition_engine.verify_otp()).


# REMOVED: POST /create — broken legacy endpoint (6-digit OTP, no Redis storage).
# Use POST /faculty/start_session instead (via ignition_engine.request_ignition()).


@router.get("/current-state")
async def get_current_session_state(
    ctx: AuthContext = Depends(authorize()),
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
    room_id = ctx.room_id if ctx.role == "board" else None
    if room_id:
        session = await repo.get_session_by_room_and_statuses(
            room_id,
            [SessionStatus.IGNITING, SessionStatus.ACTIVE, SessionStatus.CLOSED],
        )

    # 2. Try section-based lookup (Student)
    if not session:
        section_id = getattr(ctx, "section_id", None)
        if section_id:
            session = await repo.get_session_by_section(
                section_id,
                [SessionStatus.IGNITING, SessionStatus.ACTIVE, SessionStatus.CLOSED],
            )

    # 3. Try faculty-based lookup
    if not session:
        session = await repo.get_active_session_by_faculty(ctx.user_id)
    if not session:
        session = await repo.find_one(faculty_id=ctx.user_id, status=SessionStatus.IGNITING)
    if not session:
        session = await repo.find_one(faculty_id=ctx.user_id, status=SessionStatus.CLOSED)

    # ── Time-window validation: reject stale sessions ────────────────
    if session:
        session = await _validate_session_freshness(session, repo)

    if session:
        resp = await _build_state_response(session)
        logger.info(
            "CURRENT_STATE: session=%s state=%s version=%s",
            resp.get("session_id"),
            resp.get("state"),
            resp.get("version"),
        )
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
        "slot_id": None,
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
    raw_status = SessionStatus.normalize(session.status if hasattr(session, "status") else None)

    present = 0
    total = 0
    absent = 0

    if raw_status == SessionStatus.ACTIVE:
        present = await repo.get_total_present_count(session.id)
        total = await repo.get_roster_count(session.id)
        absent = total - present
    elif raw_status in (SessionStatus.IGNITING, SessionStatus.CLOSED):
        total = await repo.get_roster_count(session.id) if hasattr(session, "id") else 0

    version_val = getattr(session, "version", 0) or 0
    session_id = session.id if hasattr(session, "id") else None
    faculty_id = getattr(session, "faculty_id", None)

    # Get faculty name from doc_cache (Firestore) instead of direct SQL
    faculty_name = None
    if faculty_id:
        try:
            from app.core.doc_cache import get_cached_doc

            faculty_data = await get_cached_doc("faculties", faculty_id)
            if faculty_data:
                faculty_name = faculty_data.get("name")
        except Exception as e:
            logger.warning("Failed to fetch faculty info for %s: %s", faculty_id, e)

    websocket_token = None
    if session_id:
        try:
            from app.services.runtime_state_store import runtime_state_store

            auth_data = await runtime_state_store.get(f"session:auth:{session_id}")
            if auth_data:
                websocket_token = auth_data.get("websocket_token")
        except Exception as e:
            logger.warning("Failed to get websocket token for session %s: %s", session_id, e)

    resp = {
        "status": "success",
        "state": raw_status,
        "session_id": session_id,
        "course_name": getattr(session, "course_code", None),
        "faculty_name": faculty_name,
        "section_id": getattr(session, "section_id", None),
        "room": getattr(session, "room_id", None),
        "slot_id": getattr(session, "slot_id", None),
        "present": present,
        "absent": absent,
        "total_students": total,
        "server_time": now.isoformat(),
        "version": version_val,
        "websocket_token": websocket_token,
    }

    if raw_status == SessionStatus.IGNITING:
        resp["otp_required"] = True

    return resp


@router.get("/{session_id}")
async def get_session(
    session_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    """Get session details"""
    await _verify_session_ownership(session_id, ctx)
    session = await session_engine.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return {
        "session_id": session.id,
        "faculty_id": session.faculty_id,
        "section_id": session.section_id,
        "course_code": session.course_code,
        "room_id": session.room_id,
        "slot_id": session.slot_id,
        "status": session.status,
        "version": session.version,
        "created_at": session.created_at.isoformat() if session.created_at else None,
        "started_at": session.started_at.isoformat() if session.started_at else None,
        "ended_at": session.ended_at.isoformat() if session.ended_at else None,
        "submitted_at": session.submitted_at.isoformat() if session.submitted_at else None,
    }


@router.post("/{session_id}/end")
@limiter.limit("10/minute")
async def end_session(
    request: Request,
    session_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    """End an active session"""
    await _verify_session_ownership(session_id, ctx)
    result = await session_engine.end_session(session_id)
    return {
        "session_id": result.id,
        "status": result.status,
        "version": result.version,
        "ended_at": result.ended_at.isoformat() if result.ended_at else None,
    }


@router.patch("/{session_id}/status", dependencies=[Depends(authorize())])
@limiter.limit("10/minute")
async def update_session_status(
    session_id: str,
    request: SessionStatusUpdate,
    ctx: AuthContext = Depends(authorize()),
):
    """Update session status (active/paused/ended)"""
    await _verify_session_ownership(session_id, ctx)
    return await session_engine.update_session_status(
        session_id, request.status, request.device_info
    )


@router.post("/terminate")
@limiter.limit("10/minute")
async def terminate_session(
    request: Request,
    body: StartExistingSessionRequest,
    ctx: AuthContext = Depends(authorize()),
):
    """
    Terminate an active session.

    Faculty calls this from mobile app to end a session.
    Delegates to session_engine.end_session().
    If force=True, bypasses the submitted_at check (for error recovery).
    """
    await _verify_session_ownership(body.session_id, ctx)
    result = await session_engine.end_session(body.session_id, force=body.force)
    return {
        "session_id": result.id,
        "status": result.status,
        "version": result.version,
        "ended_at": result.ended_at.isoformat() if result.ended_at else None,
    }


@router.post("/{session_id}/rescue-seed", dependencies=[Depends(authorize())])
async def generate_rescue_seed(
    session_id: str,
    request: RescueSeedRequest,
    ctx: AuthContext = Depends(authorize()),
):
    """Generate a rescue seed for faculty device recovery"""
    await _verify_session_ownership(session_id, ctx)
    return await session_engine.generate_rescue_seed(session_id, request.seed, request.device_info)
