"""
SmartBoard Specific API Routes (v3.1 Protocol)
Handles specialized handshake, time-sync, and offline vault synchronization.
"""

import logging
from datetime import datetime, UTC
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status, BackgroundTasks
from pydantic import BaseModel

from app.services.session_service import SessionService
from app.services.attendance_service import AttendanceService

logger = logging.getLogger(__name__)
router = APIRouter()

# --- Schemas ---

class InitiateRequest(BaseModel):
    otp: str

class QueuedScan(BaseModel):
    student_id: str
    hash: str
    timestamp: str  # ISO Date

class VaultSyncRequest(BaseModel):
    session_id: str
    queued_scans: List[QueuedScan]

# --- REST Endpoints ---

@router.post("/session/initiate")
async def initiate_session(request: InitiateRequest):
    """
    Verifies OTP and ignites the SmartBoard session (v3.1)
    Returns the cryptographic seed (session_secret) for TOTP generation.
    """
    try:
        # Delegate to SessionService (already generates secret in v3.0 update)
        handshake = await SessionService().verify_otp_and_mark_faculty(request.otp)
        
        return {
            "status": "success",
            "data": {
                "session_id": handshake["session_id"],
                "session_secret": handshake["session_secret"],
                "faculty_name": handshake["faculty_name"],
                "course_name": handshake["course_name"],
                "roster_count": handshake["total_students_enrolled"],
                "scheduled_end_time": handshake["scheduled_end_time"],
                "access_token": handshake["access_token"]
            }
        }
    except HTTPException as e:
        raise e
    except Exception as e:
        logger.error(f"Handshake failed: {e}")
        raise HTTPException(status_code=500, detail="Internal server error during handshake")

@router.get("/time")
async def get_high_precision_time():
    """
    UTC Milliseconds source for SmartBoard clock synchronization.
    """
    return { "timestamp": int(datetime.now(UTC).timestamp() * 1000) }

@router.post("/sync/vault")
async def sync_vault(request: VaultSyncRequest, background_tasks: BackgroundTasks):
    """
    Offline-Resilience: Process batch attendance scans from local Isar Vault.
    OPTIMIZED: Chunked parallel processing (Batch size: 20)
    """
    from app.api.v1.websocket import notify_attendance_marked
    service = AttendanceService()
    
    async def process_single_scan(scan: QueuedScan):
        try:
            # Convert ISO to ms for our TOTP validator
            ts_ms = int(datetime.fromisoformat(scan.timestamp.replace("Z", "+00:00")).timestamp() * 1000)
            
            await service.mark_attendance(
                session_id=request.session_id,
                student_id=scan.student_id,
                qr_token=scan.hash,
                scan_timestamp=ts_ms
            )
            return {"student_id": scan.student_id, "status": "success"}
        except Exception as e:
            return {"student_id": scan.student_id, "status": "failed", "error": str(e)}

    # Process in chunks of 20 to avoid Firestore contention and timeouts
    import asyncio
    all_results = []
    chunk_size = 20
    
    for i in range(0, len(request.queued_scans), chunk_size):
        chunk = request.queued_scans[i:i+chunk_size]
        tasks = [process_single_scan(scan) for scan in chunk]
        chunk_results = await asyncio.gather(*tasks)
        all_results.extend(chunk_results)

    # Trigger UI Update once for the whole batch
    background_tasks.add_task(notify_attendance_marked, request.session_id)

    return {
        "status": "success",
        "processed_count": len(request.queued_scans),
        "results": all_results
    }
