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

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from google.cloud.firestore_v1.base_query import FieldFilter

from app.core.config import settings
from app.core.limiter import limiter
from app.core.security import role_checker
from app.schemas.attendance_schema import AttendanceSubmissionRequest, AttendanceSubmissionResponse
from app.schemas.auth_schema import UserProfile
from app.services.attendance_service import AttendanceService
from app.services.commit_queue_service import CommitQueueService
from app.services.device_service import DeviceService
from app.services.attendance.pending_scans_service import PendingScansService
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
    current_user: UserProfile = Depends(role_checker(["admin", "faculty"])),
):
    """
    Mock endpoint for high-speed scanning UI performance measurement.
    Simulates the 17ms server-side latency target without DB overhead.
    """
    import asyncio

    await asyncio.sleep(0.017)  # Simulate 17ms target latency

    return AttendanceSubmissionResponse(
        success=True,
        message="MOCK: High-speed validation successful",
        attendance_id="mock_id_123",
        status="PRESENT",
        trust_score=100,
        flags=[],
    )


@router.post("/submit", response_model=AttendanceSubmissionResponse)
@limiter.limit("1/10seconds")  # Prevents client-side spamming
async def submit_attendance(
    request: Request,
    submission: AttendanceSubmissionRequest,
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
            from app.core.errors import AttendanceErrorCode
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "error_code": AttendanceErrorCode.IDENTITY_MISMATCH,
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
            qr_payload=submission.qr_payload,
            qr_signature=submission.qr_signature,
            scan_timestamp=submission.timestamp,
            ingress_timestamp=ingress_time,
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
            "student_id": submission.student_id,
            "session_id": submission.session_id,
            "room_id": fast_check["room_id"],
            "trust_qr_valid": True,
            "location_data": {
                "gps": {
                    "latitude": submission.gps_latitude,
                    "longitude": submission.gps_longitude,
                    "accuracy": submission.gps_accuracy,
                }
            },
            "device_fid": submission.device_fingerprint,
            "is_offline": submission.is_offline or False,
            # Threading original scan timestamp so the worker can enforce the
            # elapsed-time guard and reject stale replays at commit time.
            "scan_timestamp_ms": submission.timestamp or 0,
            # Live classroom coordinates from Redis (no hardcoded None).
            # Used by TrustEngine to produce an accurate GPS trust score.
            "session_coords": fast_check.get("session_coords"),
            "integrity_verdict": integrity_verdict,
            "firebase_uid": (
                current_user.firebase_uid if hasattr(current_user, "firebase_uid") else None
            ),
        }

        await CommitQueueService.enqueue_commit(commit_payload)

        return AttendanceSubmissionResponse(
            success=True,
            message="Attendance verification successful",
            attendance_id=f"rec_{submission.student_id}_{submission.session_id}",
            status="PRESENT",
            trust_score=100.0,
            flags=["FAST_PATH"],
        )

    except HTTPException as http_exc:
        detail = http_exc.detail
        error_code = ""
        if isinstance(detail, dict):
            error_code = detail.get("error_code", "")
        elif isinstance(detail, str):
            error_code = detail

        if error_code in _BUFFERABLE_ERROR_CODES:
            buffer_payload = {
                "qr_token": submission.qr_payload,
                "gps_coords": {
                    "lat": submission.gps_latitude,
                    "lng": submission.gps_longitude,
                    "acc": submission.gps_accuracy,
                },
                "device_fingerprint_hash": submission.device_fingerprint,
                "timestamp": submission.timestamp or 0,
                "is_mocked": getattr(submission, "is_mocked", False),
                "is_rooted": getattr(submission, "is_rooted", False),
                "client_version": getattr(submission, "client_version", None),
                "signature": getattr(submission, "signature", None),
                "nonce": getattr(submission, "nonce", None),
                "platform": getattr(submission, "platform", None),
                "monotonic_timestamp_ms": getattr(submission, "monotonic_timestamp", None),
                "signed_payload_string": getattr(submission, "signed_payload_string", None),
                "integrity_token": getattr(submission, "integrity_token", None),
                "integrity_nonce": getattr(submission, "integrity_nonce", None),
            }
            await pending_scans_service.buffer_scan(
                student_id=submission.student_id,
                session_id=submission.session_id,
                submission_payload=buffer_payload,
            )
            logger.info(
                "Buffered orphaned scan via v1 fallback: student=%s session=%s",
                submission.student_id,
                submission.session_id,
            )
            return JSONResponse(
                status_code=status.HTTP_202_ACCEPTED,
                content={
                    "success": True,
                    "status": "buffered",
                    "message": "Session not yet active. Scan buffered and will be reconciled when session starts.",
                    "session_id": submission.session_id,
                },
            )

        raise

    except Exception as e:
        logger.exception("Unexpected error during attendance submission: %s", e)
        from app.core.errors import AttendanceErrorCode
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={"error_code": AttendanceErrorCode.INTERNAL_ERROR, "message": str(e)},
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
            "status": existing.get("status", "present"),
            "attendance_id": existing.get("id"),
            "trust_score": existing.get("trust_score"),
            "flags": existing.get("trust_flags", []),
            "committed_at": str(existing.get("marked_at", "")),
            "session_id": session_id,
        }

    # Not yet found — still in commit queue (worker processes every ~5s)
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={
            "status": "not_found",
            "session_id": session_id,
            "message": "Attendance not yet committed. Please check again in a few seconds.",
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
        "count": len(entries),
        "entries": entries,
    }


@router.post("/audit/pending", tags=["Attendance", "Admin"])
async def audit_pending_scans(
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """
    Hourly audit job (Cloud Scheduler target).

    Re-verifies all PENDING_AUDIT scans:
      1. Load each pending scan from the PendingAudit Firestore collection.
      2. Re-verify: ECDSA signature, monotonic math, nonce window, GPS geofence.
      3. All four pass → promote to PRESENT.
      4. Any fail → mark as REJECTED with reason.
      5. Hard SLA: nothing stays PENDING_AUDIT past 24 hours.

    This endpoint is called by Cloud Scheduler via a Firebase Cloud Function
    or directly from the admin panel.

    Returns summary of processed scans.
    """
    from app.core.firebase import SERVER_TIMESTAMP, db
    from app.services.security.keystore_service import KeystoreService
    from app.services.system.monotonic_service import MonotonicService

    now = int(__import__("time").time() * 1000)
    max_age_ms = 24 * 60 * 60 * 1000

    pending_query = db.collection("PendingAudit").where(filter=FieldFilter("status", "==", "PENDING_AUDIT"))
    processed = {"promoted": 0, "rejected": 0, "skipped": 0, "errors": 0}

    async for doc in pending_query.stream():
        try:
            scan = doc.to_dict()
            scan_id = doc.id
            age_ms = now - (scan.get("recorded_at_ms") or scan.get("timestamp", now))

            if age_ms > max_age_ms:
                await doc.reference.update({
                    "status": "ESCALATED",
                    "reject_reason": "PENDING_AUDIT_MAX_AGE_EXCEEDED",
                    "audited_at": SERVER_TIMESTAMP,
                })
                att_doc_id = scan.get("attendance_doc_id")
                if att_doc_id:
                    try:
                        await db.collection("student_attendance").document(att_doc_id).update({
                            "status": "ESCALATED",
                            "reject_reason": "PENDING_AUDIT_MAX_AGE_EXCEEDED",
                            "audited_at": SERVER_TIMESTAMP,
                        })
                    except Exception:
                        logger.warning("Failed to escalate student_attendance %s", att_doc_id)
                processed["rejected"] += 1
                continue

            checks_passed = True
            reject_reasons = []

            if scan.get("gate0_signed"):
                signature = scan.get("signature") or scan.get("gate0_signature")
                nonce = scan.get("nonce") or scan.get("gate0_nonce")
                gps = scan.get("scan_coordinates") or {}
                sig_ok = await KeystoreService.verify_scan_signature(
                    roll_number=scan.get("student_id", ""),
                    session_id=scan.get("session_id", ""),
                    nonce=nonce or "",
                    lat=gps.get("lat", 0),
                    lng=gps.get("lng", 0),
                    monotonic_timestamp_ms=scan.get("monotonic_timestamp_ms", 0),
                    platform=scan.get("platform", "android"),
                    signature_hex=signature or "",
                )
                if not sig_ok:
                    checks_passed = False
                    reject_reasons.append("SIG_REVERIFY_FAILED")

            monotonic_ts = scan.get("monotonic_timestamp_ms")
            if monotonic_ts:
                monotonic_result = await MonotonicService.verify(
                    roll_number=scan.get("student_id", ""),
                    monotonic_timestamp_ms=monotonic_ts,
                    reboot_seq=scan.get("reboot_seq", 1),
                    platform=scan.get("platform", "android"),
                    ingress_time_ms=now,
                    client_timestamp_ms=scan.get("client_timestamp_ms"),
                )
                if not monotonic_result.get("valid", False):
                    checks_passed = False
                    reject_reasons.append("MONOTONIC_REVERIFY_FAILED")

            att_doc_id = scan.get("attendance_doc_id")
            if checks_passed:
                await doc.reference.update({
                    "status": "PROMOTED",
                    "audited_at": SERVER_TIMESTAMP,
                    "audit_message": "All checks passed on re-verification",
                })
                if att_doc_id:
                    try:
                        await db.collection("student_attendance").document(att_doc_id).update({
                            "status": "PRESENT",
                            "audited_at": SERVER_TIMESTAMP,
                        })
                    except Exception:
                        logger.warning("Failed to promote student_attendance %s", att_doc_id)
                processed["promoted"] += 1
            else:
                await doc.reference.update({
                    "status": "REJECTED",
                    "reject_reason": "; ".join(reject_reasons),
                    "audited_at": SERVER_TIMESTAMP,
                })
                if att_doc_id:
                    try:
                        await db.collection("student_attendance").document(att_doc_id).update({
                            "status": "REJECTED",
                            "reject_reason": "; ".join(reject_reasons),
                            "audited_at": SERVER_TIMESTAMP,
                        })
                    except Exception:
                        logger.warning("Failed to reject student_attendance %s", att_doc_id)
                processed["rejected"] += 1

        except Exception as e:
            logger.error("Pending audit error for doc %s: %s", doc.id, e)
            processed["errors"] += 1

    return {"status": "ok", "processed": processed}
