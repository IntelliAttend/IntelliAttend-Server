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

from app.core.config import settings
from app.core.limiter import limiter
from app.core.security import role_checker
from app.schemas.auth_schema import UserProfile
from app.services.attendance_service import AttendanceService
from app.services.attendance.pending_scans_service import PendingScansService
from app.services.commit_queue_service import CommitQueueService
from app.services.device_service import DeviceService
from app.services.session_service import SessionService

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



