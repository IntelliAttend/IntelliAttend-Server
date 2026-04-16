"""
Validation Failure Logging Endpoint
Receives validation failures from mobile app for analysis
"""

import logging
from datetime import datetime

from fastapi import APIRouter, HTTPException
from firebase_admin import firestore
from pydantic import BaseModel

logger = logging.getLogger(__name__)
router = APIRouter()


class ValidationFailureReport(BaseModel):
    session_id: str
    scanned_payload: str
    scan_timestamp: int  # Unix timestamp
    validation_error: str
    cached_token_preview: str


@router.post("/validation-failure")
async def log_validation_failure(report: ValidationFailureReport):
    """
    Log validation failures for debugging and analysis

    This helps diagnose:
    - Clock sync issues
    - QR scanning problems
    - Token rotation timing issues
    """
    db = firestore.client()

    try:
        # Calculate server time offset
        server_time = datetime.now().timestamp()
        time_offset = server_time - report.scan_timestamp

        # Log validation failure with structured logging
        logger.warning("=" * 60)
        logger.warning("🔴 VALIDATION FAILURE REPORT")
        logger.warning(f"Session ID: {report.session_id}")
        logger.warning(f"Scan Time: {datetime.fromtimestamp(report.scan_timestamp)}")
        logger.warning(f"Server Time: {datetime.fromtimestamp(server_time)}")
        logger.warning(f"Time Offset: {time_offset:.2f}s")
        logger.warning(f"Error: {report.validation_error}")
        logger.warning(f"Scanned: {report.scanned_payload[:50]}...")
        logger.warning(f"Cached: {report.cached_token_preview[:50]}...")
        logger.warning("=" * 60)

        # Store in Firestore for analysis
        doc_data = {
            "session_id": report.session_id,
            "scanned_payload": report.scanned_payload,
            "scan_timestamp": report.scan_timestamp,
            "server_timestamp": server_time,
            "time_offset_seconds": time_offset,
            "validation_error": report.validation_error,
            "cached_token_preview": report.cached_token_preview,
            "logged_at": datetime.now(),
        }

        db.collection("ValidationFailures").add(doc_data)

        return {"success": True, "message": "Validation failure logged", "time_offset": time_offset}

    except Exception as e:
        logger.error(f"Error logging validation failure: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
