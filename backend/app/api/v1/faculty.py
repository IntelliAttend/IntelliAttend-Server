"""
Faculty API routes - complete implementation for Phase 2
"""

import logging
from datetime import UTC, datetime

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)

from app.core.authorization import AuthContext, authorize
from app.core.config import settings
from app.core.constants import SessionStatus
from app.core.rbac.permissions import Permission
from app.core.tenancy.repository import guard_fetch_or_none, scope_select
from app.models.student_profile import StudentProfile
from app.models.user import User
from app.repositories.faculty_repository import FacultyRepository
from app.schemas.faculty_manual_schema import (
    OfflineSyncRequest,
    OfflineSyncResponse,
)
from app.schemas.faculty_schema import (
    AdhocAssignmentRequest,
    AttendanceStats,
    BatchAttendanceRequest,
    BatchAttendanceResponse,
    CorrectionRequest,
    CorrectionResponse,
    DeviceRegisterRequest,
    DeviceRegisterResponse,
    FacultyCohort,
    FacultyCohortsResponse,
    FacultyHydrateResponse,
    FacultyScheduleResponse,
    FacultySyncResponse,
    LiveStatusResponse,
    OTPRefreshRequest,
    OTPResponse,
    SessionCreateRequest,
    StudentAttendanceStatus,
)
from app.services.academic.faculty_hydration_service import FacultyHydrationService
from app.services.academic.faculty_service import FacultyService
from app.services.academic.schedule_service import ScheduleService

# New architecture engines
from app.services.ignition_engine import ignition_engine
from app.services.runtime_state_store import runtime_state_store
from app.services.session_engine import session_engine

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/register-device", response_model=DeviceRegisterResponse)
async def register_faculty_device(
    device_data: DeviceRegisterRequest,
    ctx: AuthContext = Depends(authorize()),
):
    """
    Bind a physical device to the faculty's account.
    Uses the same devices table as the student pipeline.
    Strict one-device policy: if a different device is already bound, reject.
    """
    faculty_id = ctx.user_id
    from app.core.database import get_session_factory
    from app.models.department import Device as DeviceModel
    from app.repositories.device_repository import DeviceRepository

    device_repo = DeviceRepository()

    # 1. Check PostgreSQL devices table (source of truth)
    existing_device = await device_repo.get_by_user_id(faculty_id)
    if existing_device:
        if existing_device.device_fingerprint != device_data.fingerprint:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "error_code": "DEVICE_ALREADY_BOUND",
                    "message": "This account is already bound to another device. Contact IT for a reset.",
                },
            )
        # Same device — update metadata
        if device_data.device_model or device_data.device_brand:
            existing_device.device_info = {
                "device_id": device_data.device_id,
                "device_model": device_data.device_model,
                "device_brand": device_data.device_brand,
                "os_version": device_data.os_version,
            }
        factory = get_session_factory()
        async with factory() as session:
            session.add(existing_device)
            await session.commit()

        return DeviceRegisterResponse(
            success=True,
            message="Device already registered. Metadata updated.",
            device_id=device_data.device_id,
            registered_at=datetime.now(UTC),
        )

    # 2. First-time registration: create device record in PostgreSQL
    device_info = {
        "device_id": device_data.device_id,
        "device_model": device_data.device_model,
        "device_brand": device_data.device_brand,
        "os_version": device_data.os_version,
    }
    factory = get_session_factory()
    async with factory() as session:
        device = DeviceModel(
            user_id=faculty_id,
            device_fingerprint=device_data.fingerprint or device_data.device_id,
            device_info=device_info,
            platform=device_data.os_version or "unknown",
            is_trusted=True,
            status="active",
        )
        session.add(device)
        await session.commit()

    from app.services.audit_service import AuditService

    await AuditService.log_action(
        actor_id=faculty_id,
        action_type="DEVICE_REGISTERED",
        resource="DEVICE",
        resource_id=faculty_id,
        details={"device_id": device_data.device_id, "device_model": device_data.device_model},
    )

    return DeviceRegisterResponse(
        success=True,
        message="Device successfully bound to account.",
        device_id=device_data.device_id,
        registered_at=datetime.now(UTC),
    )


@router.get("/schedule", response_model=FacultyScheduleResponse)
async def get_faculty_schedule(
    date: str | None = None,
    ctx: AuthContext = Depends(authorize()),
):
    """
    Get faculty schedule for a specific date (defaults to today)
    """
    return await ScheduleService.get_faculty_schedule(ctx.user_id, date)


@router.get("/cohorts", response_model=FacultyCohortsResponse)
async def get_faculty_cohorts(
    ctx: AuthContext = Depends(authorize()),
):
    """
    Get all unique cohorts (Year + Section + Subject) assigned to this faculty
    """
    faculty_id = ctx.user_id

    from app.services.academic.timetable_assignment_service import TimetableAssignmentService

    # Try new schema first
    try:
        new_assignments = await TimetableAssignmentService.get_all_by_faculty(faculty_id)
    except Exception as e:
        import logging

        logging.getLogger(__name__).debug("New schema cohorts query failed: %s", e)
        new_assignments = []

    all_slots = new_assignments or []

    cohorts_map = {}

    for data in all_slots:
        sub_id = data.get("subject_id")
        sec_id = data.get("section_id")
        if not sub_id or not sec_id:
            continue

        key = f"{sec_id}_{sub_id}"

        if key not in cohorts_map:
            import asyncio

            from app.core.doc_cache import get_cached_doc

            details_tasks = [
                get_cached_doc("subjects", sub_id),
                get_cached_doc("sections", sec_id),
            ]
            details_results = await asyncio.gather(*details_tasks)

            subject_data = details_results[0] if details_results[0] else {}
            section_data = details_results[1] if details_results[1] else {}

            cohorts_map[key] = FacultyCohort(
                year=section_data.get("year", 0),
                section_id=sec_id,
                section_name=section_data.get("section_name", "Unknown"),
                subject_id=sub_id,
                subject_name=subject_data.get("subject_name")
                or subject_data.get("name", "Unknown"),
                subject_code=subject_data.get("subject_code")
                or subject_data.get("code", "Unknown"),
            )

    return FacultyCohortsResponse(
        faculty_id=faculty_id,
        cohorts=await _attach_cohort_counts(list(cohorts_map.values())),
    )


async def _attach_cohort_counts(cohorts: list[FacultyCohort]) -> list[FacultyCohort]:
    """Attach active-enrollment student counts per section in one grouped query."""
    if not cohorts:
        return cohorts

    from sqlalchemy import func, select

    from app.core.database import get_session_factory
    from app.models.enrollment import Enrollment

    section_ids = list({c.section_id for c in cohorts})
    factory = get_session_factory()
    async with factory() as session:
        stmt = (
            scope_select(select(Enrollment.section_id, func.count(func.distinct(Enrollment.student_id))), Enrollment)
            .where(
                Enrollment.section_id.in_(section_ids),
                Enrollment.status == "active",
            )
            .group_by(Enrollment.section_id)
        )
        rows = (await session.execute(stmt)).all()

    counts = {section_id: int(n) for section_id, n in rows}
    for c in cohorts:
        c.course_code = c.course_code or c.subject_code
        c.student_count = counts.get(c.section_id, 0)
    return cohorts


@router.get("/my-allocations")
async def get_my_allocations(
    semester: int | None = Query(None, ge=1, le=8),
    ctx: AuthContext = Depends(authorize()),
):
    """
    Get all active allocations for the current faculty member.
    Returns subjects, sections, and regulation info for the faculty's assigned courses.
    """
    from app.modules.allocation.service import AllocationService

    allocations = await AllocationService.get_my_allocations(
        faculty_id=ctx.user_id,
        semester=semester,
    )
    return {"faculty_id": ctx.user_id, "allocations": allocations}


@router.post("/start_session")
async def start_session(
    session_data: SessionCreateRequest,
    request: Request,
    ctx: AuthContext = Depends(authorize()),
):
    """Faculty-facing transport for the canonical ignition engine.

    Wire shape stays as the mobile Faculty app expects (`OTPResponse` with the
    OTP visible on-screen). Internally this delegates to
    `IgnitionService.request_ignition` so there is exactly one engine producing
    OTP, session_secret, and Redis state — the SmartBoard's `/session/initiate`
    consumes the same secret.
    """
    logger.warning(
        "start_session ENTERED: slot=%s faculty=%s role=%s",
        session_data.slot_id,
        ctx.email,
        ctx.role,
    )
    try:
        return await _start_session_inner(session_data, request, ctx)
    except HTTPException as e:
        if e.status_code in (400, 403, 404, 409):
            error_code = (
                e.detail.get("error_code", "UNKNOWN") if isinstance(e.detail, dict) else "UNKNOWN"
            )
            logger.warning(
                "start_session rejected: %s (slot=%s, faculty=%s)",
                error_code,
                session_data.slot_id,
                ctx.email,
            )
        raise


async def _start_session_inner(
    session_data: SessionCreateRequest,
    request: Request,
    ctx: AuthContext,
):
    import time as _time

    t_start = _time.perf_counter()
    if not session_data.slot_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error_code": "MISSING_SLOT_ID",
                "message": "slot_id is required. Start sessions from a scheduled timetable slot.",
            },
        )

    faculty_id = ctx.email

    from app.core.doc_cache import get_cached_doc
    from app.services.academic.timetable_assignment_service import TimetableAssignmentService

    assignment = await TimetableAssignmentService.get_by_id(session_data.slot_id)
    slot = None

    if assignment:
        slot = assignment
    else:
        slot = await get_cached_doc("timetable_slots", session_data.slot_id)
        if not slot:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"error_code": "SLOT_NOT_FOUND", "message": "Timetable slot not found."},
            )

    if faculty_id not in slot.get("faculty_emails", []) and slot.get("faculty_id") != faculty_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "error_code": "SLOT_OWNERSHIP_MISMATCH",
                "message": "This timetable slot does not belong to the authenticated faculty.",
            },
        )

    classroom_id = slot.get("classroom_id")
    section_id = slot.get("section_id")
    subject_id = slot.get("subject_id")
    if not (classroom_id and section_id and subject_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error_code": "SLOT_INCOMPLETE",
                "message": "Slot is missing classroom_id, section_id, or subject_id.",
            },
        )

    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.board_profile import BoardProfile
    from app.models.department import Room

    factory = get_session_factory()
    async with factory() as session:
        room = guard_fetch_or_none(await session.get(Room, classroom_id))
        bp_result = await session.execute(
            scope_select(select(BoardProfile), BoardProfile)
            .where(BoardProfile.room_id == classroom_id, BoardProfile.status == "active")
            .limit(1)
        )

        if not room:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={
                    "error_code": "CLASSROOM_NOT_FOUND",
                    "message": f"Classroom {classroom_id} not found.",
                },
            )

        board_profile = bp_result.scalar_one_or_none()
        smartboard_id = board_profile.user_id if board_profile else None

    if not smartboard_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error_code": "BOARD_UNBOUND",
                "message": f"No SmartBoard is bound to classroom {classroom_id}.",
            },
        )

    # Validate time window: reject session start during breaks or outside slot time
    from app.api.v1.session import _is_slot_current

    if not await _is_slot_current(session_data.slot_id, grace_minutes=0):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error_code": "SLOT_NOT_CURRENT",
                "message": "Cannot start session: the timetable slot is not currently active. "
                "Sessions can only be started within the scheduled time window.",
            },
        )

    result = await ignition_engine.request_ignition(
        smartboard_id=smartboard_id,
        faculty_id=faculty_id,
        classroom_id=classroom_id,
        section_id=section_id,
        subject_id=subject_id,
        slot_id=session_data.slot_id,
    )

    expires_at = result.expires_at
    now = datetime.now(UTC)
    seconds_remaining = max(0, int((expires_at - now).total_seconds()))

    ws_url = f"{settings.WS_BASE_URL}/ws?session_id={result.session_id}"

    elapsed_ms = (_time.perf_counter() - t_start) * 1000
    logger.info(
        "_start_session_inner response ready: slot=%s elapsed=%.1fms",
        session_data.slot_id,
        elapsed_ms,
    )
    return {
        "session_id": result.session_id,
        "state": SessionStatus.IGNITING,
        "version": 1,
        "server_time": now.isoformat(),
        "otp": result.otp,
        "expires_at": expires_at,
        "seconds_remaining": seconds_remaining,
        "websocket_url": ws_url,
    }


@router.post("/refresh_otp")
async def refresh_otp(
    refresh_data: OTPRefreshRequest,
    ctx: AuthContext = Depends(authorize()),
):
    """
    Generate a new 30-second OTP for an active session (Body-based for SPEC alignment)
    """
    return await session_engine.refresh_otp(refresh_data.session_id)


@router.get("/pin")
async def get_faculty_pin(
    ctx: AuthContext = Depends(authorize()),
):
    """Get the faculty's PIN status. Plaintext PIN is never returned."""
    from app.services.pin_service import pin_service

    faculty_id = ctx.email
    status_info = await pin_service.get_pin_status(faculty_id)
    return {
        "has_pin": status_info["has_pin"],
        "pin": None,
        "expires_at": status_info["expires_at"],
        "ttl_hours": status_info["ttl_hours"],
        "ttl_seconds": status_info["ttl_seconds"],
        "is_expired": status_info["is_expired"],
        "created_at": status_info["created_at"],
        "updated_at": status_info["updated_at"],
        "whatsapp_delivery": "not_generated",
        "message": "PIN active." if status_info["has_pin"] else "No PIN set.",
    }


@router.put("/pin")
async def set_faculty_pin(
    payload: dict,
    ctx: AuthContext = Depends(authorize()),
):
    """Set or change the faculty's own PIN. Only the authenticated faculty can do this.

    The PIN is hashed at rest (PBKDF2-SHA256, per-faculty salt) and never stored in plaintext.
    """
    from app.services.pin_service import pin_service

    faculty_id = ctx.email
    pin = payload.get("pin")
    confirm_pin = payload.get("confirm_pin")
    if confirm_pin is not None and pin != confirm_pin:
        raise HTTPException(
            status_code=422,
            detail={"error_code": "PIN_CONFIRM_MISMATCH", "message": "PIN confirmation does not match."},
        )

    await pin_service.set_pin(faculty_id, pin)
    status_info = await pin_service.get_pin_status(faculty_id)
    return {
        "has_pin": True,
        "pin": None,
        "expires_at": status_info["expires_at"],
        "ttl_hours": status_info["ttl_hours"],
        "ttl_seconds": status_info["ttl_seconds"],
        "is_expired": status_info["is_expired"],
        "created_at": status_info["created_at"],
        "updated_at": status_info["updated_at"],
        "whatsapp_delivery": "not_applicable",
        "message": "PIN saved. Only you know this PIN.",
    }


@router.delete("/pin")
async def delete_faculty_pin(
    ctx: AuthContext = Depends(authorize()),
):
    """Revoke the faculty's own PIN. Only the authenticated faculty can do this."""
    from app.services.pin_service import pin_service

    faculty_id = ctx.email
    result = await pin_service.delete_pin(faculty_id)
    return {
        "has_pin": False,
        "deleted": result["deleted"],
        "message": "PIN revoked." if result["deleted"] else "No PIN to revoke.",
    }


@router.post("/pin/regenerate")
async def regenerate_faculty_pin(
    background_tasks: BackgroundTasks,
    ctx: AuthContext = Depends(authorize()),
):
    """Generate a new random PIN (old one invalidated instantly).

    The plaintext PIN is returned once so the client can display it. It is not stored.
    """
    from app.services.pin_service import pin_service
    from app.services.whatsapp_service import send_faculty_pin

    faculty_id = ctx.email
    await pin_service.check_change_rate_limit(faculty_id)
    result = await pin_service.generate_pin(faculty_id)

    whatsapp_delivery = "queued"
    if not (settings.OPENWA_ENABLED and settings.PIN_WHATSAPP_ENABLED):
        whatsapp_delivery = "disabled"
    else:
        background_tasks.add_task(send_faculty_pin, faculty_id, result["pin"], result["expires_at"])

    return {
        "has_pin": True,
        "pin": result["pin"],
        "expires_at": result["expires_at"],
        "ttl_hours": result["ttl_hours"],
        "ttl_seconds": result["ttl_seconds"],
        "whatsapp_delivery": whatsapp_delivery,
        "message": "New PIN generated. Save it now; it cannot be shown again.",
    }


# ---------------------------------------------------------------------------
# Faculty SmartBoard — allowed boards + restricted notifications
# ---------------------------------------------------------------------------

ALLOWED_FACULTY_NOTIFY_PRIORITIES = {"P1", "P2", "P3"}
PRIORITY_DISPLAY_MODE = {"P1": "overlay", "P2": "reminder", "P3": "default"}
PRIORITY_TYPE = {"P1": "alert", "P2": "warning", "P3": "info"}


async def _faculty_allowed_board_ids(db, faculty_id: str) -> list[str]:
    from sqlalchemy import select

    from app.models.board_profile import BoardProfile
    from app.models.enrollment import TimetableSlot

    slot_rows = await db.execute(
        scope_select(select(TimetableSlot.room_id).distinct(), TimetableSlot).where(
            TimetableSlot.faculty_id == faculty_id,
            TimetableSlot.room_id.is_not(None),
        )
    )
    room_ids = [r for r in slot_rows.scalars().all() if r]
    if not room_ids:
        return []

    board_rows = await db.execute(
        scope_select(select(BoardProfile.user_id), BoardProfile).where(
            BoardProfile.room_id.in_(room_ids),
            BoardProfile.status == "active",
        )
    )
    return [b for b in board_rows.scalars().all() if b]


@router.get("/smartboards")
async def get_faculty_smartboards(
    ctx: AuthContext = Depends(authorize()),
):
    """List SmartBoards in rooms where the faculty is assigned (via timetable slots)."""
    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.board_profile import BoardProfile
    from app.models.department import Room
    from app.models.enrollment import TimetableSlot

    faculty_id = ctx.user_id
    factory = get_session_factory()
    async with factory() as db:
        slot_rows = await db.execute(
            scope_select(
                select(
                    TimetableSlot.room_id,
                    TimetableSlot.section_id,
                    TimetableSlot.course_code,
                ).distinct(),
                TimetableSlot,
            ).where(
                TimetableSlot.faculty_id == faculty_id,
                TimetableSlot.room_id.is_not(None),
            )
        )
        slots = slot_rows.all()
        room_ids = sorted({r.room_id for r in slots if r.room_id})
        if not room_ids:
            return {"boards": [], "count": 0}

        room_meta: dict[str, dict] = {}
        for r in slots:
            if not r.room_id:
                continue
            meta = room_meta.setdefault(r.room_id, {"section_ids": set(), "course_codes": set()})
            if r.section_id:
                meta["section_ids"].add(r.section_id)
            if r.course_code:
                meta["course_codes"].add(r.course_code)

        board_rows = await db.execute(
            scope_select(
                select(BoardProfile, Room).outerjoin(Room, BoardProfile.room_id == Room.id),
                BoardProfile,
            ).where(
                BoardProfile.room_id.in_(room_ids),
                BoardProfile.status == "active",
            )
        )
        boards = []
        for bp, room in board_rows.all():
            meta = room_meta.get(bp.room_id, {"section_ids": set(), "course_codes": set()})
            boards.append(
                {
                    "board_id": bp.user_id,
                    "device_name": bp.device_name,
                    "room_id": bp.room_id,
                    "room_number": room.room_number if room else None,
                    "building": room.building if room else None,
                    "floor": room.floor if room else None,
                    "status": bp.status,
                    "section_ids": sorted(meta["section_ids"]),
                    "course_codes": sorted(meta["course_codes"]),
                }
            )

        boards.sort(key=lambda b: ((b.get("building") or ""), (b.get("room_number") or ""), (b.get("device_name") or "")))
        return {"boards": boards, "count": len(boards)}


@router.post("/smartboards/notify")
async def notify_faculty_smartboards(
    request: Request,
    ctx: AuthContext = Depends(authorize()),
):
    """Send a P1-P3 notification to faculty-assigned SmartBoards only. P0/emergency is forbidden."""
    from pydantic import BaseModel, Field
    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.schemas.board_notification_schema import BoardNotificationCreate
    from app.services.board.board_notification_service import BoardNotificationService

    class FacultyNotifyRequest(BaseModel):
        title: str = Field(..., min_length=1, max_length=200)
        body: str = Field(..., min_length=1, max_length=2000)
        priority: str = Field(default="P3")
        target_board_ids: list[str] = Field(..., min_length=1)
        duration_seconds: int | None = Field(default=None, ge=5, le=300)

    try:
        payload = FacultyNotifyRequest.model_validate(await request.json())
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(e)) from e

    priority = (payload.priority or "").upper().strip()
    if priority not in ALLOWED_FACULTY_NOTIFY_PRIORITIES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Faculty can send only P1, P2, or P3 notifications.",
        )

    faculty_id = ctx.user_id
    factory = get_session_factory()
    async with factory() as db:
        allowed = set(await _faculty_allowed_board_ids(db, faculty_id))

    requested = [b for b in payload.target_board_ids if b]
    disallowed = [b for b in requested if b not in allowed]
    if disallowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="One or more target SmartBoards are not assigned to your classes.",
        )

    target_ids = list(dict.fromkeys(requested))
    if not target_ids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No target SmartBoards selected.")

    try:
        from app.core.redis import redis_client

        if redis_client:
            rl_key = f"faculty_notify_rate:{faculty_id}"
            count = await redis_client.incr(rl_key)
            if count == 1:
                await redis_client.expire(rl_key, 60)
            if count > 10:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many notifications. Please wait a minute before sending again.",
                )
    except HTTPException:
        raise
    except Exception as e:
        logger.warning("Faculty notify rate-limit check failed: %s", e)

    results = []
    ws_delivered_count = 0
    for bid in target_ids:
        notif = BoardNotificationCreate(
            smart_board_id=bid,
            title=payload.title.strip(),
            body=payload.body.strip(),
            type=PRIORITY_TYPE[priority],
            priority=priority,
            display_mode=PRIORITY_DISPLAY_MODE[priority],
            duration_seconds=payload.duration_seconds,
            requires_acknowledgement=False,
        )
        result = await BoardNotificationService.send_notification(notif)
        results.append(result)
        if result.get("ws_delivered"):
            ws_delivered_count += 1

    logger.info(
        "Faculty smartboard notify: faculty=%s priority=%s targets=%s sent=%s ws=%s",
        faculty_id,
        priority,
        len(target_ids),
        len(results),
        ws_delivered_count,
    )

    return {
        "success": True,
        "targeted_count": len(target_ids),
        "sent_count": len(results),
        "ws_delivered_count": ws_delivered_count,
        "rest_fallback_count": len(results) - ws_delivered_count,
        "results": results,
    }


@router.get("/live_status/{session_id}", response_model=LiveStatusResponse)
async def get_live_status(
    session_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    """
    Get live attendance status for active session with individual student statuses.
    Used by the faculty mobile app's AttendanceGridScreen for REST-based polling.
    """
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.core.database import get_session_factory
    from app.models.attendance_session import AttendanceRecord
    from app.models.user import User

    session = await session_engine.get_session(session_id)
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Session not found",
        )

    factory = get_session_factory()
    async with factory() as db:
        result = await db.execute(
            scope_select(select(AttendanceRecord), AttendanceRecord)
            .options(selectinload(AttendanceRecord.student))
            .where(AttendanceRecord.session_id == session_id)
        )
        records = result.scalars().all()

    present_students = []
    absent_students = []
    for r in records:
        student_name = r.student.name if r.student else r.student_id
        entry = StudentAttendanceStatus(
            student_id=r.student_id,
            name=student_name,
            status=r.status,
            confidence_score=r.confidence_score,
            submitted_at=r.scanned_at,
        )
        if r.status == "present":
            present_students.append(entry)
        else:
            absent_students.append(entry)

    total = len(records)
    present_count = len(present_students)

    return LiveStatusResponse(
        session_id=session_id,
        status=session.status if session else "unknown",
        stats=AttendanceStats(
            total_students=total,
            present_count=present_count,
            pending_count=0,
            failed_count=0,
            present_percentage=(present_count / total * 100) if total > 0 else 0.0,
        ),
        students=present_students + absent_students,
    )


@router.post("/attendance/correction", response_model=CorrectionResponse)
async def correction_attendance(
    correction: CorrectionRequest,
    ctx: AuthContext = Depends(authorize()),
):
    """
    Retrospective attendance correction for exceptional cases.

    This is NOT a real-time operation. Use it when:
      - Student arrived late and missed the QR window
      - System/network error prevented a scan during class
      - Past session fix (yesterday's or earlier class where faculty
        has 100% certainty the student attended)
      - Any other exceptional scenario where real-time WS marking
        is not possible

    Security:
      - Faculty must own the session (or be admin)
      - Prevents duplicate marking (409 if already present)
      - Full audit trail in faculty_correction_audit collection
      - Reason field is required for audit accountability
      - trust_score=90 (lower than real-time QR=100 or live tap=100)
    """
    from app.services.attendance.faculty_manual_service import FacultyManualAttendanceService

    service = FacultyManualAttendanceService()
    result = await service.mark_correction(
        session_id=correction.session_id,
        student_id=correction.student_id,
        faculty_id=ctx.user_id,
        faculty_email=ctx.email,
        reason=correction.reason.value,
        notes=correction.notes,
    )

    from datetime import UTC, datetime

    now = datetime.now(UTC)
    state_version = 0
    try:
        session_obj = await session_engine.get_session(correction.session_id)
        if session_obj:
            state_version = getattr(session_obj, "version", 0)
    except Exception as e:
        logger.warning("correction_attendance session version lookup failed: %s", e)

    return {
        "session_id": correction.session_id,
        "state": "ACTIVE",
        "version": state_version,
        "server_time": now.isoformat(),
        "attendance_id": result["id"],
        "student_id": correction.student_id,
        "reason": correction.reason.value,
    }


@router.get("/sync", response_model=FacultyHydrateResponse)
async def sync_faculty_data(
    ctx: AuthContext = Depends(authorize()),
):
    """
    Faculty device hydration endpoint (PostgreSQL + Redis).

    Returns profile, cohorts, weekly schedule grouped by day, and student
    rosters per cohort. Client uses manifest_hash for cache-first behavior.

    First call (fresh install / reinstall): always returns full payload.
    Subsequent calls: compare manifest_hash client-side; if unchanged skip persist.
    """
    data = await FacultyHydrationService.get_hydration_data(ctx.user_id)
    if "error" in data:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=data["error"])
    return data


# ═══════════════════════════════════════════════════════════════════════
# FACULTY SELF-SERVICE: RESOURCES
# ═══════════════════════════════════════════════════════════════════════


@router.get("/resources", response_model=list[dict])
async def faculty_list_resources(
    scope: str = "faculty_private",
    subject_code: str | None = None,
    ctx: AuthContext = Depends(authorize()),
):
    from app.services.resource_service import list_faculty_resources

    return await list_faculty_resources(
        faculty_id=ctx.user_id,
        scope=scope,
        subject_code=subject_code,
        permissions=frozenset(ctx.permissions),
    )


@router.get("/college-resources", response_model=list[dict])
async def faculty_list_college_resources(
    subject_code: str | None = None,
    ctx: AuthContext = Depends(authorize()),
):
    from app.services.resource_service import list_college_resources

    return await list_college_resources(
        institution_id=ctx.institution_id or "",
        faculty_id=ctx.user_id,
        subject_code=subject_code,
        permissions=frozenset(ctx.permissions),
    )


@router.post("/resources/upload")
async def faculty_upload_resource(
    file: UploadFile = File(...),
    scope: str = "college_shared",
    allowed_sections: str | None = None,
    subject_code: str | None = Form(None),
    ctx: AuthContext = Depends(authorize()),
):
    from app.services.resource_service import upload_resource

    file_data = await file.read()
    if not file_data:
        raise HTTPException(status_code=400, detail="Empty file")
    if len(file_data) > 50 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File too large. Maximum 50MB allowed.")

    sections = None
    if allowed_sections:
        sections = [s.strip() for s in allowed_sections.split(",") if s.strip()]

    result = await upload_resource(
        institution_id=ctx.institution_id or "",
        faculty_id=ctx.user_id,
        file_data=file_data,
        file_name=file.filename or "unnamed",
        mime_type=file.content_type or "application/octet-stream",
        scope=scope,
        allowed_sections=sections,
        subject_code=subject_code,
        permissions=frozenset(ctx.permissions),
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "Upload failed"))
    return result


@router.get("/resources/{resource_id}/presigned-url")
async def faculty_resource_presigned_url(
    resource_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    from app.services.resource_service import get_presigned_url_for_resource

    result = await get_presigned_url_for_resource(
        resource_id=resource_id,
        faculty_id=ctx.user_id,
    )
    if not result.get("success"):
        raise HTTPException(
            status_code=403 if result.get("error") == "ACCESS_DENIED" else 404,
            detail=result.get("error"),
        )
    return result


@router.delete("/resources/{resource_id}")
async def faculty_delete_resource(
    resource_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    from app.services.resource_service import deactivate_resource

    result = await deactivate_resource(
        resource_id=resource_id,
        faculty_id=ctx.user_id,
        permissions=frozenset(ctx.permissions),
        actor_id=ctx.user_id,
    )
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error"))
    return result


@router.patch("/resources/{resource_id}/board-visibility")
async def faculty_set_board_visibility(
    resource_id: str,
    body: dict,
    ctx: AuthContext = Depends(authorize()),
):
    enabled = body.get("enabled")
    if not isinstance(enabled, bool):
        raise HTTPException(status_code=400, detail="enabled must be a boolean")
    from app.services.resource_service import set_board_visibility

    result = await set_board_visibility(
        resource_id=resource_id,
        actor_id=ctx.user_id,
        permissions=frozenset(ctx.permissions),
        enabled=enabled,
    )
    if not result.get("success"):
        raise HTTPException(status_code=403, detail=result.get("error"))
    return result


@router.post("/resources/{resource_id}/push-to-session")
async def faculty_push_to_session(
    resource_id: str,
    body: dict,
    ctx: AuthContext = Depends(authorize()),
):
    session_id = body.get("session_id")
    if not session_id:
        raise HTTPException(status_code=400, detail="session_id required")
    from app.services.resource_service import push_resource_to_session

    result = await push_resource_to_session(
        resource_id=resource_id,
        session_id=session_id,
        faculty_id=ctx.user_id,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error"))
    return result


@router.post("/resources/{resource_id}/push-to-section")
async def faculty_push_to_section(
    resource_id: str,
    body: dict,
    ctx: AuthContext = Depends(authorize()),
):
    section_id = body.get("section_id")
    if not section_id:
        raise HTTPException(status_code=400, detail="section_id required")
    from app.services.resource_service import push_resource_to_section

    result = await push_resource_to_section(
        resource_id=resource_id,
        section_id=section_id,
        faculty_id=ctx.user_id,
    )
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error"))
    return result


@router.post("/resources/{resource_id}/push-to-smartboard")
async def faculty_push_to_smartboard(
    resource_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    """Push resource to the SmartBoard in the faculty's current timetable room."""
    from app.services.resource_service import push_resource_to_current_smartboard

    result = await push_resource_to_current_smartboard(
        resource_id=resource_id,
        faculty_id=ctx.user_id,
    )
    if not result.get("success"):
        error = result.get("error", "Push failed")
        if "ACCESS_DENIED" in error:
            raise HTTPException(status_code=403, detail=error)
        if "NO_ACTIVE_ROOM" in error or "NO_BOARD_IN_ROOM" in error:
            raise HTTPException(status_code=404, detail=error)
        raise HTTPException(status_code=400, detail=error)
    return result


# ═══════════════════════════════════════════════════════════════════════
# FACULTY SELF-SERVICE: TIMETABLE
# ═══════════════════════════════════════════════════════════════════════


@router.get("/timetable")
async def faculty_timetable(
    week_start: str | None = None,
    ctx: AuthContext = Depends(authorize()),
):
    from datetime import date, timedelta

    from sqlalchemy import outerjoin, select

    from app.core import time as time_mod
    from app.core.database import get_session_factory
    from app.models.department import Course
    from app.models.enrollment import TimetableSlot

    if week_start:
        try:
            start = date.fromisoformat(week_start)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date format, use YYYY-MM-DD")
    else:
        today = time_mod.today()
        start = today - timedelta(days=today.weekday())

    end = start + timedelta(days=6)
    day_numbers = []
    d = start
    while d <= end:
        day_numbers.append(d.isoweekday())
        d += timedelta(days=1)

        factory = get_session_factory()
        async with factory() as session:
            from app.models.slot_definition import SlotDefinition

            stmt = (
                scope_select(select(
                    TimetableSlot,
                    Course.name,
                    SlotDefinition.period_number,
                    SlotDefinition.period_name,
                ), TimetableSlot)
                .outerjoin(Course, TimetableSlot.course_code == Course.code)
                .outerjoin(SlotDefinition, TimetableSlot.slot_definition_id == SlotDefinition.id)
                .where(
                    TimetableSlot.faculty_id == ctx.user_id,
                    TimetableSlot.day_of_week.in_(day_numbers),
                )
                .order_by(TimetableSlot.day_of_week, TimetableSlot.start_time)
            )

            result = await session.execute(stmt)
            rows = result.all()

    return [
        {
            "id": s.id,
            "course_code": s.course_code,
            "subject_name": course_name or s.course_code,
            "section_id": s.section_id,
            "room_id": s.room_id,
            "slot_definition_id": s.slot_definition_id,
            "period_number": period_number,
            "period_name": period_name,
            "day_of_week": s.day_of_week,
            "start_time": s.start_time.isoformat() if s.start_time else None,
            "end_time": s.end_time.isoformat() if s.end_time else None,
            "slot_type": s.slot_type,
        }
        for s, course_name, period_number, period_name in rows
    ]


@router.get("/attendance-summary/{session_id}")
async def faculty_attendance_summary(
    session_id: str,
    ctx: AuthContext = Depends(authorize()),
):
    from sqlalchemy import func, select

    from app.core.database import get_session_factory
    from app.models.attendance_session import AttendanceRecord, AttendanceSession

    factory = get_session_factory()
    async with factory() as session:
        s_result = await session.execute(
            scope_select(select(AttendanceSession), AttendanceSession).where(AttendanceSession.id == session_id)
        )
        attn_session = s_result.scalar_one_or_none()
        if not attn_session:
            raise HTTPException(status_code=404, detail="Session not found")
        if attn_session.faculty_id != ctx.user_id:
            role = ctx.role
            if role not in ("admin", "super_admin"):
                raise HTTPException(status_code=403, detail="Not your session")

        records = await session.execute(
            scope_select(select(
                AttendanceRecord.student_id,
                AttendanceRecord.status,
                AttendanceRecord.scanned_at,
                User.name.label("student_name"),
                StudentProfile.roll_number,
            ), AttendanceRecord)
            .outerjoin(User, AttendanceRecord.student_id == User.id)
            .outerjoin(StudentProfile, StudentProfile.user_id == AttendanceRecord.student_id)
            .where(
                AttendanceRecord.session_id == session_id,
            )
            .order_by(AttendanceRecord.student_id)
        )
        rows = records.all()

    present_n = sum(1 for r in rows if r.status == "present")
    return {
        "session_id": session_id,
        "course_code": attn_session.course_code,
        "section_id": attn_session.section_id,
        "total_students": len(rows),
        "total": len(rows),
        "present": present_n,
        "present_count": present_n,
        "absent": len(rows) - present_n,
        "absent_count": len(rows) - present_n,
        # `students` carries display info; `records` kept for backwards compatibility
        "students": [
            {
                "student_id": r.student_id,
                "name": r.student_name,
                "roll_number": r.roll_number,
                "status": r.status,
            }
            for r in rows
        ],
        "records": [
            {
                "student_id": r.student_id,
                "status": r.status,
                "scanned_at": r.scanned_at.isoformat() if r.scanned_at else None,
            }
            for r in rows
        ],
    }


@router.get("/sessions/history")
async def faculty_session_history(
    limit: int = 50,
    offset: int = 0,
    ctx: AuthContext = Depends(authorize()),
):
    from sqlalchemy import case, func, select

    from app.core.database import get_session_factory
    from app.models.attendance_session import AttendanceRecord, AttendanceSession

    factory = get_session_factory()
    async with factory() as session:
        count_stmt = select(func.count(AttendanceSession.id)).where(
            AttendanceSession.faculty_id == ctx.user_id,
        )
        total = (await session.execute(count_stmt)).scalar() or 0

        # Per-session attendance counts computed in one grouped subquery
        counts_sq = (
            scope_select(select(
                AttendanceRecord.session_id,
                func.count().label("total_count"),
                func.sum(case((AttendanceRecord.status == "present", 1), else_=0)).label(
                    "present_count"
                ),
            ), AttendanceRecord)
            .group_by(AttendanceRecord.session_id)
            .subquery()
        )

        stmt = (
            scope_select(select(AttendanceSession, counts_sq.c.total_count, counts_sq.c.present_count), AttendanceSession)
            .outerjoin(counts_sq, AttendanceSession.id == counts_sq.c.session_id)
            .where(AttendanceSession.faculty_id == ctx.user_id)
            .order_by(AttendanceSession.created_at.desc())
            .offset(offset)
            .limit(limit)
        )

        result = await session.execute(stmt)
        rows = result.all()

    return {
        "total": total,
        "sessions": [
            {
                "id": s.id,
                "course_code": s.course_code,
                "section_id": s.section_id,
                "status": s.status,
                "session_type": s.session_type,
                "room_id": s.room_id,
                "started_at": s.started_at.isoformat() if s.started_at else None,
                "ended_at": s.ended_at.isoformat() if s.ended_at else None,
                "created_at": s.created_at.isoformat() if s.created_at else None,
                "total_count": row_total or 0,
                "present_count": row_present or 0,
            }
            for s, row_total, row_present in rows
        ],
    }


@router.post("/attendance/notify-students")
async def notify_students_after_attendance(
    request: Request,
    ctx: AuthContext = Depends(authorize()),
):
    """Call after marking attendance to push updated percentages to students."""
    from app.services.common.cache_invalidator import invalidate_attendance_students

    try:
        body = await request.json()
        course_code = body.get("course_code") or body.get("subject_code")
        section_id = body.get("section_id")

        if not course_code or not section_id:
            raise HTTPException(status_code=400, detail="course_code and section_id required")

        import asyncio

        asyncio.create_task(invalidate_attendance_students(course_code, section_id))

        return {"success": True, "message": "Attendance cache invalidation triggered."}
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to trigger attendance invalidation: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="Failed to trigger invalidation.")


@router.post("/attendance/mark", response_model=BatchAttendanceResponse)
async def mark_batch_attendance(
    request: BatchAttendanceRequest,
    ctx: AuthContext = Depends(authorize()),
):
    """
    Batch attendance marking from mobile app.

    Faculty marks students present/absent/late/leave from the Mark Attendance screen.
    Creates a session if needed, then writes attendance records in bulk.
    """
    from app.core.database import get_session_factory
    from app.models.attendance_session import AttendanceSession as AttendanceSessionModel
    from app.repositories.attendance_repository import AttendanceRepository

    repo = AttendanceRepository()
    marked = 0
    skipped = 0
    errors = []

    session_id = request.session_id

    factory = get_session_factory()
    async with factory() as db_session:
        existing = await db_session.get(AttendanceSessionModel, session_id)
        if not existing:
            new_session = AttendanceSessionModel(
                id=session_id,
                section_id=request.section_id,
                course_code=request.course_code,
                faculty_id=ctx.user_id,
                status="CLOSED",
                session_type="manual",
                started_at=datetime.now(UTC),
                ended_at=datetime.now(UTC),
            )
            db_session.add(new_session)
            await db_session.commit()

    for record in request.records:
        try:
            existing_att = await repo.get_student_attendance_for_session(
                record.student_id, session_id
            )
            if existing_att:
                skipped += 1
                continue

            await repo.create_attendance_record_pg(
                session_id=session_id,
                student_id=record.student_id,
                status=record.status,
                confidence_score=1.0,
                device_id=f"FACULTY_MANUAL_{ctx.user_id}",
            )
            marked += 1
        except Exception as e:
            errors.append({"student_id": record.student_id, "error": str(e)[:200]})

    try:
        import asyncio

        from app.services.common.cache_invalidator import invalidate_attendance_students

        asyncio.create_task(invalidate_attendance_students(request.course_code, request.section_id))
    except Exception:
        pass

    return BatchAttendanceResponse(
        success=True,
        session_id=session_id,
        marked_count=marked,
        skipped_count=skipped,
        errors=errors,
    )
