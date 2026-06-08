"""
Admin Device Management API
Endpoints for administrators to manage device change requests
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from google.cloud.firestore import FieldFilter
from pydantic import BaseModel, Field

from app.core.firebase import db
from app.core.security import role_checker
from app.schemas.auth_schema import UserProfile
from app.services.device_service import DeviceService
from app.services.security_audit_service import SecurityAuditService

router = APIRouter()


class DeviceChangeApproval(BaseModel):
    """Request model for approving device change"""

    admin_id: str = Field(default="", description="Deprecated: ignored, uses authenticated user ID")


class DeviceChangeRejection(BaseModel):
    """Request model for rejecting device change"""

    admin_id: str = Field(default="", description="Deprecated: ignored, uses authenticated user ID")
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


@router.get("/device-change-requests")
async def list_device_change_requests(
    request_status: str | None = "pending",
    risk_level: str | None = None,
    limit: int = 50,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """
    List device change requests

    Query params:
    - status: pending | approved | rejected (default: pending)
    - risk_level: LOW | MEDIUM | HIGH (optional filter)
    - limit: max number of results (default: 50)
    """
    try:
        query = db.collection("device_change_requests")

        if request_status:
            query = query.where(filter=FieldFilter("status", "==", request_status))

        query = query.order_by("requested_at", direction="DESCENDING").limit(limit)

        docs = query.stream()
        requests = []

        async for doc in docs:
            data = doc.to_dict()

            # Filter by risk level if specified
            if risk_level and data.get("risk_assessment", {}).get("risk_level") != risk_level:
                continue

            requests.append(
                {
                    "request_id": doc.id,
                    "student_id": data.get("student_id"),
                    "reason": data.get("reason"),
                    "risk_assessment": data.get("risk_assessment"),
                    "status": data.get("status"),
                    "requested_at": data.get("requested_at"),
                    "new_device_metadata": data.get("new_device_metadata"),
                    "resolved_at": data.get("resolved_at"),
                    "resolved_by": data.get("resolved_by"),
                }
            )

        return {"requests": requests, "count": len(requests)}

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/device-change-requests/{request_id}/approve")
async def approve_device_change_request(
    request_id: str,
    approval: DeviceChangeApproval,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Approve a device change request (uses authenticated user identity)"""
    try:
        success = await DeviceService.approve_device_change(
            request_id=request_id, admin_id=current_user.id
        )

        # Get request details for logging
        request_doc = await db.collection("device_change_requests").document(request_id).get()
        if request_doc.exists:
            request_data = request_doc.to_dict()

            await SecurityAuditService.log_event(
                event_type=SecurityAuditService.DEVICE_CHANGE_APPROVED,
                student_id=request_data.get("student_id"),
                metadata={"request_id": request_id, "approved_by": current_user.id},
                severity="INFO",
            )

        return {
            "success": True,
            "message": "Device change approved successfully",
            "request_id": request_id,
        }

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/device-change-requests/{request_id}/reject")
async def reject_device_change_request(
    request_id: str,
    rejection: DeviceChangeRejection,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Reject a device change request (uses authenticated user identity)"""
    try:
        success = await DeviceService.reject_device_change(
            request_id=request_id,
            admin_id=current_user.id,
            rejection_reason=rejection.rejection_reason,
        )

        # Get request details for logging
        request_doc = await db.collection("device_change_requests").document(request_id).get()
        if request_doc.exists:
            request_data = request_doc.to_dict()

            await SecurityAuditService.log_event(
                event_type=SecurityAuditService.DEVICE_CHANGE_REJECTED,
                student_id=request_data.get("student_id"),
                metadata={
                    "request_id": request_id,
                    "rejected_by": current_user.id,
                    "reason": rejection.rejection_reason,
                },
                severity="INFO",
            )

        return {"success": True, "message": "Device change rejected", "request_id": request_id}

    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/students/{student_id}/device-history")
async def get_student_device_history(
    student_id: str,
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """View device audit trail for a specific student"""
    try:
        history = await DeviceService.get_device_history(student_id)

        return {"student_id": student_id, "device_history": history, "count": len(history)}

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/device-change-requests/stats")
async def get_device_change_stats(
    current_user: UserProfile = Depends(role_checker(["admin", "super_admin"])),
):
    """Dashboard metrics for device change requests"""
    try:
        # Get counts for each status
        pending_count = 0
        approved_count = 0
        rejected_count = 0
        auto_approved_count = 0

        async for doc in db.collection("device_change_requests").where(filter=FieldFilter("status", "==", "pending")).stream():
            pending_count += 1

        async for doc in db.collection("device_change_requests").where(filter=FieldFilter("status", "==", "approved")).stream():
            approved_count += 1

        async for doc in db.collection("device_change_requests").where(filter=FieldFilter("status", "==", "rejected")).stream():
            rejected_count += 1

        async for doc in db.collection("device_change_requests").where(filter=FieldFilter("status", "==", "approved")).where(filter=FieldFilter("resolved_by", "==", "SYSTEM_AUTO_APPROVE")).stream():
            auto_approved_count += 1

        manual_approved_count = approved_count - auto_approved_count

        return {
            "pending": pending_count,
            "approved": approved_count,
            "rejected": rejected_count,
            "auto_approved": auto_approved_count,
            "manual_approved": manual_approved_count,
            "total": pending_count + approved_count + rejected_count,
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
