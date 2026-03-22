"""
Sync API - High-throughput ingestion for Store & Forward Engine
PRD-compliant offline attendance synchronization.
"""

import logging
from fastapi import APIRouter, BackgroundTasks, Depends, status

from app.schemas.resolution_schema import (
    FacultySessionSyncPayload,
    StudentScanSyncPayload,
    SyncResponse
)
from app.repositories.resolution_repository import SyncQueueRepository
from app.services.resolution_service import ResolutionService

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
    summary="Ingest Faculty Session Seed (Offline Sync)"
)
async def sync_faculty_session(
    payload: FacultySessionSyncPayload,
    background_tasks: BackgroundTasks,
    queue_repo: SyncQueueRepository = Depends(get_queue_repo),
    resolution_service: ResolutionService = Depends(get_resolution_service)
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
    response_model=SyncResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Ingest Student Attendance Scan (Offline Sync)"
)
async def sync_student_scan(
    payload: StudentScanSyncPayload,
    background_tasks: BackgroundTasks,
    queue_repo: SyncQueueRepository = Depends(get_queue_repo),
    resolution_service: ResolutionService = Depends(get_resolution_service)
):
    """
    Accepts an offline attendance scan from a student device.
    Returns 202 Accepted immediately. Processing happens in background.
    """
    local_id = str(payload.local_scan_id)
    
    # 1. Immediate Persistence to Ingestion Queue (Idempotent)
    await queue_repo.enqueue("STUDENT_SCAN", payload.dict(), local_id)
    
    # 2. Offload to Resolution Engine
    background_tasks.add_task(resolution_service.process_student_sync, payload.dict())
    
    return SyncResponse(local_id=local_id)
