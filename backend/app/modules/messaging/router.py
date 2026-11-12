"""Messaging API - channels, the DND list and SMS.

  POST /api/v1/messaging/channels          set the channel for an event
  POST /api/v1/messaging/dnd               put a number on the DND list
  GET  /api/v1/messaging/dnd               list the DND numbers
  POST /api/v1/messaging/sms               send one SMS
  GET  /api/v1/messaging/campaigns/{id}    what happened to a campaign
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.services.messaging_service import MessagingError, MessagingService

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


class SmsSend(BaseModel):
    phone: str = Field(..., min_length=3, max_length=20)
    body: str = Field(..., min_length=1)
    event: str | None = Field(None, max_length=60)
    campaign_id: str | None = Field(None, max_length=60)
    recipient_user_id: str | None = Field(None, max_length=128)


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
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return {"items": await MessagingService.dnd_numbers(session)}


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
    except MessagingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/campaigns/{campaign_id}")
async def campaign_report(
    campaign_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.NOTIFICATION_VIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        return await MessagingService.campaign_report(session, campaign_id)
