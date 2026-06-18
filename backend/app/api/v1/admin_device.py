"""
Admin Device Management API
Endpoints for administrators to manage device change requests
"""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

logger = logging.getLogger(__name__)
from pydantic import BaseModel, Field

from app.core.security import get_current_user, role_checker
from app.schemas.auth_schema import UserProfile
from app.services.device_service import DeviceService
from app.services.security_audit_service import SecurityAuditService

router = APIRouter()


class DeviceChangeRejection(BaseModel):
    """Request model for rejecting device change"""

    rejection_reason: str = Field(..., description="Reason for rejection")


class DeviceChangeRequestItem(BaseModel):
    """Device change request item"""

    request_id: str
    student_id: str
    reason: str
    risk_level: str
    requires_admin_approval: bool
    status: str
    requested_at: Any
    new_device_metadata: dict


@router.get("/device-change-requests", dependencies=[Depends(role_checker(["admin", "super_admin"]))])
async def list_device_change_requests(
    status: str | None = "pending", risk_level: str | None = None, limit: int = 50
):
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
    )


@router.post("/device-change-requests/{request_id}/approve")
async def approve_device_change_request(
    request_id: str,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
    )


@router.post("/device-change-requests/{request_id}/reject")
async def reject_device_change_request(
    request_id: str,
    rejection: DeviceChangeRejection,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
    )


@router.get("/students/{student_id}/device-history")
async def get_student_device_history(
    student_id: str,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    try:
        history = await DeviceService.get_device_history(student_id)
        return {"student_id": student_id, "device_history": history, "count": len(history)}
    except Exception as e:
        logger.error("get_student_device_history failed: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="Failed to retrieve device history.")


@router.get("/device-change-requests/stats")
async def get_device_change_stats(
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
    )
