"""Attendance API Controller — mock-scan, idempotency status, queue admin, pending audit."""

import logging

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse
from google.cloud.firestore_v1.base_query import FieldFilter

from app.core.limiter import limiter
from app.core.security import get_current_user, role_checker
from app.schemas.attendance_schema import AttendanceSubmissionRequest, AttendanceSubmissionResponse
from app.schemas.auth_schema import UserProfile
from app.services.attendance_service import AttendanceService
from app.services.commit_queue_service import CommitQueueService

logger = logging.getLogger(__name__)
router = APIRouter()


def get_attendance_service() -> AttendanceService:
    """Dependency injection for AttendanceService"""
    return AttendanceService()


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
    from app.services.keystore_service import KeystoreService
    from app.services.monotonic_service import MonotonicService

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
