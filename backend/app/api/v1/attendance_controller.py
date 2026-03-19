"""
Attendance API Controller - Thin orchestrator using service composition
Refactored from monolithic controller to clean service orchestration
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status, BackgroundTasks

from app.core.config import settings
from app.core.limiter import limiter
from app.core.security import role_checker
from app.schemas.attendance_schema import AttendanceSubmissionRequest, AttendanceSubmissionResponse
from app.schemas.auth_schema import UserProfile
from app.services.attendance_service import AttendanceService
from app.services.device_service import DeviceService
from app.services.play_integrity_service import PlayIntegrityService
from app.services.session_service import SessionService
from app.services.token_validator import TokenValidator
from app.services.trust_engine import TrustEngine
from app.services.warehouse_service import WarehouseService
from app.core.observability import trust_score_gauge, trust_validation_duration

logger = logging.getLogger(__name__)
router = APIRouter()


def get_session_service() -> SessionService:
    """Dependency injection for SessionService"""
    return SessionService()


def get_device_service() -> DeviceService:
    """Dependency injection for DeviceService"""
    return DeviceService()


def get_attendance_service() -> AttendanceService:
    """Dependency injection for AttendanceService"""
    return AttendanceService()


@router.post("/mock-scan", response_model=AttendanceSubmissionResponse)
async def mock_scan_test(
    submission: AttendanceSubmissionRequest,
):
    """
    Mock endpoint for high-speed scanning UI performance measurement.
    Simulates the 17ms server-side latency target without DB overhead.
    """
    import asyncio
    await asyncio.sleep(0.017) # Simulate 17ms target latency
    
    return AttendanceSubmissionResponse(
        success=True,
        message="MOCK: High-speed validation successful",
        attendance_id="mock_id_123",
        status="PRESENT",
        trust_score=100,
        flags=[]
    )


@router.post("/submit", response_model=AttendanceSubmissionResponse)
@limiter.limit("1/10seconds")
async def submit_attendance(
    request: Request,
    submission: AttendanceSubmissionRequest,
    background_tasks: BackgroundTasks,
    session_service: SessionService = Depends(get_session_service),
    device_service: DeviceService = Depends(get_device_service),
    attendance_service: AttendanceService = Depends(get_attendance_service),
    current_user: UserProfile = Depends(role_checker(["student"])),
):
    """
    Submit attendance - Student-only endpoint (RBAC protected)

    Flow:
    1. Validate session is active
    2. Check for duplicate attendance
    3. Verify student enrollment
    4. Verify device binding
    5. Validate QR token
    6. Evaluate trust score
    7. Record attendance
    """
    try:
        # 0. AUTHENTICATION & IDENTITY BINDING
        # Ensure student can only submit their own attendance
        if submission.student_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "IDENTITY_MISMATCH", "message": "Cannot submit attendance for another student"},
            )
        
        # 1. NONCE & REPLAY PROTECTION (The Gate)
        from app.utils.nonce_validator import NonceValidator
        if submission.integrity_nonce:
            await NonceValidator.validate_integrity_nonce(submission.integrity_nonce, current_user.id)
        
        # 2. GET SESSION & VERIFY ACTIVE
        session = await session_service.get_and_verify_active_session(submission.session_id)

        # 3. PARALLEL VALIDATION LAYER
        import asyncio
        validation_tasks = [
            attendance_service.check_for_duplicates(submission.student_id, submission.session_id),
            session_service.verify_student_enrollment(current_user, session),
            device_service.verify_student_device(submission.student_id, submission.device_fingerprint_hash)
        ]

        # 4. PLAY INTEGRITY VERDICT
        if settings.PLAY_INTEGRITY_ENABLED and submission.integrity_token:
            validation_tasks.append(PlayIntegrityService.validate_integrity_token(
                token=submission.integrity_token,
                expected_nonce=submission.integrity_nonce or "",
                student_id=submission.student_id,
                session_id=submission.session_id,
            ))

        # Execute independent checks in parallel
        validation_results = await asyncio.gather(*validation_tasks)

        # 5. VALIDATE QR TOKEN (TOTP refresh window)
        import time
        from app.utils.totp_validator import TOTPValidator
        
        # Use provided scan timestamp (Unix ms)
        scan_ts_ms = submission.timestamp
        session_secret = session.get("session_secret")
        
        qr_valid = False
        if session_secret:
            qr_valid = TOTPValidator.validate_token(
                secret=session_secret,
                token=submission.qr_token,
                current_timestamp_ms=scan_ts_ms
            )

        if not qr_valid:
             raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"error_code": "INVALID_QR", "message": "QR token is invalid or has expired"}
            )

        # 6. EVALUATE TRUST SCORE
        # Map v1.2.1 payload to Trust Engine proximity format
        proximity_data = {
            "gps": {
                "latitude": submission.gps_coords.lat,
                "longitude": submission.gps_coords.lng,
                "accuracy": submission.gps_coords.acc,
            },
            "wifi": {"bssid": submission.wifi_bssid},
            "ble": [{"uuid": submission.ble_signal.uuid, "rssi": submission.ble_signal.rssi}]
        }

        trust_result = await TrustEngine.evaluate_trust(
            qr_valid=qr_valid,
            proximity_data=proximity_data,
            expected_context={
                "room_id": session.get("classroom_id") or session.get("room_id"),
                "latitude": session.get("expected_latitude") or session.get("latitude"),
                "longitude": session.get("expected_longitude") or session.get("longitude"),
                "calibration_mode": session.get("calibration_mode", False),
            },
        )
        
        # 7. RECORD ATTENDANCE (Flattened Log)
        attendance_record = await attendance_service.record_attendance(
            student_id=submission.student_id,
            session=session,
            trust_result=trust_result,
            location_data=proximity_data,
            device_fid=submission.device_fingerprint_hash,
        )

        # 8. Trigger WebSocket Notification (Real-time update for SmartBoard)
        from app.api.v1.websocket import notify_attendance_marked
        background_tasks.add_task(
            notify_attendance_marked, 
            submission.session_id, 
            current_user.name
        )

        # 9. Async Warehouse Ingestion (Layer 3)
        background_tasks.add_task(
            WarehouseService.ingest_attendance_event, 
            {**attendance_record, "verification_data": submission.proximity_data}
        )

        return AttendanceSubmissionResponse(
            success=True,
            message="Attendance marked successfully",
            attendance_id=attendance_record["id"],
            status=attendance_record["status"],
            trust_score=trust_result["score"],
            flags=trust_result.get("flags", []),
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Unexpected error during attendance submission: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error_code": "INTERNAL_ERROR", "message": str(e)},
        )
