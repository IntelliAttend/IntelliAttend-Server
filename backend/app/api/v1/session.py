"""
Session API routes
"""

import json
import logging
from datetime import UTC, datetime, timedelta
from datetime import time as dt_time

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel

from app.core.constants import SessionStatus
from app.core.limiter import limiter
from app.core.security import get_current_user, role_checker
from app.schemas.auth_schema import UserProfile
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


def _get_ist_now_minutes() -> int:
    """Get current time in IST (Asia/Kolkata = UTC+5:30) as minutes since midnight."""
    utc_now = datetime.now(UTC)
    ist_now = utc_now + timedelta(hours=5, minutes=30)
    return ist_now.hour * 60 + ist_now.minute


def _get_ist_now_day_of_week() -> int:
    """Get current day of week in IST (1=Monday, 7=Sunday)."""
    utc_now = datetime.now(UTC)
    ist_now = utc_now + timedelta(hours=5, minutes=30)
    return ist_now.isoweekday()


async def _is_slot_current(slot_id) -> bool:
    """Check if a timetable slot's time window is currently active (with grace periods).

    For lab groups (slots with lab_group_id), uses the full lab group time range
    (min start_time → max end_time) so a session started in hour 1 remains valid
    through hours 2-3.

    Returns True if the current IST time falls within:
        [slot.start_time - START_GRACE, slot.end_time + END_GRACE]
    or for lab groups:
        [group.start_time - START_GRACE, group.end_time + END_GRACE]

    Uses PostgreSQL timetable_slots as the source of truth (not Firestore)
    to avoid day_of_week mismatches between the two data stores.

    Falls back to True on errors (fail-open for slot validation — the
    day-of-week / created-at checks are the harder gates).
    """
    try:
        from sqlalchemy import text

        from app.core.database import get_session_factory

        factory = get_session_factory()
        async with factory() as session:
            result = await session.execute(
                text(
                    "SELECT day_of_week, start_time, end_time, lab_group_id "
                    "FROM timetable_slots WHERE id = :id"
                ),
                {"id": int(slot_id)},
            )
            row = result.fetchone()

        if not row:
            logger.debug("Slot %s not found in PG — treating as stale", slot_id)
            return False

        slot_day_int, start_time_raw, end_time_raw, lab_group_id = row

        # Validate day of week (PG stores 1=Monday..7=Sunday)
        current_day = _get_ist_now_day_of_week()
        if slot_day_int is not None and int(slot_day_int) != current_day:
            logger.debug("Slot %s day=%s but today=%s — stale", slot_id, slot_day_int, current_day)
            return False

        # For lab groups, use the full group time range
        if lab_group_id:
            from sqlalchemy import text as _sql_text

            factory2 = get_session_factory()
            async with factory2() as grp_session:
                grp_result = await grp_session.execute(
                    _sql_text(
                        "SELECT MIN(start_time), MAX(end_time) "
                        "FROM timetable_slots WHERE lab_group_id = :gid"
                    ),
                    {"gid": lab_group_id},
                )
                grp_row = grp_result.fetchone()
                if grp_row and grp_row[0] and grp_row[1]:
                    start_time_raw, end_time_raw = grp_row[0], grp_row[1]

        # Validate time window with grace periods
        def _fmt_time(t) -> str:
            if hasattr(t, "strftime"):
                return t.strftime("%H:%M")
            return str(t)[:5]

        start_str = _fmt_time(start_time_raw) if start_time_raw else ""
        end_str = _fmt_time(end_time_raw) if end_time_raw else ""
        if not start_str or not end_str:
            return True  # Can't validate — allow

        start_minutes = _parse_time_to_minutes(start_str)
        end_minutes = _parse_time_to_minutes(end_str)
        current_minutes = _get_ist_now_minutes()

        window_start = start_minutes - _SLOT_START_GRACE_MINUTES
        window_end = end_minutes + _SLOT_END_GRACE_MINUTES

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
        logger.warning("Slot validation failed for %s: %s — allowing", slot_id, e)
        return True  # Fail-open: if we can't validate, allow the session


async def _validate_session_freshness(session, repo) -> object:
    """Validate a session is still contextually relevant (not stale).

    Checks:
    1. Session must be from today
    2. CLOSED sessions must have ended within the stale threshold
    3. ACTIVE/IGNITING sessions must have a slot that matches current time

    Returns the session if valid, None if stale (and auto-closes if needed).
    """
    now = datetime.now(UTC)

    # Check 1: Session must be from today
    created_at = getattr(session, "created_at", None)
    if created_at:
        # Normalize: if created_at is naive, treat as UTC
        created_utc = created_at if created_at.tzinfo else created_at.replace(tzinfo=UTC)
        if created_utc.date() < now.date():
            status_val_early = SessionStatus.normalize(getattr(session, "status", None))
            if status_val_early in (SessionStatus.ACTIVE, SessionStatus.IGNITING):
                logger.info(
                    "CURRENT_STATE: auto-closing stale session %s from %s (today=%s)",
                    session.id,
                    created_utc.date(),
                    now.date(),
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
                await session_engine.end_session(session.id)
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
    return await session_engine.get_active_sessions()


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
    return await session_engine.get_active_session_by_room(room_id, device_hash)


@router.post("/sync/vault")
async def sync_offline_vault(
    request: BatchAttendanceSync,
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Batch process offline attendance scans from SmartBoard Vault
    """
    from datetime import datetime

    from app.services.board.board_mark_service import BoardMarkService

    if current_user.role not in ("faculty", "admin", "super_admin"):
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
                present_emails=students,
                absent_emails=[],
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


async def _verify_session_ownership(session_id: str, current_user: UserProfile):
    """Verify that the current user owns the session or is an admin."""
    session = await session_engine.get_session(session_id)
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Session not found.",
        )
    if current_user.role in ("admin", "super_admin"):
        return session
    session_faculty = session.get("faculty_id", "")
    if (
        current_user.id != session_faculty
        and current_user.email != session_faculty
        and current_user.user_id != session_faculty
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to modify this session.",
        )
    return session


# REMOVED: POST /verify-otp — broken legacy endpoint (searched wrong status).
# Use POST /board/session/initiate instead (via ignition_engine.verify_otp()).


# REMOVED: POST /create — broken legacy endpoint (6-digit OTP, no Redis storage).
# Use POST /faculty/start_session instead (via ignition_engine.request_ignition()).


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
    current_user: UserProfile = Depends(get_current_user),
):
    """Get session details"""
    await _verify_session_ownership(session_id, current_user)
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
    current_user: UserProfile = Depends(get_current_user),
):
    """End an active session"""
    await _verify_session_ownership(session_id, current_user)
    result = await session_engine.end_session(session_id)
    return {
        "session_id": result.id,
        "status": result.status,
        "version": result.version,
        "ended_at": result.ended_at.isoformat() if result.ended_at else None,
    }


@router.patch("/{session_id}/status", dependencies=[Depends(role_checker(["faculty", "admin"]))])
@limiter.limit("10/minute")
async def update_session_status(
    session_id: str,
    request: SessionStatusUpdate,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin"])),
):
    """Update session status (active/paused/ended)"""
    await _verify_session_ownership(session_id, current_user)
    return await session_engine.update_session_status(
        session_id, request.status, request.device_info
    )


@router.post("/terminate")
@limiter.limit("10/minute")
async def terminate_session(
    request: Request,
    body: StartExistingSessionRequest,
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Terminate an active session.

    Faculty calls this from mobile app to end a session.
    Delegates to session_engine.end_session().
    If force=True, bypasses the submitted_at check (for error recovery).
    """
    await _verify_session_ownership(body.session_id, current_user)
    result = await session_engine.end_session(body.session_id, force=body.force)
    return {
        "session_id": result.id,
        "status": result.status,
        "version": result.version,
        "ended_at": result.ended_at.isoformat() if result.ended_at else None,
    }


@router.post(
    "/{session_id}/rescue-seed", dependencies=[Depends(role_checker(["faculty", "admin"]))]
)
async def generate_rescue_seed(
    session_id: str,
    request: RescueSeedRequest,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin"])),
):
    """Generate a rescue seed for faculty device recovery"""
    await _verify_session_ownership(session_id, current_user)
    return await session_engine.generate_rescue_seed(session_id, request.seed, request.device_info)
