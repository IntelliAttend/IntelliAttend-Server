"""
Faculty API routes - complete implementation for Phase 2
"""

import logging
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from google.cloud.firestore import FieldFilter

from app.core.config import settings
from app.core.firebase import db
from app.core.security import role_checker
from app.repositories.faculty_repository import FacultyRepository
from app.schemas.auth_schema import UserProfile
from app.schemas.faculty_manual_schema import (
    FacultyManualMarkRequest,
    FacultyManualMarkResponse,
    OfflineSyncRequest,
    OfflineSyncResponse,
)
from app.schemas.faculty_schema import (
    AdhocAssignmentRequest,
    CorrectionRequest,
    CorrectionResponse,
    DeviceRegisterRequest,
    DeviceRegisterResponse,
    FacultyCohort,
    FacultyCohortsResponse,
    FacultyScheduleResponse,
    FacultySyncResponse,
    LiveStatusResponse,
    OTPRefreshRequest,
    OTPResponse,
    QRGenerateRequest,
    QRTokenResponse,
    SessionCreateRequest,
)
from app.services.active_sessions_service import ActiveSessionsService
from app.services.faculty_service import FacultyService
from app.services.schedule_service import ScheduleService
from app.services.session_service import SessionService

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/register-device", response_model=DeviceRegisterResponse)
async def register_faculty_device(
    device_data: DeviceRegisterRequest,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin", "super_admin"])),
):
    """
    First-time Hardware Handshake.
    Binds a physical device ID to the faculty's account.
    Only the Backend Admin SDK can perform this write.
    """
    faculty_id = current_user.id
    repo = FacultyRepository()

    # 1. Check if faculty exists in the 'faculty' collection
    faculty_profile = await repo.get_by_id(faculty_id)
    if not faculty_profile:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Faculty profile not found in database."
        )

    # 2. Check if device is already registered
    existing_device_id = faculty_profile.get("device_id")
    if existing_device_id and existing_device_id != device_data.device_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error_code": "DEVICE_ALREADY_BOUND",
                "message": "This account is already bound to another device. Please contact IT for a reset.",
            },
        )

    # 3. Perform the binding (Stateless Handshake)
    update_data = {
        "device_id": device_data.device_id,
        "device_model": device_data.device_model,
        "device_brand": device_data.device_brand,
        "os_version": device_data.os_version,
        "device_fingerprint": device_data.fingerprint,
        "is_registered": True,
        "account_status": "ACTIVE",
    }

    await repo.update_faculty(faculty_id, update_data)

    # 4. Optional: Sync to 'users' collection for Auth consistency
    from app.repositories.user_repository import UserRepository

    user_repo = UserRepository()
    await user_repo.update_user(
        faculty_id, {"device_id": device_data.device_id, "account_status": "ACTIVE"}
    )

    return DeviceRegisterResponse(
        success=True,
        message="Device successfully bound to account.",
        device_id=device_data.device_id,
        registered_at=datetime.utcnow(),
    )


@router.get("/schedule", response_model=FacultyScheduleResponse)
async def get_faculty_schedule(
    date: str | None = None,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin", "super_admin"])),
):
    """
    Get faculty schedule for a specific date (defaults to today)
    """
    return await ScheduleService.get_faculty_schedule(current_user.id, date)


@router.get("/cohorts", response_model=FacultyCohortsResponse)
async def get_faculty_cohorts(
    current_user: UserProfile = Depends(role_checker(["faculty", "admin", "super_admin"])),
):
    """
    Get all unique cohorts (Year + Section + Subject) assigned to this faculty
    """
    faculty_id = current_user.id

    from app.services.academic.timetable_assignment_service import TimetableAssignmentService
    
    # Try new schema first
    try:
        new_assignments = await TimetableAssignmentService.get_all_by_faculty(faculty_id)
    except Exception as e:
        import logging
        logging.getLogger(__name__).debug("New schema cohorts query failed: %s", e)
        new_assignments = []
        
    all_slots = []
    if new_assignments:
        all_slots = new_assignments
    elif settings.LEGACY_FALLBACK_ENABLED:
        # Legacy fallback
        slots_query1 = db.collection("timetable_slots").where(
            filter=FieldFilter("faculty_emails", "array_contains", faculty_id)
        )
        slots_query2 = db.collection("timetable_slots").where(
            filter=FieldFilter("faculty_id", "==", faculty_id)
        )
        
        seen_ids = set()
        async for doc in slots_query1.stream():
            if doc.id not in seen_ids:
                all_slots.append(doc.to_dict())
                seen_ids.add(doc.id)
        async for doc in slots_query2.stream():
            if doc.id not in seen_ids:
                all_slots.append(doc.to_dict())
                seen_ids.add(doc.id)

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
                subject_name=subject_data.get("subject_name") or subject_data.get("name", "Unknown"),
                subject_code=subject_data.get("subject_code") or subject_data.get("code", "Unknown"),
            )

    return FacultyCohortsResponse(faculty_id=faculty_id, cohorts=list(cohorts_map.values()))


@router.post("/start_session", response_model=OTPResponse)
async def start_session(
    session_data: SessionCreateRequest,
    request: Request,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin", "super_admin"])),
):
    """Faculty-facing transport for the canonical ignition engine.

    Wire shape stays as the mobile Faculty app expects (`OTPResponse` with the
    OTP visible on-screen). Internally this delegates to
    `IgnitionService.request_ignition` so there is exactly one engine producing
    OTP, session_secret, and Redis state — the SmartBoard's `/session/initiate`
    consumes the same secret.
    """
    if not session_data.slot_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error_code": "MISSING_SLOT_ID",
                "message": "slot_id is required. Start sessions from a scheduled timetable slot.",
            },
        )

    faculty_id = current_user.email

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

    classroom = await get_cached_doc("classrooms", classroom_id)
    if not classroom:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"error_code": "CLASSROOM_NOT_FOUND", "message": f"Classroom {classroom_id} not found."},
        )

    smartboard_id = (
        classroom.get("smartboard_id")
        or (classroom.get("devices") or {}).get("smartboard_id")
        or slot.get("smart_board_id")
    )
    if not smartboard_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "error_code": "BOARD_UNBOUND",
                "message": f"No SmartBoard is bound to classroom {classroom_id}.",
            },
        )

    from app.services.auth.ignition_service import IgnitionService

    result = await IgnitionService.request_ignition(
        smartboard_id=smartboard_id,
        faculty_id=faculty_id,
        classroom_id=classroom_id,
        section_id=section_id,
        subject_id=subject_id,
        slot_id=session_data.slot_id,
    )

    expires_at = result["expires_at"]
    now = datetime.now(UTC)
    seconds_remaining = max(0, int((expires_at - now).total_seconds()))

    # Generate WebSocket JWT for faculty real-time session room
    from app.core.security import create_access_token

    ws_token = create_access_token(
        data={
            "sub": current_user.id,
            "email": current_user.email,
            "role": "faculty",
            "session_id": result["session_id"],
            "type": "faculty_ws_access",
        },
        expires_delta=timedelta(hours=settings.BOARD_TOKEN_EXPIRY_HOURS),
    )

    return OTPResponse(
        otp=result["otp"],
        expires_at=expires_at,
        current_time=now,
        seconds_remaining=seconds_remaining,
        session_id=result["session_id"],
        ws_token=ws_token,
    )


@router.post("/refresh_otp", response_model=OTPResponse)
async def refresh_otp(
    refresh_data: OTPRefreshRequest,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin", "super_admin"])),
):
    """
    Generate a new 30-second OTP for an active session (Body-based for SPEC alignment)
    """
    session_service = SessionService()
    return await session_service.refresh_otp(refresh_data.session_id)


@router.post("/generate_qr", response_model=QRTokenResponse)
async def generate_qr_token(
    qr_request: QRGenerateRequest,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin", "super_admin"])),
):
    """
    Generate dynamic QR token after OTP verification
    """
    # Verify OTP and Link SmartBoard
    session_service = SessionService()
    verification_result = await session_service.verify_otp_and_mark_faculty(qr_request.otp)

    session_id = verification_result["session_id"]

    # Get current active token from ActiveSessionsService
    token_data = await ActiveSessionsService.get_active_session(session_id)

    if not token_data:
        token_data = await ActiveSessionsService.rotate_token(session_id)

    if not token_data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Session not active or failed to generate token",
        )

    expires_ts = token_data.get("currentExpiry", 0)
    expires_at = datetime.fromtimestamp(expires_ts)

    return QRTokenResponse(
        qr_token=token_data.get("currentToken"),
        sequence_number=token_data.get("sequence"),
        expires_at=expires_at,
    )


@router.get("/live_status/{session_id}", response_model=LiveStatusResponse)
async def get_live_status(
    session_id: str,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin", "super_admin"])),
):
    """
    Get live attendance status for active session
    """
    try:
        session_service = SessionService()
        session = await session_service.get_session_details(session_id)

        stats = {
            "total_students": 0,
            "present_count": 0,
            "pending_count": 0,
            "failed_count": 0,
            "present_percentage": 0.0,
        }

        student_statuses = []

        return LiveStatusResponse(
            session_id=session_id,
            status=session.get("status", "unknown"),
            stats=stats,
            students=student_statuses,
        )
    except Exception:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")


@router.post("/manual-mark", response_model=FacultyManualMarkResponse)
async def manual_mark_attendance(
    body: FacultyManualMarkRequest,
    raw_request: Request,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin"])),
):
    """
    [DEPRECATED] Use POST /attendance/correction for exceptional cases.

    Faculty Manual Override — live real-time tap during active class.
    Prefer the WebSocket mark_attendance message for live tapping.

    This endpoint remains for backward compatibility and offline queue sync.
    """
    student_id = body.student_id
    session_id = body.session_id

    from app.services.attendance.faculty_manual_service import FacultyManualAttendanceService
    from app.services.session_service import SessionService

    session_service = SessionService()

    session = await session_service.get_session_details(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")

    if current_user.role != "admin" and session.get("faculty_id") != current_user.email:
        raise HTTPException(status_code=403, detail="You can only mark attendance for your own sessions")

    manual_service = FacultyManualAttendanceService()
    result = await manual_service.mark_manual(
        session_id=session_id,
        student_id=student_id,
        faculty_id=current_user.id,
        faculty_email=current_user.email,
        notes=body.notes,
        ip_address=raw_request.client.host if raw_request.client else None,
        device_info=body.device_info.get("deviceFingerprint") if body.device_info else None,
    )

    return FacultyManualMarkResponse(
        success=True,
        message=f"Student {student_id} marked as present",
        attendance_id=result.get("id"),
    )


@router.post("/attendance/correction", response_model=CorrectionResponse)
async def correction_attendance(
    correction: CorrectionRequest,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin"])),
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
        faculty_id=current_user.id,
        faculty_email=current_user.email,
        reason=correction.reason.value,
        notes=correction.notes,
    )

    return CorrectionResponse(
        success=True,
        attendance_id=result["id"],
        student_id=correction.student_id,
        session_id=correction.session_id,
        reason=correction.reason,
    )


@router.get("/sync", response_model=FacultySyncResponse)
async def sync_faculty_data(
    since: str | None = Query(None, description="Last sync timestamp (ISO format). Returns 304 if no changes."),
    current_user: UserProfile = Depends(role_checker(["faculty", "admin", "super_admin"])),
):
    """
    Unified synchronization endpoint for faculty mobile app.

    First sync: call without `since` → returns full data blob.
    Subsequent syncs: call with `since=<last_updated>` → returns 304 if unchanged,
    or updated data if timetable_views.last_updated is newer.
    """
    if since:
        result = await FacultyService.get_incremental_sync(current_user.id, since)
        if result.get("unchanged"):
            raise HTTPException(status_code=status.HTTP_304_NOT_MODIFIED, detail="No changes since last sync")
    else:
        result = await FacultyService.get_sync_data(current_user.id)

    if "error" in result:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=result["error"])
    return result


@router.post("/attendance/offline-sync", response_model=OfflineSyncResponse)
async def sync_offline_attendance(
    request: OfflineSyncRequest,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin", "super_admin"])),
):
    """
    Accept queued attendance records when faculty comes back online.

    Body: {
        "sync_batch_id": "unique_batch_identifier",  // Required for replay protection
        "sync_timestamp": 1234567890,                 // Required, within 5 min tolerance
        "records": [
            { "student_id": "...", "session_id": "...", "status": "present|absent", "timestamp": "..." }
        ]
    }

    Each record is processed by looking up the session and creating a high-trust
    attendance entry (faculty manually marked it). Records are idempotent —
    re-submitting the same student_id + session_id overwrites the previous entry.

    Security:
        - sync_batch_id must be unique (replay protection via Redis)
        - sync_timestamp must be within 5 minutes of server time
    """
    from app.services.attendance_service import AttendanceService
    from app.core.redis import redis_client

    sync_batch_id = request.sync_batch_id
    sync_timestamp = request.sync_timestamp
    records = request.records

    if not records:
        raise HTTPException(status_code=400, detail="No attendance records provided")

    # ── REPLAY PROTECTION: Validate batch ID uniqueness ──────────────────────
    if redis_client:
        batch_key = f"faculty_sync_batch:{sync_batch_id}"
        existing = await redis_client.get(batch_key)
        if existing:
            raise HTTPException(
                status_code=409,
                detail={
                    "error_code": "REPLAY_DETECTED",
                    "message": "This sync batch has already been processed",
                },
            )

    # ── TIMESTAMP VALIDATION: Within 5 minutes ───────────────────────────────
    import time
    server_time = int(time.time())
    if abs(server_time - sync_timestamp) > 300:
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "SYNC_TIMESTAMP_EXPIRED",
                "message": "Sync timestamp is too old or too far in the future (5 min tolerance)",
            },
        )

    # ── Mark batch as processed (TTL: 24 hours) ──────────────────────────────
    if redis_client:
        await redis_client.set(batch_key, current_user.id, ex=86400)

    attendance_service = AttendanceService()
    results = []
    synced_count = 0

    for record in records:
        student_id = record.student_id
        session_id = record.session_id

        try:
            session_doc = await db.collection("sessions").document(session_id).get()
            if not session_doc.exists:
                results.append({
                    "student_id": student_id,
                    "session_id": session_id,
                    "success": False,
                    "error": "Session not found"
                })
                continue

            session_data = session_doc.to_dict() or {}
            session_data["id"] = session_id

            if current_user.role != "admin" and session_data.get("faculty_id") != current_user.email:
                results.append({
                    "student_id": student_id,
                    "session_id": session_id,
                    "success": False,
                    "error": "Not your session"
                })
                continue

            trust_result = {
                "status": "ACCEPT",
                "score": 100.0,
                "flags": ["MANUAL_OVERRIDE", "OFFLINE_SYNC", f"BY_{current_user.id}"],
                "trust_qr_score": 100.0,
                "location_validation_valid": True,
            }

            result = await attendance_service.record_attendance(
                student_id=student_id,
                session=session_data,
                trust_result=trust_result,
                device_fid="FACULTY_OFFLINE_SYNC",
                is_offline=True,
            )

            results.append({
                "student_id": student_id,
                "session_id": session_id,
                "success": True,
                "attendance_id": result.get("id"),
            })
            synced_count += 1
        except Exception as e:
            logger.error(f"Failed to sync attendance for {student_id}/{session_id}: {e}")
            results.append({
                "student_id": student_id,
                "session_id": session_id,
                "success": False,
                "error": str(e)
            })

    return OfflineSyncResponse(
        success=True,
        synced_count=synced_count,
        results=results,
    )


@router.post("/sessions/{session_id}/reconcile")
async def reconcile_session_count(
    session_id: str,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin", "super_admin"])),
):
    """
    Self-healing counter: Re-count actual PRESENT records from the attendance
    sub-collection and correct present_count in ActiveSessions if it drifted.

    This is idempotent and safe to call multiple times. It does NOT change
    individual attendance records — only the aggregate counter.
    """
    session_doc = await db.collection("sessions").document(session_id).get()
    if not session_doc.exists:
        raise HTTPException(status_code=404, detail="Session not found")

    session_data = session_doc.to_dict() or {}
    if current_user.role != "admin" and session_data.get("faculty_id") != current_user.email:
        raise HTTPException(status_code=403, detail="Not your session")

    attendance_query = (
        db.collection("student_attendance")
        .where(filter=FieldFilter("session_id", "==", session_id))
        .where(filter=FieldFilter("status", "==", "present"))
        .count()
    )
    count_res = await attendance_query.get()
    actual_count = count_res[0].value

    stored_count = session_data.get("present_count", 0)

    if actual_count != stored_count:
        await db.collection("sessions").document(session_id).update({
            "present_count": actual_count,
            "present_count_reconciled_at": datetime.now(UTC),
        })
        logger.info(
            "Reconciled session %s: present_count %d -> %d",
            session_id, stored_count, actual_count,
        )

    return {
        "success": True,
        "session_id": session_id,
        "stored_count": stored_count,
        "actual_count": actual_count,
        "corrected": actual_count != stored_count,
    }


@router.post("/sessions/{session_id}/unlock-device")
async def unlock_student_device(
    session_id: str,
    student_id: str,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin", "super_admin"])),
):
    """
    Clear Redis device locks for a specific student + session pair.

    Use case: genuine phone swap or app reinstall where the device fingerprint
    changed mid-session. Faculty can unlock the student so they can re-scan.

    This does NOT remove attendance records — only the anti-proxy Redis locks.
    """
    session_doc = await db.collection("sessions").document(session_id).get()
    if not session_doc.exists:
        raise HTTPException(status_code=404, detail="Session not found")

    session_data = session_doc.to_dict() or {}
    if current_user.role != "admin" and session_data.get("faculty_id") != current_user.email:
        raise HTTPException(status_code=403, detail="Not your session")

    from app.core import redis as redis_core

    if redis_core.redis_client:
        student_lock = f"attendance:student_lock:{session_id}:{student_id}"
        device_fingerprint = await redis_core.redis_client.get(student_lock)

        await redis_core.redis_client.delete(student_lock)

        if device_fingerprint:
            device_lock = f"attendance:device_lock:{session_id}:{device_fingerprint}"
            await redis_core.redis_client.delete(device_lock)

        logger.info(
            "Device unlock: student=%s session=%s (was bound to %s)",
            student_id, session_id, device_fingerprint or "unknown",
        )

    return {
        "success": True,
        "message": f"Device lock cleared for {student_id}",
    }


@router.post("/adhoc/assign", status_code=status.HTTP_201_CREATED)
async def assign_adhoc_class(
    assignment: AdhocAssignmentRequest,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """
    Admin endpoint to assign an 'unexpected' or ad-hoc class to a faculty.
    """
    try:
        from app.repositories.adhoc_session_repository import AdhocSessionRepository

        repo = AdhocSessionRepository()

        # Verify faculty exists
        faculty_ref = db.collection("faculty").document(assignment.faculty_id)
        if not (await faculty_ref.get()).exists:
            # Fallback check in users
            user_ref = db.collection("users").document(assignment.faculty_id)
            if not (await user_ref.get()).exists:
                raise HTTPException(status_code=404, detail="Faculty not found")

        # Create adhoc assignment
        data = assignment.model_dump()
        doc_id = await repo.create(data)

        # Trigger real-time synchronization (Silent Sync)
        try:
            from app.services.faculty_service import FacultyService

            await FacultyService.invalidate_cache(assignment.faculty_id)
        except Exception as e:
            logging.warning(f"Failed to trigger silent sync for {assignment.faculty_id}: {e}")

        return {
            "success": True,
            "assignment_id": doc_id,
            "message": "Ad-hoc class assigned successfully and sync triggered",
        }
    except HTTPException:
        raise
    except Exception as e:
        import logging

        logging.error(f"Error assigning ad-hoc class: {e}")
        raise HTTPException(status_code=500, detail=str(e))
