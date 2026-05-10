"""
Faculty API routes - complete implementation for Phase 2
"""

import logging
from datetime import datetime, timedelta, UTC

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from google.cloud.firestore import FieldFilter

logger = logging.getLogger(__name__)

from app.core.config import settings
from app.core.firebase import db
from app.core.security import role_checker
from app.repositories.faculty_repository import FacultyRepository
from app.schemas.auth_schema import UserProfile
from app.schemas.faculty_schema import (
    AdhocAssignmentRequest,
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

    # Query all slots for this faculty across all days
    slots_query = db.collection("timetable_slots").where(
        filter=FieldFilter("faculty_id", "==", faculty_id)
    )
    slots_stream = slots_query.stream()

    cohorts_map = {}

    async for doc in slots_stream:
        data = doc.to_dict()
        # Create a unique key for the cohort
        key = f"{data['section_id']}_{data['subject_id']}"

        if key not in cohorts_map:
            # Fetch names in parallel for efficiency
            import asyncio

            details_tasks = [
                db.collection("subjects").document(data["subject_id"]).get(),
                db.collection("sections").document(data["section_id"]).get(),
            ]
            details_results = await asyncio.gather(*details_tasks)

            subject_data = details_results[0].to_dict() if details_results[0].exists else {}
            section_data = details_results[1].to_dict() if details_results[1].exists else {}

            cohorts_map[key] = FacultyCohort(
                year=section_data.get("year", 0),
                section_id=data["section_id"],
                section_name=section_data.get("section_name", "Unknown"),
                subject_id=data["subject_id"],
                subject_name=subject_data.get("name", "Unknown"),
                subject_code=subject_data.get("code", "Unknown"),
            )

    return FacultyCohortsResponse(faculty_id=faculty_id, cohorts=list(cohorts_map.values()))


@router.post("/start_session", response_model=OTPResponse)
async def start_session(
    session_data: SessionCreateRequest,
    request: Request,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin", "super_admin"])),
):
    """
    Start new attendance session and generate OTP.
    Supports either explicit slot_id (from schedule) or legacy class_id.
    """
    faculty_id = current_user.email  # [CRITICAL] Align with ScheduleService & FacultyRepository IDs
    try:
        session_service = SessionService()
        result = await session_service.create_session(
            faculty_id=faculty_id,
            course_id=session_data.class_id,
            slot_id=session_data.slot_id,
            device_id=getattr(
                current_user, "device_id", None
            ),  # Use device_id from authenticated profile
        )

        expires_at = datetime.utcnow() + timedelta(
            minutes=getattr(settings, "SESSION_OTP_EXPIRES_MINUTES", 5)
        )

        return OTPResponse(
            otp=result["otp"],
            expires_at=expires_at,
            current_time=datetime.utcnow(),
            seconds_remaining=settings.OTP_EXPIRY_SECONDS,
            session_id=result["session_id"],
        )
    except HTTPException as e:
        # Re-raise HTTP exceptions (403, 400, etc.) from logic services
        raise e
    except Exception as e:
        import logging

        logging.error(f"CRITICAL SERVER ERROR: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"message": "Internal Server Error"},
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

    # With TOTP, the SmartBoard generates QR codes locally using:
    #   HMAC-SHA256(session_secret, floor(now / 5000))
    # No server-side token needed. Return the session_id and secret for
    # the faculty app to verify the board is connected.
    session_data = await ActiveSessionsService.get_active_session(session_id)
    if not session_data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Session not active",
        )

    expires_at = datetime.now(UTC) + timedelta(seconds=30)

    return QRTokenResponse(
        qr_token=session_id,
        sequence_number=0,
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


@router.post("/manual-mark")
async def manual_mark_attendance(
    request: dict,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin"])),
):
    """
    Faculty Manual Override.
    Allows faculty to mark a student as present manually.
    Bypasses QR and GPS trust checks but logs the action.
    """
    student_id = request.get("student_id")
    session_id = request.get("session_id")
    
    if not student_id or not session_id:
        raise HTTPException(status_code=400, detail="student_id and session_id are required")

    from app.services.attendance_service import AttendanceService
    from app.services.session_service import SessionService
    
    session_service = SessionService()
    attendance_service = AttendanceService()
    
    # 1. Verify session exists and belongs to this faculty (or is admin)
    session = await session_service.get_session_details(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
        
    if current_user.role != "admin" and session.get("faculty_id") != current_user.email:
        raise HTTPException(status_code=403, detail="You can only mark attendance for your own sessions")

    # 2. Check for duplicates
    await attendance_service.check_for_duplicates(student_id, session_id)

    # 3. Create a high-trust manual override record
    trust_result = {
        "status": "ACCEPT",
        "score": 100.0,
        "flags": ["MANUAL_OVERRIDE", f"BY_{current_user.id}"],
        "trust_qr_score": 100.0,
        "location_validation_valid": True,
    }

    result = await attendance_service.record_attendance(
        student_id=student_id,
        session=session,
        trust_result=trust_result,
        device_fid=request.get("device_info", {}).get("deviceFingerprint", "FACULTY_MANUAL"),
        is_offline=False,
    )

    return {"success": True, "message": f"Student {student_id} marked as present", "data": result}


@router.get("/sync")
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


@router.post("/attendance/offline-sync")
async def sync_offline_attendance(
    request: dict,
    current_user: UserProfile = Depends(role_checker(["faculty", "admin", "super_admin"])),
):
    """
    Accept queued attendance records when faculty comes back online.
    
    Body: { "records": [
        { "student_id": "...", "session_id": "...", "status": "present|absent", "timestamp": "..." }
    ]}
    
    Each record is processed by looking up the session and creating a high-trust
    attendance entry (faculty manually marked it). Records are idempotent —
    re-submitting the same student_id + session_id overwrites the previous entry.
    """
    from app.services.attendance_service import AttendanceService

    records = request.get("records", [])
    if not records:
        raise HTTPException(status_code=400, detail="No attendance records provided")

    attendance_service = AttendanceService()
    results = []
    synced_count = 0

    for record in records:
        student_id = record.get("student_id")
        session_id = record.get("session_id")
        status = record.get("status", "present")

        if not student_id or not session_id:
            results.append({
                "student_id": student_id or "unknown",
                "session_id": session_id or "unknown",
                "success": False,
                "error": "student_id and session_id are required"
            })
            continue

        try:
            # 1. Verify session exists and belongs to this faculty
            session_doc = await db.collection("ActiveSessions").document(session_id).get()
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

            # Verify faculty owns this session
            if current_user.role != "admin" and session_data.get("faculty_id") != current_user.email:
                results.append({
                    "student_id": student_id,
                    "session_id": session_id,
                    "success": False,
                    "error": "Not your session"
                })
                continue

            # 2. Create high-trust record (faculty manually marked)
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

    return {
        "success": True,
        "synced": synced_count,
        "total": len(records),
        "failed": len(records) - synced_count,
        "results": results
    }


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
    # 1. Verify session exists and belongs to this faculty (or admin)
    session_doc = await db.collection("ActiveSessions").document(session_id).get()
    if not session_doc.exists:
        raise HTTPException(status_code=404, detail="Session not found")

    session_data = session_doc.to_dict() or {}
    if current_user.role != "admin" and session_data.get("faculty_id") != current_user.email:
        raise HTTPException(status_code=403, detail="Not your session")

    # 2. Count actual PRESENT records in the Attendance sub-collection
    attendance_ref = (
        db.collection("ActiveSessions")
        .document(session_id)
        .collection("Attendance")
    )
    actual_count = 0
    async for doc in attendance_ref.where(filter=FieldFilter("status", "==", "PRESENT")).stream():
        actual_count += 1

    # 3. Compare with stored present_count
    stored_count = session_data.get("present_count", 0)

    if actual_count != stored_count:
        # 4. Correct the counter
        await db.collection("ActiveSessions").document(session_id).update({
            "present_count": actual_count,
            "present_count_reconciled_at": datetime.now(UTC),
        })
        logger.info(
            "🔧 Reconciled session %s: present_count %d → %d",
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
    # 1. Verify session exists and belongs to this faculty
    session_doc = await db.collection("ActiveSessions").document(session_id).get()
    if not session_doc.exists:
        raise HTTPException(status_code=404, detail="Session not found")

    session_data = session_doc.to_dict() or {}
    if current_user.role != "admin" and session_data.get("faculty_id") != current_user.email:
        raise HTTPException(status_code=403, detail="Not your session")

    # 2. Clear both lock keys
    from app.core import redis as redis_core

    if redis_core.redis_client:
        student_lock = f"attendance:student_lock:{session_id}:{student_id}"
        device_fingerprint = await redis_core.redis_client.get(student_lock)

        await redis_core.redis_client.delete(student_lock)

        if device_fingerprint:
            device_lock = f"attendance:device_lock:{session_id}:{device_fingerprint}"
            await redis_core.redis_client.delete(device_lock)

        logger.info(
            "🔓 Device unlock: student=%s session=%s (was bound to %s)",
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
        faculty_ref = db.collection("faculties").document(assignment.faculty_id)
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
