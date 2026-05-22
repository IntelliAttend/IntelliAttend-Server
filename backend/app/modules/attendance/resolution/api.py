"""
Sync API - High-throughput ingestion for Store & Forward Engine
PRD-compliant offline attendance synchronization.
"""

import logging

from fastapi import APIRouter, BackgroundTasks, Depends, status

from .repository import SyncQueueRepository
from .schemas import FacultySessionSyncPayload, SyncResponse
from .service import ResolutionService

logger = logging.getLogger(__name__)
router = APIRouter()


def get_queue_repo():
    return SyncQueueRepository()


def get_resolution_service():
    return ResolutionService()


@router.post(
    "/faculty",
    response_model=SyncResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Ingest Faculty Session Seed (Offline Sync)",
)
async def sync_faculty_session(
    payload: FacultySessionSyncPayload,
    background_tasks: BackgroundTasks,
    queue_repo: SyncQueueRepository = Depends(get_queue_repo),
    resolution_service: ResolutionService = Depends(get_resolution_service),
):
    """
    Accepts an offline session seed from a faculty device.
    Returns 202 Accepted immediately. Processing happens in background.
    """
    local_id = str(payload.local_session_id)

    # 1. Immediate Persistence to Ingestion Queue (Idempotent)
    await queue_repo.enqueue("FACULTY_SEED", payload.dict(), local_id)

    # 2. Offload to Resolution Engine
    background_tasks.add_task(resolution_service.process_faculty_sync, payload.dict())

    return SyncResponse(local_id=local_id)


@router.post(
    "/student",
    deprecated=True,
    status_code=status.HTTP_410_GONE,
    summary="Ingest Student Attendance Scan (Offline Sync) — REMOVED",
)
async def sync_student_scan():
    """
    REMOVED — Use POST /api/v2/attendance/sync instead.

    The old store-and-forward resolution pipeline has been replaced by
    the unified four-gate trust engine.  Use the V2 batch sync endpoint
    which feeds every scan through the same StudentScanService.process_scan()
    used by the live /scan endpoint.
    """
    from fastapi.responses import JSONResponse
    return JSONResponse(
        status_code=status.HTTP_410_GONE,
        content={
            "error_code": "ENDPOINT_REMOVED",
            "message": "This endpoint has been removed. Use POST /api/v2/attendance/sync instead.",
            "migration": "POST /api/v2/attendance/sync",
        },
    )
