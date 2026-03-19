"""
Student API routes - placeholders for Phase 4
"""

from fastapi import APIRouter

from app.schemas.student_schema import (
    DeviceRegistrationRequest,
    RegistrationCompleteRequest,
    RegistrationInitiateRequest,
    RegistrationVerifyRequest,
    StudentProfile,
    TimetableResponse,
)
from app.services.device_service import DeviceService
from app.services.student_registration_service import StudentRegistrationService
from app.services.student_service import StudentService

router = APIRouter()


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
        request.device_info.device_fingerprint
    )
    if success:
        # Fetch full profile for local storage on mobile device
        profile = await StudentService.get_full_profile(request.roll_number)
        
        if not profile or "error" in profile:
             return {
                "status": "partial_success",
                "message": "Registration complete, but profile enrichment failed. Please login normally.",
                "profile": None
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
