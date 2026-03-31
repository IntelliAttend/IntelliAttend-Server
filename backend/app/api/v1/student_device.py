"""
Student Device Management API
Endpoints for students to manage their device binding
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from google.cloud.firestore import FieldFilter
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
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/device/status", response_model=DeviceStatusResponse)
async def get_device_status(current_user: UserProfile = Depends(role_checker(["student"]))):
    """View current registered device information"""
    student_id = current_user.id

    try:
        # Get student document
        from app.core.firebase import db

        student_doc = await db.collection("students").document(student_id).get()

        if not student_doc.exists:
            return DeviceStatusResponse(
                registered_device_hash=None,
                device_metadata=None,
                change_count_6mo=0,
                rooted_warnings=0,
                last_verified=None,
            )

        student_data = student_doc.to_dict()
        metadata = student_data.get("device_metadata", {})

        return DeviceStatusResponse(
            registered_device_hash=student_data.get("registered_device_fingerprint"),
            device_metadata=metadata,
            change_count_6mo=metadata.get("change_count_6mo", 0),
            rooted_warnings=student_data.get("rooted_device_warnings", 0),
            last_verified=metadata.get("last_verified"),
        )

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/device/change-status")
async def get_device_change_status(current_user: UserProfile = Depends(role_checker(["student"]))):
    """Check status of pending device change request"""
    student_id = current_user.id

    try:
        from app.core.firebase import db

        # Get most recent pending request
        requests_query = (
            db.collection("device_change_requests")
            .where(filter=FieldFilter("student_id", "==", student_id))
            .where(filter=FieldFilter("status", "==", "pending"))
            .order_by("requested_at", direction="DESCENDING")
            .limit(1)
        )

        docs = []
        async for doc in requests_query.stream():
            docs.append(doc)

        if not docs:
            return {"has_pending": False, "message": "No pending device change requests"}

        request_data = docs[0].to_dict()
        return {
            "has_pending": True,
            "request_id": docs[0].id,
            "status": request_data["status"],
            "reason": request_data["reason"],
            "requested_at": request_data["requested_at"],
            "risk_assessment": request_data["risk_assessment"],
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/device/history", response_model=DeviceHistoryResponse)
async def get_device_history(current_user: UserProfile = Depends(role_checker(["student"]))):
    """Retrieve device change audit trail"""
    student_id = current_user.id

    try:
        history = await DeviceService.get_device_history(student_id)
        return DeviceHistoryResponse(history=history)

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
