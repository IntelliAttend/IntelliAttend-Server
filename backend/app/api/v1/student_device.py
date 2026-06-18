"""
Student Device Management API
Endpoints for students to manage their device binding
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.core.security import role_checker
from app.schemas.auth_schema import UserProfile
from app.services.device_service import DeviceService
from app.services.security_audit_service import SecurityAuditService

router = APIRouter()


class DeviceChangeRequest(BaseModel):
    """Request model for device change"""

    new_device_fingerprint: str = Field(..., description="New device ID (composite fingerprint)")
    new_device_metadata: dict[str, str] = Field(
        ..., description="Device metadata (model, OS, version)"
    )
    reason: str = Field(..., description="Reason for device change")


class DeviceChangeResponse(BaseModel):
    """Response for device change request"""

    request_id: str
    status: str  # "approved" | "pending"
    requires_admin: bool
    message: str


class DeviceStatusResponse(BaseModel):
    """Response for device status query"""

    registered_device_hash: str | None
    device_metadata: dict[str, Any] | None
    change_count_6mo: int
    rooted_warnings: int
    last_verified: str | None


class DeviceHistoryResponse(BaseModel):
    """Response for device history"""

    history: list[dict]


@router.post("/device/request-change", response_model=DeviceChangeResponse)
async def request_device_change(
    request: DeviceChangeRequest, current_user: UserProfile = Depends(role_checker(["student"]))
):
    """
    Student initiates a device change request
    Auto-approves low-risk changes, queues high-risk for admin approval
    """
    student_id = current_user.id

    try:
        result = await DeviceService.create_device_change_request(
            student_id=student_id,
            new_device_fingerprint=request.new_device_fingerprint,
            new_device_metadata=request.new_device_metadata,
            reason=request.reason,
        )

        # Log event
        await SecurityAuditService.log_event(
            event_type=SecurityAuditService.DEVICE_CHANGE_REQUESTED,
            student_id=student_id,
            metadata={
                "request_id": result["request_id"],
                "requires_admin": result["requires_admin"],
            },
        )

        return DeviceChangeResponse(**result)

    except Exception as e:
        logger.error("request_device_change failed: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="Failed to process device change request.")


@router.get("/device/status", response_model=DeviceStatusResponse)
async def get_device_status(current_user: UserProfile = Depends(role_checker(["student"]))):
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
    )


@router.get("/device/change-status")
async def get_device_change_status(current_user: UserProfile = Depends(role_checker(["student"]))):
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail={"error": "not_implemented", "message": "This endpoint has not been migrated to PostgreSQL yet"},
    )


@router.get("/device/history", response_model=DeviceHistoryResponse)
async def get_device_history(current_user: UserProfile = Depends(role_checker(["student"]))):
    """Retrieve device change audit trail"""
    student_id = current_user.id

    try:
        history = await DeviceService.get_device_history(student_id)
        return DeviceHistoryResponse(history=history)

    except Exception as e:
        logger.error("get_device_history failed: %s", str(e)[:200])
        raise HTTPException(status_code=500, detail="Failed to retrieve device history.")
