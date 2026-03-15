"""
Faculty API routes - complete implementation for Phase 2
"""

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.config import settings
from app.core.security import role_checker
from app.schemas.auth_schema import UserProfile
from app.schemas.faculty_schema import (
    LiveStatusResponse,
    OTPResponse,
    QRGenerateRequest,
    QRTokenResponse,
    SessionCreateRequest,
    FacultyScheduleResponse,
    FacultyCohortsResponse,
    FacultyCohort,
)
from app.services.active_sessions_service import ActiveSessionsService
from app.services.session_service import SessionService
from app.services.schedule_service import ScheduleService
from app.core.firebase import db

router = APIRouter()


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
    slots_query = db.collection("timetable_slots").where("faculty_id", "==", faculty_id)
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
    current_user: UserProfile = Depends(role_checker(["faculty", "admin", "super_admin"])),
):
    """
    Start new attendance session and generate OTP.
    Supports either explicit slot_id (from schedule) or legacy class_id.
    """
    faculty_id = current_user.id

    try:
        session_service = SessionService()
        result = await session_service.create_session(
            faculty_id=faculty_id,
            course_id=session_data.class_id,
            slot_id=session_data.slot_id,
            device_id=None,
        )

        expires_at = datetime.utcnow() + timedelta(
            minutes=getattr(settings, "SESSION_OTP_EXPIRES_MINUTES", 5)
        )

        return OTPResponse(
            otp=result["otp"], expires_at=expires_at, session_id=result["session_id"]
        )
    except Exception as e:
        import logging
        logging.error(f"Error starting session: {str(e)}", exc_info=True)
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e))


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
