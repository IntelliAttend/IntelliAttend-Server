import logging

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.rbac.clearance import ClearanceContext, verify_clearance_axis
from app.modules.user_notifications.schemas import (
    SendUserNotificationRequest,
    SendUserNotificationResponse,
)
from app.modules.user_notifications.service import UserNotificationService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v2/admin/notifications", tags=["Admin: User Notifications"])


@router.post(
    "/user/{user_id}",
    response_model=SendUserNotificationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def send_user_notification(
    user_id: str,
    body: SendUserNotificationRequest,
    ctx: ClearanceContext = Depends(
        verify_clearance_axis(
            required_axis=["infra", "academic"],
            required_scopes=["notifications:write"],
            min_clearance=2,
        )
    ),
):
    success, result = await UserNotificationService.send_to_user(
        admin_uid=ctx.uid,
        user_id=user_id,
        title=body.title,
        body=body.body,
        priority=body.priority,
        notification_type=body.notification_type,
        requires_acknowledgement=body.requires_acknowledgement,
        severity=body.severity,
    )

    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND
            if "not found" in result
            else status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=result,
        )

    return SendUserNotificationResponse(
        success=True,
        notification_id=result,
        message="Notification sent successfully",
    )
