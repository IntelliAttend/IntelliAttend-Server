"""
Attendance API Controller - Thin orchestrator using service composition
Refactored from monolithic controller to clean service orchestration

v5.3.2 Changes
--------------
- background_tasks.add_task replaced with CommitQueueService.enqueue_commit
  (guaranteed persistence via Redis retry queue + DLQ)
- session_coords threaded from fast_path Redis cache to commit payload
  (no hardcoded None for lat/lng — real classroom data always used)
- scan_timestamp_ms threaded to commit payload (TOCTOU elapsed-time guard)
- GET /status/{session_id} added for rate-limit idempotency
"""

import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse

from app.core.config import settings
from app.core.limiter import limiter
from app.core.security import role_checker
from app.schemas.attendance_schema import AttendanceSubmissionRequest, AttendanceSubmissionResponse
from app.schemas.auth_schema import UserProfile
from app.services.attendance_service import AttendanceService
from app.services.commit_queue_service import CommitQueueService
from app.services.device_service import DeviceService
from app.services.pending_scans_service import PendingScansService
from app.services.play_integrity_service import PlayIntegrityService
from app.services.session_service import SessionService
from app.services.trust_engine import TrustEngine
from app.services.warehouse_service import WarehouseService

logger = logging.getLogger(__name__)
router = APIRouter()

# Error codes that indicate session doesn't exist yet (eligible for buffering)
_BUFFERABLE_ERROR_CODES = {"SESSION_INACTIVE", "SESSION_NOT_FOUND"}


def get_session_service() -> SessionService:
    """Dependency injection for SessionService"""
    return SessionService()


def get_device_service() -> DeviceService:
    """Dependency injection for DeviceService"""
    return DeviceService()


def get_attendance_service() -> AttendanceService:
    """Dependency injection for AttendanceService"""
    return AttendanceService()


def get_pending_scans_service() -> PendingScansService:
    """Dependency injection for PendingScansService"""
    return PendingScansService()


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
@limiter.limit("1/10seconds")  # Prevents client-side spamming
async def submit_attendance(
    request: Request,
    submission: AttendanceSubmissionRequest,
    background_tasks: BackgroundTasks,
    session_service: SessionService = Depends(get_session_service),
    device_service: DeviceService = Depends(get_device_service),
    attendance_service: AttendanceService = Depends(get_attendance_service),
    pending_scans_service: PendingScansService = Depends(get_pending_scans_service),
    current_user: UserProfile = Depends(role_checker(["student"])),
):
    """
    Submit attendance — Student-only endpoint (RBAC protected).

    Fast-Path Flow (online, <1ms):
    1. Identity binding check (student_id == auth token)
    2. Nonce / replay protection
    3. Account status gate (BLOCKED check)
    4. HMAC-SHA256 QR math + 3.5s time window
    5. Play Integrity token (Android only, fail-open)
    6. Enqueue to Redis commit queue → return 200 OK
    7. Worker: TOCTOU re-check → duplicate guard → trust score → persist

    Offline Fallback:
    If SESSION_NOT_FOUND / SESSION_INACTIVE, payload is buffered (202).

    Rate-limit Idempotency:
    On 429, the mobile app should call GET /attendance/status/{session_id}
    to check if attendance was already committed on a previous attempt.
    """
    try:
        # ── 0. IDENTITY BINDING ────────────────────────────────────────────────
        if submission.student_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": "IDENTITY_MISMATCH",
                    "message": "Cannot submit attendance for another student",
                },
            )

        # ── 1. NONCE / REPLAY PROTECTION ──────────────────────────────────────
        from app.utils.nonce_validator import NonceValidator
        if submission.integrity_nonce:
            await NonceValidator.validate_integrity_nonce(
                submission.integrity_nonce, current_user.id
            )

        # ── 1b. ACCOUNT STATUS GATE ────────────────────────────────────────────
        # Hard reject any student whose account is BLOCKED.
        # Single Firestore point-read (~10ms) — runs before expensive operations.
        await attendance_service.check_account_status(submission.student_id)

        # ── 2. INGRESS TIMESTAMP (Fairness Layer) ─────────────────────────────
        ingress_time = getattr(request.state, "ingress_time", None)

        # ── 3. SILVER BULLET FAST-PATH: Math-First QR Validation ─────────────
        # <1ms CPU-bound HMAC check. Returns real classroom coordinates from
        # the Redis-cached session context — never hardcoded None.
        fast_check = await attendance_service.validate_fast_path(
            session_id=submission.session_id,
            qr_token=submission.qr_token,
            scan_timestamp=submission.timestamp,
            ingress_timestamp=ingress_time
        )

        # ── 4. PLAY INTEGRITY TOKEN VERIFICATION (Android-only) ───────────────
        # • iOS / missing token  → integrity_verdict = None  (no-op, pass-through)
        # • Android              → resolved via Google Play Integrity API
        # • PLAY_INTEGRITY_ENABLED=False → skipped entirely
        integrity_verdict = None
        if submission.integrity_token and settings.PLAY_INTEGRITY_ENABLED:
            try:
                integrity_verdict = await PlayIntegrityService.validate_integrity_token(
                    token=submission.integrity_token,
                    expected_nonce=submission.integrity_nonce or "",
                    student_id=submission.student_id,
                    session_id=submission.session_id,
                )
            except Exception as pi_err:
                # Fail-open: integrity API errors must never block a legitimate scan.
                logger.warning(
                    "Play Integrity raised unexpected error for student=%s: %s",
                    submission.student_id,
                    pi_err,
                )

        # ── 5. ENQUEUE TO GUARANTEED COMMIT QUEUE ─────────────────────────────
        # The payload is fully self-contained — the worker never needs extra DB calls.
        # session_coords carries real classroom lat/lng from the Redis session cache.
        commit_payload = {
            "student_id":         submission.student_id,
            "session_id":         submission.session_id,
            "room_id":            fast_check["room_id"],
            "trust_qr_valid":     True,
            "location_data": {
                "gps": {
                    "latitude":  submission.gps_coords.lat,
                    "longitude": submission.gps_coords.lng,
                    "accuracy":  submission.gps_coords.acc,
                }
            },
            "device_fid":         submission.device_fingerprint_hash,
            "is_offline":         submission.is_offline or False,
            # Threading original scan timestamp so the worker can enforce the
            # elapsed-time guard and reject stale replays at commit time.
            "scan_timestamp_ms":  submission.timestamp or 0,
            # Live classroom coordinates from Redis (no hardcoded None).
            # Used by TrustEngine to produce an accurate GPS trust score.
            "session_coords":     fast_check.get("session_coords"),
            "integrity_verdict":  integrity_verdict,
            "firebase_uid": (
                current_user.firebase_uid
                if hasattr(current_user, "firebase_uid")
                else None
            ),
        }

        await CommitQueueService.enqueue_commit(commit_payload)

        # ── 6. TELEMETRY (fire-and-forget, non-blocking) ──────────────────────
        background_tasks.add_task(
            telemetry.publish_attendance_event,
            submission.session_id,
            submission.student_id,
            current_user.name,
            fast_check["room_id"]
        )

        return AttendanceSubmissionResponse(
            success=True,
            message="Attendance verification successful",
            attendance_id=f"rec_{submission.student_id}_{submission.session_id}",
            status="PRESENT",
            trust_score=100.0,
            flags=["FAST_PATH"]
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Unexpected error during attendance submission: %s", e)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error_code": "INTERNAL_ERROR", "message": str(e)},
        )


@router.get("/status/{session_id}", tags=["Attendance"])
@limiter.limit("10/minute")
async def get_attendance_status(
    request: Request,
    session_id: str,
    attendance_service: AttendanceService = Depends(get_attendance_service),
    current_user: UserProfile = Depends(role_checker(["student"])),
):
    """
    Idempotency check endpoint — called by the mobile app on 429 responses.

    When the rate limiter returns 429 on a retry, the phone doesn't know
    if the previous attempt committed. This silent single-read endpoint
    resolves the ambiguity without leaking other students' data.

    Returns
    -------
    200 OK  {"status": "present", "attendance_id": "...", "committed_at": "..."}
    200 OK  {"status": "not_found"}   — scan not yet committed (queue processing)
    """
    existing = await attendance_service.attendance_repo.get_student_attendance_for_session(
        current_user.id, session_id
    )

    if existing:
        return {
            "status":        existing.get("status", "present"),
            "attendance_id": existing.get("id"),
            "trust_score":   existing.get("trust_score"),
            "flags":         existing.get("trust_flags", []),
            "committed_at":  str(existing.get("marked_at", "")),
            "session_id":    session_id,
        }

    # Not yet found — still in commit queue (worker processes every ~5s)
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={
            "status":     "not_found",
            "session_id": session_id,
            "message":    "Attendance not yet committed. Please check again in a few seconds.",
        },
    )


@router.get("/queue/health", tags=["Attendance", "Admin"])
async def get_commit_queue_health(
    current_user: UserProfile = Depends(role_checker(["admin", "faculty"])),
):
    """
    Returns the current depth of the attendance commit queue and DLQ.
    Use this on the admin dashboard to detect stuck commits.
    """
    return await CommitQueueService.get_queue_depth()


@router.get("/queue/dlq", tags=["Attendance", "Admin"])
async def get_commit_dlq(
    current_user: UserProfile = Depends(role_checker(["admin"])),
):
    """
    Returns failed attendance commits from the Dead Letter Queue.
    These are records that failed 3× and require manual intervention.
    """
    entries = await CommitQueueService.get_dlq_entries(limit=100)
    return {
        "count":   len(entries),
        "entries": entries,
    }
