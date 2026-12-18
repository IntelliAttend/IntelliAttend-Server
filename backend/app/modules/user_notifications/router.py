import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.scoped import request_scope, scoped_user_ids
from app.modules.user_notifications.schemas import (
    SendUserNotificationRequest,
    SendUserNotificationResponse,
)
from app.modules.user_notifications.service import UserNotificationService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v2/admin/notifications", tags=["Admin: User Notifications"])


@router.get("")
async def list_notifications(
    request: Request,
    limit: int = Query(100, ge=1, le=500),
    ctx: AuthContext = Depends(authorize()),
):
    """Admin notification list; X-Org-Unit narrows it to the node's people."""
    from app.core.tenancy.context import get_required_tenant

    user_ids = None
    tctx = get_required_tenant()
    if tctx is not None and tctx.tenant_id:
        factory = get_session_factory()
        async with factory() as session:
            resource_ids = await request_scope(session, request, ctx)
            user_ids = await scoped_user_ids(session, tctx.tenant_id, resource_ids)
    return {"items": await UserNotificationService.list_for_scope(user_ids, limit)}


@router.post(
    "/user/{user_id}",
    response_model=SendUserNotificationResponse,
    status_code=status.HTTP_201_CREATED,
)
async def send_user_notification(
    user_id: str,
    body: SendUserNotificationRequest,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_SEND])),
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
