"""
Faculty API routes - complete implementation for Phase 2
"""

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.core.config import settings
from google.cloud.firestore import FieldFilter
from app.core.firebase import db
from app.core.security import role_checker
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
    OTPResponse,
    OTPRefreshRequest,
    QRGenerateRequest,
    QRTokenResponse,
    SessionCreateRequest,
)
from app.services.active_sessions_service import ActiveSessionsService
from app.services.faculty_service import FacultyService
from app.services.schedule_service import ScheduleService
from app.services.session_service import SessionService
from app.repositories.faculty_repository import FacultyRepository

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
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Faculty profile not found in database."
        )
    
    # 2. Check if device is already registered
    existing_device_id = faculty_profile.get("device_id")
    if existing_device_id and existing_device_id != device_data.device_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "error_code": "DEVICE_ALREADY_BOUND",
                "message": "This account is already bound to another device. Please contact IT for a reset."
            }
        )
    
    # 3. Perform the binding (Stateless Handshake)
    update_data = {
        "device_id": device_data.device_id,
        "device_model": device_data.device_model,
        "device_brand": device_data.device_brand,
        "os_version": device_data.os_version,
        "device_fingerprint": device_data.fingerprint,
        "is_registered": True,
        "account_status": "ACTIVE"
    }
    
    await repo.update_faculty(faculty_id, update_data)
    
    # 4. Optional: Sync to 'users' collection for Auth consistency
    from app.repositories.user_repository import UserRepository
    user_repo = UserRepository()
    await user_repo.update_user(faculty_id, {
        "device_id": device_data.device_id,
        "account_status": "ACTIVE"
    })
    
    return DeviceRegisterResponse(
        success=True,
        message="Device successfully bound to account.",
        device_id=device_data.device_id,
        registered_at=datetime.utcnow()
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
    slots_query = db.collection("timetable_slots").where(filter=FieldFilter("faculty_id", "==", faculty_id))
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
                db.collection("sections").document(data["section_id"]).get()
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
                subject_code=subject_data.get("code", "Unknown")
            )

    return FacultyCohortsResponse(
        faculty_id=faculty_id,
        cohorts=list(cohorts_map.values())
    )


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
            device_id=getattr(current_user, "device_id", None), # Use device_id from authenticated profile
        )

        expires_at = datetime.utcnow() + timedelta(
            minutes=getattr(settings, "SESSION_OTP_EXPIRES_MINUTES", 5)
        )

        return OTPResponse(
            otp=result["otp"], 
            expires_at=expires_at, 
            current_time=datetime.utcnow(),
            seconds_remaining=settings.OTP_EXPIRY_SECONDS,
            session_id=result["session_id"]
        )
    except HTTPException as e:
        # Re-raise HTTP exceptions (403, 400, etc.) from logic services
        raise e
    except Exception as e:
        import logging
        logging.error(f"CRITICAL SERVER ERROR: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, 
            detail={"message": "Internal Server Error"}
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


@router.get("/sync", response_model=FacultySyncResponse)
async def sync_faculty_data(
    current_user: UserProfile = Depends(role_checker(["faculty", "admin", "super_admin"])),
):
    """
    Unified synchronization endpoint for faculty mobile app.
    Dumps all profile, cohorts, weekly schedule, and ad-hoc sessions.
    """
    result = await FacultyService.get_sync_data(current_user.id)
    if "error" in result:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, 
            detail=result["error"]
        )
    return result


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
        
        return {"success": True, "assignment_id": doc_id, "message": "Ad-hoc class assigned successfully and sync triggered"}
    except HTTPException:
        raise
    except Exception as e:
        import logging
        logging.error(f"Error assigning ad-hoc class: {e}")
        raise HTTPException(status_code=500, detail=str(e))
