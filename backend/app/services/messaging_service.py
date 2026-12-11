"""MessagingService - channels, DND and SMS delivery.

The incumbent sends SMS, runs bulk campaigns with a DND list, and logs every
delivery. We had app notifications only.

The design keeps the incumbent's behaviour without its lock-in:

  * a **channel** says which channel delivers which event, per scope - data,
    not code;
  * a **DND registry** means a bulk campaign skips a number without
    complaint;
  * the **delivery log** means a campaign can report "812 sent, 3 failed, 12
    skipped as DND";
  * the **gateway is an adapter** we own. A school with no gateway still
    gets app notifications; a school with one gets SMS on the same event.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any, Protocol

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select, stamp_instance
from app.models.messaging import DndEntry, NotificationChannel, SmsMessage

logger = logging.getLogger(__name__)

MAX_SMS_LENGTH = 160


class MessagingError(Exception):
    """Base class for messaging failures."""


class SmsGateway(Protocol):
    """What a gateway must do. One implementation ships; others plug in."""

    async def send(self, phone: str, body: str) -> dict[str, Any]:
        """Send one message. Returns at least {'status': 'sent'|'failed'}."""
        ...


class LoggedSmsGateway:
    """The built-in gateway: it logs instead of sending.

    A school with no SMS provider still gets a delivery log and a campaign
    report. The messages are simply not sent anywhere, and the log says so.
    """

    name = "logged"

    async def send(self, phone: str, body: str) -> dict[str, Any]:
        logger.info("[sms-logged] to=%s body=%s", phone, body)
        return {"status": "sent", "provider": self.name, "provider_message_id": None}


class MessagingService:
    """Stateless helpers over the messaging tables."""

    # ?? channels ???????????????????????????????????????????????
    @staticmethod
    async def set_channel(
        *,
        event: str,
        channel: str,
        scope_type: str = "institution",
        scope_id: str | None = None,
        is_enabled: bool = True,
        template_id: str | None = None,
        created_by: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        if session is not None:
            return await MessagingService._set_channel_in(
                session,
                event=event,
                channel=channel,
                scope_type=scope_type,
                scope_id=scope_id,
                is_enabled=is_enabled,
                template_id=template_id,
                created_by=created_by,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await MessagingService._set_channel_in(
                own,
                event=event,
                channel=channel,
                scope_type=scope_type,
                scope_id=scope_id,
                is_enabled=is_enabled,
                template_id=template_id,
                created_by=created_by,
            )
            await own.commit()
            return out

    @staticmethod
    async def _set_channel_in(
        session: AsyncSession,
        *,
        event: str,
        channel: str,
        scope_type: str,
        scope_id: str | None,
        is_enabled: bool,
        template_id: str | None,
        created_by: str | None,
    ) -> dict[str, Any]:
        stmt = scope_select(
            select(NotificationChannel).where(
                NotificationChannel.event == event,
                NotificationChannel.channel == channel,
                NotificationChannel.scope_type == scope_type,
            ),
            NotificationChannel,
        )
        if scope_id is not None:
            stmt = stmt.where(NotificationChannel.scope_id == scope_id)
        else:
            stmt = stmt.where(NotificationChannel.scope_id.is_(None))

        row = (await session.execute(stmt)).scalar_one_or_none()
        if row is None:
            row = NotificationChannel(
                event=event,
                channel=channel,
                scope_type=scope_type,
                scope_id=scope_id,
                is_enabled=is_enabled,
                template_id=template_id,
                created_by=created_by,
            )
            stamp_instance(row)
            session.add(row)
        else:
            row.is_enabled = is_enabled
            if template_id:
                row.template_id = template_id
        await session.flush()
        return {
            "id": row.id,
            "event": row.event,
            "channel": row.channel,
            "scope_type": row.scope_type,
            "scope_id": row.scope_id,
            "is_enabled": row.is_enabled,
        }

    @staticmethod
    async def list_channels(session: AsyncSession) -> list[dict[str, Any]]:
        """All channel rows for this tenant, for the admin channels screen."""
        stmt = scope_select(
            select(NotificationChannel), NotificationChannel
        ).order_by(NotificationChannel.event, NotificationChannel.channel)
        rows = (await session.execute(stmt)).scalars().all()
        return [
            {
                "id": row.id,
                "event": row.event,
                "channel": row.channel,
                "scope_type": row.scope_type,
                "scope_id": row.scope_id,
                "is_enabled": row.is_enabled,
            }
            for row in rows
        ]

    @staticmethod
    async def channels_for_event(
        session: AsyncSession,
        event: str,
        *,
        scope_chain: list[tuple[str, str | None]] | None = None,
    ) -> list[str]:
        """The channels that deliver an event, most specific scope first."""
        stmt = scope_select(
            select(NotificationChannel).where(
                NotificationChannel.event == event,
                NotificationChannel.is_enabled.is_(True),
            ),
            NotificationChannel,
        )
        rows = list((await session.execute(stmt)).scalars().all())
        if not rows:
            return []

        order = {"programme": 0, "department": 1, "campus": 2, "institution": 3}
        rows.sort(key=lambda r: order.get(r.scope_type, 4))

        seen: set[str] = set()
        channels: list[str] = []
        for row in rows:
            if row.channel in seen:
                continue
            seen.add(row.channel)
            channels.append(row.channel)
        return channels

    # ?? DND ????????????????????????????????????????????????????
    @staticmethod
    async def add_to_dnd(
        *,
        phone: str,
        reason: str | None = None,
        source: str | None = None,
        created_by: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        if session is not None:
            return await MessagingService._add_dnd_in(
                session, phone=phone, reason=reason, source=source, created_by=created_by
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await MessagingService._add_dnd_in(
                own, phone=phone, reason=reason, source=source, created_by=created_by
            )
            await own.commit()
            return out

    @staticmethod
    async def _add_dnd_in(
        session: AsyncSession,
        *,
        phone: str,
        reason: str | None,
        source: str | None,
        created_by: str | None,
    ) -> dict[str, Any]:
        normalised = MessagingService.normalise_phone(phone)
        existing = (
            await session.execute(
                scope_select(
                    select(DndEntry).where(DndEntry.phone == normalised),
                    DndEntry,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            existing.is_active = True
            existing.reason = reason or existing.reason
            await session.flush()
            return {"id": existing.id, "phone": normalised, "already_listed": True}

        entry = DndEntry(
            phone=normalised,
            reason=reason,
            source=source,
            is_active=True,
            created_by=created_by,
        )
        stamp_instance(entry)
        session.add(entry)
        await session.flush()
        return {"id": entry.id, "phone": normalised, "already_listed": False}

    @staticmethod
    async def is_on_dnd(session: AsyncSession, phone: str) -> bool:
        normalised = MessagingService.normalise_phone(phone)
        found = (
            await session.execute(
                scope_select(
                    select(DndEntry.id).where(
                        DndEntry.phone == normalised,
                        DndEntry.is_active.is_(True),
                    ),
                    DndEntry,
                )
            )
        ).scalar_one_or_none()
        return found is not None

    @staticmethod
    async def dnd_numbers(
        session: AsyncSession, phones: set[str] | None = None
    ) -> list[str]:
        stmt = scope_select(
            select(DndEntry.phone).where(DndEntry.is_active.is_(True)),
            DndEntry,
        )
        if phones is not None:
            stmt = stmt.where(DndEntry.phone.in_(phones) if phones else False)
        rows = (await session.execute(stmt)).scalars().all()
        return list(rows)

    # ?? sending ????????????????????????????????????????????????
    @staticmethod
    async def send_sms(
        *,
        phone: str,
        body: str,
        event: str | None = None,
        campaign_id: str | None = None,
        recipient_user_id: str | None = None,
        gateway: SmsGateway | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Send one SMS, logging the attempt.

        A number on the DND list is skipped, not failed - the difference
        matters when a campaign reports its numbers.
        """
        if session is not None:
            return await MessagingService._send_sms_in(
                session,
                phone=phone,
                body=body,
                event=event,
                campaign_id=campaign_id,
                recipient_user_id=recipient_user_id,
                gateway=gateway,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await MessagingService._send_sms_in(
                own,
                phone=phone,
                body=body,
                event=event,
                campaign_id=campaign_id,
                recipient_user_id=recipient_user_id,
                gateway=gateway,
            )
            await own.commit()
            return out

    @staticmethod
    async def _send_sms_in(
        session: AsyncSession,
        *,
        phone: str,
        body: str,
        event: str | None,
        campaign_id: str | None,
        recipient_user_id: str | None,
        gateway: SmsGateway | None,
    ) -> dict[str, Any]:
        normalised = MessagingService.normalise_phone(phone)
        text = (body or "").strip()

        if await MessagingService.is_on_dnd(session, normalised):
            # Logged, not silently dropped: a campaign reports "12 skipped as
            # DND" because every attempt is a row.
            message = SmsMessage(
                phone=normalised,
                body=(body or "").strip(),
                event=event,
                campaign_id=campaign_id,
                recipient_user_id=recipient_user_id,
                status="skipped_dnd",
                queued_at=datetime.now(UTC),
            )
            stamp_instance(message)
            session.add(message)
            await session.flush()
            logger.info("[sms] skipped (DND): %s", normalised)
            return {
                "status": "skipped_dnd",
                "phone": normalised,
                "id": message.id,
            }

        if not text:
            raise MessagingError("An SMS needs a body")

        message = SmsMessage(
            phone=normalised,
            body=text,
            event=event,
            campaign_id=campaign_id,
            recipient_user_id=recipient_user_id,
            status="queued",
            queued_at=datetime.now(UTC),
        )
        stamp_instance(message)
        session.add(message)
        await session.flush()

        active_gateway = gateway or LoggedSmsGateway()
        try:
            result = await active_gateway.send(normalised, text)
        except Exception as exc:
            message.status = "failed"
            message.error = f"{type(exc).__name__}: {exc}"
            message.failed_at = datetime.now(UTC)
            await session.flush()
            logger.warning("[sms] failed for %s: %s", normalised, exc)
            return {"id": message.id, "status": "failed", "phone": normalised}

        message.status = str(result.get("status") or "sent")
        message.provider = result.get("provider") or getattr(active_gateway, "name", None)
        message.provider_message_id = result.get("provider_message_id")
        message.segments = max(1, (len(text) + MAX_SMS_LENGTH - 1) // MAX_SMS_LENGTH)
        if message.status == "sent":
            message.sent_at = datetime.now(UTC)
        await session.flush()
        return {"id": message.id, "status": message.status, "phone": normalised}

    @staticmethod
    async def campaign_report(
        session: AsyncSession, campaign_id: str,
        user_ids: set[str] | None = None, phones: set[str] | None = None,
    ) -> dict[str, Any]:
        """What happened to a campaign: sent, failed, skipped.

        With an org-node scope, only attempts addressed to people inside the
        subtree are counted; phone-only rows are matched through their phone.
        """
        stmt = scope_select(
            select(SmsMessage.status).where(SmsMessage.campaign_id == campaign_id),
            SmsMessage,
        )
        if user_ids is not None or phones is not None:
            users = user_ids or set()
            numbers = phones or set()
            stmt = stmt.where(
                or_(
                    SmsMessage.recipient_user_id.in_(users) if users else False,
                    SmsMessage.phone.in_(numbers) if numbers else False,
                )
            )
        statuses = list((await session.execute(stmt)).scalars().all())
        counts: dict[str, int] = {}
        for status in statuses:
            counts[status] = counts.get(status, 0) + 1
        return {
            "campaign_id": campaign_id,
            "total": len(statuses),
            "sent": counts.get("sent", 0),
            "failed": counts.get("failed", 0),
            "skipped_dnd": counts.get("skipped_dnd", 0),
            "by_status": counts,
        }

    @staticmethod
    def normalise_phone(phone: str) -> str:
        """Digits only, with the country code as written.

        The country code belongs to the school (a setting), so the number is
        kept as dialled rather than guessed at here.
        """
        cleaned = "".join(ch for ch in str(phone or "") if ch.isdigit() or ch == "+")
        return cleaned.strip()


__all__ = [
    "LoggedSmsGateway",
    "MAX_SMS_LENGTH",
    "MessagingError",
    "MessagingService",
    "SmsGateway",
]
