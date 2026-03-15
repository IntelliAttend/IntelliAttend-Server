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
        # Ensure student can only submit their own attendance
        if submission.student_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cannot submit attendance for another student",
            )
        
        # 1. Get and verify session is active (MUST happen first for context)
        session = await session_service.get_and_verify_active_session(submission.session_id)

        # 2. Parallel Validation Layer (Independent checks)
        import asyncio
        from app.repositories.nonce_repository import NonceRepository
        nonce_repo = NonceRepository()

        validation_tasks = [
            attendance_service.check_for_duplicates(submission.student_id, submission.session_id),
            session_service.verify_student_enrollment(current_user, session)
        ]

        # 2a. Integrity Nonce Protection
        if submission.integrity_nonce:
            if await nonce_repo.is_nonce_used(submission.integrity_nonce, "play_integrity"):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"error_code": "REPLAY_ATTACK", "message": "Security token already used"}
                )
            # We will mark it used AFTER other validations pass, or here if we prefer fail-fast
            validation_tasks.append(nonce_repo.mark_nonce_used(submission.integrity_nonce, "play_integrity"))

        # 2b. QR Token Replay Protection (Student-specific)
        # Parse QR to get timestamp for synthetic nonce
        if submission.qr_token:
            qr_components = TokenValidator.parse_qr_format(submission.qr_token)
            if qr_components:
                # Synthetic nonce: student + session + timestamp
                # Prevents reusing the same 5-second window token multiple times by same student
                student_qr_nonce = f"{submission.student_id}_{submission.session_id}_{qr_components.timestamp}"
                if await nonce_repo.is_nonce_used(student_qr_nonce, "qr_token"):
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail={"error_code": "QR_REPLAY", "message": "This QR scan has already been processed"}
                    )
                validation_tasks.append(nonce_repo.mark_nonce_used(student_qr_nonce, "qr_token"))

        if submission.device_fingerprint_hash:
            validation_tasks.append(device_service.verify_student_device(
                submission.student_id, submission.device_fingerprint_hash
            ))
        
        if settings.PLAY_INTEGRITY_ENABLED and submission.integrity_token:
            validation_tasks.append(PlayIntegrityService.validate_integrity_token(
                token=submission.integrity_token,
                expected_nonce=submission.integrity_nonce or "",
                student_id=submission.student_id,
                session_id=submission.session_id,
            ))

        # Execute independent checks in parallel
        # Note: We don't use return_exceptions=True here because we want any HTTPException to bubble up immediately
        validation_results = await asyncio.gather(*validation_tasks)

        # Process results that aren't just None (like integrity_result)
        integrity_result = None
        for res in validation_results:
            if isinstance(res, dict) and "verdict" in res: # Heuristic for PlayIntegrity result
                integrity_result = res

        if integrity_result and not integrity_result["valid"] and integrity_result["should_block"]:
            logger.warning("Play Integrity Blocked Scan: %s", integrity_result["reason"])
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "INTEGRITY_FAILURE", "message": integrity_result["reason"]},
            )

        # 5. Validate QR token (Fast, synchronous logic)
        qr_valid = False
        import time
        from app.utils.totp_validator import TOTPValidator
        
        # Use provided scan timestamp or fallback to current server time
        scan_ts = int(submission.proximity_data.get("gps", {}).get("timestamp", time.time()))
        
        session_secret = session.get("session_secret")
        if session_secret:
            # V3.0 TOTP Flow
            qr_valid = TOTPValidator.validate_token(
                secret=session_secret,
                token=submission.qr_token,
                current_timestamp_ms=scan_ts * 1000 if scan_ts < 10000000000 else scan_ts # handle ms vs s
            )
        elif submission.qr_token:
            # V1.0/V2.0 Legacy Flow
            token_result = TokenValidator.validate_qr_token(
                submission.qr_token, 
                scan_timestamp=scan_ts,
                allow_offline=submission.is_offline or False
            )
            qr_valid = token_result.is_valid
            
            # Additional check: Does token belong to this session?
            if qr_valid and token_result.details:
                if token_result.details.get("session_id") != submission.session_id:
                    logger.warning("QR Session Mismatch: Token=%s, Request=%s", 
                                   token_result.details.get("session_id"), submission.session_id)
                    qr_valid = False

        # 6. Evaluate trust score (Layer 1 Metrics Instrumented)
        import time
        start_time = time.time()
        
        trust_result = await TrustEngine.evaluate_trust(
            qr_valid=qr_valid,
            proximity_data=submission.proximity_data or {},
            expected_context={
                "room_id": session.get("classroom_id") or session.get("room_id"),
                "latitude": session.get("expected_location", {}).get("latitude") if session.get("expected_location") else session.get("latitude"),
                "longitude": session.get("expected_location", {}).get("longitude") if session.get("expected_location") else session.get("longitude"),
                "calibration_mode": session.get("calibration_mode", False),
            },
        )
        
        duration_ms = (time.time() - start_time) * 1000
        trust_validation_duration.record(duration_ms, {"session_id": submission.session_id})
        trust_score_gauge.set(trust_result["score"], {"student_id": submission.student_id})

        # 7. Record attendance
        attendance_record = await attendance_service.record_attendance(
            student_id=submission.student_id,
            session=session,
            trust_result=trust_result,
            location_data=submission.proximity_data,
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
