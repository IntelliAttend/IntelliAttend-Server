"""
Student API routes - placeholders for Phase 4
"""

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.security import get_current_user
from app.schemas.auth_schema import UserProfile
from app.schemas.student_schema import (
    AttendanceSubmissionRequest,
    DeviceRegistrationRequest,
    RegistrationCompleteRequest,
    RegistrationInitiateRequest,
    RegistrationVerifyRequest,
    TimetableResponse,
)
from app.services.device_service import DeviceService
from app.services.reactive_attendance_service import ReactiveAttendanceService
from app.services.student_registration_service import StudentRegistrationService
from app.services.student_service import StudentService

router = APIRouter()


@router.post("/mark-attendance")
async def mark_attendance(
    request: AttendanceSubmissionRequest, current_user: UserProfile = Depends(get_current_user)
):
    """
    Mark attendance using the "Trust & Stream" Reactive Ideology.
    1. Verifies ID Token (via get_current_user)
    2. Validates TOTP (via Python Backend)
    3. Calculates Trust Score
    4. Triggers Magic Sync (Firestore Stream)
    """
    if current_user.role != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Only students can mark attendance."
        )

    # Transform Pydantic to Dict for the service
    location_dict = {
        "gps": request.location_data.gps.model_dump() if request.location_data.gps else None,
        "wifi": {
            "bssid": request.location_data.wifi_bssid,
            "rssi": request.location_data.wifi_rssi,
        },
    }

    device_dict = request.device_info.model_dump()

    return await ReactiveAttendanceService.mark_attendance(
        session_id=request.session_id,
        student_id=current_user.id,
        qr_token=request.qr_token,
        location_data=location_dict,
        device_info=device_dict,
        is_offline=request.is_offline,
    )


@router.post("/register/initiate")
async def initiate_registration(request: RegistrationInitiateRequest):
    """
    Step 1: Initiate registration with roll number.
    Sends OTP to student email (roll_number@mrcet.ac.in).
    """
    return await StudentRegistrationService.initiate_registration(request.roll_number)


@router.post("/register/verify")
async def verify_registration(request: RegistrationVerifyRequest):
    """
    Step 2: Verify the OTP sent to student email.
    """
    success = await StudentRegistrationService.verify_otp(request.roll_number, request.otp)
    if success:
        return {"status": "success", "message": "OTP verified successfully"}
    return {"status": "error", "message": "Verification failed"}


@router.post("/register/complete")
async def complete_registration(request: RegistrationCompleteRequest):
    """
    Step 3: Set password and bind device ID.
    """
    success = await StudentRegistrationService.complete_registration(
        request.roll_number,
        request.password,
        request.device_info.device_id,
        request.device_info.device_fingerprint,
    )
    if success:
        # Fetch full profile for local storage on mobile device
        profile = await StudentService.get_full_profile(request.roll_number)

        if not profile or "error" in profile:
            return {
                "status": "partial_success",
                "message": "Registration complete, but profile enrichment failed. Please login normally.",
                "profile": None,
            }

        return {
            "status": "success",
            "message": "Registration complete. Device bound.",
            "profile": profile,
        }
    return {"status": "error", "message": "Registration logic failed. Check if OTP was verified."}


@router.post("/register-device")
async def register_device(request: DeviceRegistrationRequest):
    """
    Registers the student's device ID for GPay-style binding.
    """
    success = await DeviceService.register_device(request.student_id, request.device_id)
    if success:
        # Fetch full profile for local storage on mobile device
        profile = await StudentService.get_full_profile(request.student_id)
        return {
            "status": "success",
            "message": "Device registered successfully",
            "profile": profile,
        }
    return {"status": "error", "message": "Registration failed"}


@router.get("/{student_id}/full-profile")
async def get_student_full_profile(student_id: str):
    """
    Get comprehensive student profile including timetable and section details.
    """
    profile = await StudentService.get_full_profile(student_id)
    return profile


@router.get("/timetable", response_model=TimetableResponse)
async def get_student_timetable(
    student_id: str,
):
    """
    Get student timetable with geofence data
    TODO: Implement in Phase 4
    """
    return {"message": "Timetable endpoint - to be implemented"}
