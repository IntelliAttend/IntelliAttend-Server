"""Messaging API - channels, the DND list and SMS.

  POST /api/v1/messaging/channels          set the channel for an event
  POST /api/v1/messaging/dnd               put a number on the DND list
  GET  /api/v1/messaging/dnd               list the DND numbers
  POST /api/v1/messaging/sms               send one SMS
  GET  /api/v1/messaging/campaigns/{id}    what happened to a campaign
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.core.tenancy.scoped import (
    request_scope,
    scoped_user_ids,
    scoped_user_phones,
)
from app.services.messaging_service import (
    CommunicationBlockedError,
    MessagingError,
    MessagingService,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/messaging", tags=["Messaging"])


class ChannelSet(BaseModel):
    event: str = Field(..., min_length=1, max_length=60)
    channel: str = Field(..., min_length=1, max_length=20)
    scope_type: str = Field("institution", max_length=20)
    scope_id: str | None = Field(None, max_length=40)
    is_enabled: bool = True
    template_id: str | None = Field(None, max_length=80)


class DndAdd(BaseModel):
    phone: str = Field(..., min_length=3, max_length=20)
    reason: str | None = Field(None, max_length=120)
    source: str | None = Field(None, max_length=60)


def _blocked_http(exc: CommunicationBlockedError) -> HTTPException:
    """Map a platform-allowance block to the standard 403 error shape."""
    code = "CHANNEL_DISABLED" if exc.reason == "channel_disabled" else "QUOTA_EXCEEDED"
    message = (
        f"The {exc.channel} channel is turned off for this institution by the platform."
        if exc.reason == "channel_disabled"
        else f"This month's {exc.channel} quota is used up ({exc.used}/{exc.limit})."
    )
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "error_code": code,
            "channel": exc.channel,
            "limit": exc.limit,
            "used": exc.used,
            "message": message,
        },
    )


class EmailSend(BaseModel):
    recipient: str = Field(..., min_length=3, max_length=320)
    subject: str = Field(..., min_length=1, max_length=300)
    body: str = Field(..., min_length=1)
    event: str | None = Field(None, max_length=60)
    campaign_id: str | None = Field(None, max_length=60)
    recipient_user_id: str | None = Field(None, max_length=128)


class SmsSend(BaseModel):
    phone: str = Field(..., min_length=3, max_length=20)
    body: str = Field(..., min_length=1)
    event: str | None = Field(None, max_length=60)
    campaign_id: str | None = Field(None, max_length=60)
    recipient_user_id: str | None = Field(None, max_length=128)


@router.get("/channels")
async def list_channels(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await MessagingService.list_channels(session)}


@router.post("/channels")
async def set_channel(
    body: ChannelSet,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_SEND])),
):
    try:
        return await MessagingService.set_channel(
            event=body.event,
            channel=body.channel,
            scope_type=body.scope_type,
            scope_id=body.scope_id,
            is_enabled=body.is_enabled,
            template_id=body.template_id,
            created_by=ctx.user_id,
        )
    except MessagingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/dnd")
async def add_dnd(
    body: DndAdd,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_SEND])),
):
    try:
        return await MessagingService.add_to_dnd(
            phone=body.phone,
            reason=body.reason,
            source=body.source,
            created_by=ctx.user_id,
        )
    except MessagingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/dnd")
async def list_dnd(
    request: Request,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_VIEW])),
):
    from app.core.tenancy.context import get_required_tenant

    phones = None
    tctx = get_required_tenant()
    if tctx is not None and tctx.tenant_id:
        factory = get_session_factory()
        async with factory() as session:
            resource_ids = await request_scope(session, request, ctx)
            user_ids = await scoped_user_ids(session, tctx.tenant_id, resource_ids)
            phones = await scoped_user_phones(session, tctx.tenant_id, user_ids)
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await MessagingService.dnd_numbers(session, phones=phones)}


@router.post("/sms")
async def send_sms(
    body: SmsSend,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_SEND])),
):
    try:
        return await MessagingService.send_sms(
            phone=body.phone,
            body=body.body,
            event=body.event,
            campaign_id=body.campaign_id,
            recipient_user_id=body.recipient_user_id or ctx.user_id,
        )
    except CommunicationBlockedError as exc:
        raise _blocked_http(exc) from exc
    except MessagingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/email")
async def send_email(
    body: EmailSend,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_SEND])),
):
    try:
        return await MessagingService.send_email(
            recipient=body.recipient,
            subject=body.subject,
            body=body.body,
            event=body.event,
            campaign_id=body.campaign_id,
            recipient_user_id=body.recipient_user_id or ctx.user_id,
        )
    except CommunicationBlockedError as exc:
        raise _blocked_http(exc) from exc
    except MessagingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/status")
async def communication_status(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_VIEW])),
):
    """Effective Communication allowance + gateway readiness for this tenant."""
    from app.core.config import settings
    from app.core.tenancy.context import get_required_tenant

    tctx = get_required_tenant()
    tenant_id = tctx.tenant_id if tctx is not None else None
    if not tenant_id:
        raise HTTPException(status_code=400, detail="Tenant context missing.")
    factory = get_session_factory()
    async with factory() as session:
        status_payload = await MessagingService.communication_status(session, tenant_id)
    return {
        **status_payload,
        "gateways": {
            "whatsapp": "openwa" if settings.OPENWA_ENABLED else "disabled",
            "sms": "logged",
            "email": (
                "smtp"
                if settings.SMTP_USER and settings.SMTP_PASSWORD
                else "not_configured"
            ),
            "app": "fcm",
        },
    }


@router.get("/campaigns/{campaign_id}")
async def campaign_report(
    request: Request,
    campaign_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_VIEW])),
):
    from app.core.tenancy.context import get_required_tenant

    user_ids = phones = None
    tctx = get_required_tenant()
    if tctx is not None and tctx.tenant_id:
        factory = get_session_factory()
        async with factory() as session:
            resource_ids = await request_scope(session, request, ctx)
            user_ids = await scoped_user_ids(session, tctx.tenant_id, resource_ids)
            phones = await scoped_user_phones(session, tctx.tenant_id, user_ids)
    factory = get_session_factory()
    async with factory() as session:
        return await MessagingService.campaign_report(
            session, campaign_id, user_ids=user_ids, phones=phones
        )
