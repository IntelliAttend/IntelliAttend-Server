"""
v2 Attendance Scan — Redis Fast-Path QR Validation.

Phones are Zero-Knowledge Couriers.  The server does all the crypto.

Difference from v1 (/api/v1/student/mark-attendance):
  v1  — validates via ActiveSessionsService, runs Trust Engine, writes
         Firestore batch inline (blocks the response).
  v2  — validates entirely against pre-hydrated Redis keys, fires a
         background Firestore audit, returns in <10ms.
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.security import get_current_user
from app.schemas.auth_schema import UserProfile
from app.schemas.scan_schema import ScanV2Request, ScanV2Response
from app.services.student_scan_service import StudentScanService

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/attendance/scan", response_model=ScanV2Response)
async def scan_qr(
    request: ScanV2Request,
    current_user: UserProfile = Depends(get_current_user),
):
    """
    Fast-Path QR scan for student attendance (v2).

    The student app acts as a Zero-Knowledge Transporter — it sends only
    identity (via JWT), GPS coordinates, device fingerprint, and the QR
    token from the SmartBoard display.

    The server validates everything against the pre-hydrated Redis context:
      - Roster membership (SISMEMBER)
      - HMAC-SHA256 QR signature (TOTPValidator)
      - Device binding (HASH lookup)
      - GPS geofence (Haversine distance)

    Firestore is not touched in the hot path — the audit record is written
    as a background task.
    """
    if current_user.role != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only students can mark attendance",
        )

    result = await StudentScanService.process_scan(
        student_id=current_user.user_id,
        session_id=request.session_id,
        qr_token=request.qr_token,
        gps_lat=request.gps_lat,
        gps_lng=request.gps_lng,
        device_fingerprint=request.device_fingerprint,
        is_mocked=request.is_mocked,
        current_timestamp_ms=request.client_timestamp_ms,
    )

    if result["status"] == "rejected":
        error_code = result.get("error_code", "UNKNOWN")
        detail = {
            "error_code": error_code,
            "student_id": result["student_id"],
            "trust_score": result["trust_score"],
            "message": result["message"],
        }
        if error_code == "LOCATION_OUTSIDE_GEOFENCE":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "LOCATION", **detail},
            )
        if error_code == "DEVICE_MISMATCH":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "HARDWARE", **detail},
            )
        if error_code == "QR_EXPIRED":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "TEMPORAL", **detail},
            )
        if error_code == "DEVICE_MOCKED":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"error_code": "INTEGRITY", **detail},
            )
        if error_code == "RATE_LIMITED":
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={"error_code": "RATE_LIMITED", **detail},
            )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
        )

    return ScanV2Response(
        status=result["status"],
        student_id=result["student_id"],
        trust_score=result["trust_score"],
        message=result["message"],
    )
