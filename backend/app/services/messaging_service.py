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

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select, stamp_instance
from app.core.time import utc_now
from app.models.messaging import (
    DndEntry,
    EmailMessage,
    NotificationChannel,
    SmsMessage,
    WhatsappMessage,
)

logger = logging.getLogger(__name__)

MAX_SMS_LENGTH = 160


class MessagingError(Exception):
    """Base class for messaging failures."""


# ── Communication settings (super-admin set, institution enforced) ────
#
# Two levels decide what an institution may send:
#   * the platform (super admin) flips channels and monthly quotas per
#     institution — stored in institution_modules.config["communication"]
#     on the notifications row, falling back to the plan's quota defaults;
#   * the institution admin then works inside that allowance. Every send
#     path checks it here, in service code, never only in the UI.
# No config row means today's behaviour: every channel on, unlimited.

COMMUNICATION_CHANNELS = ("whatsapp", "sms", "email", "app")

QUOTA_RESOURCE_BY_CHANNEL = {
    "whatsapp": "whatsapp_messages",
    "sms": "sms_messages",
    "email": "email_messages",
}

_COUNTED_STATUSES = ("queued", "sent", "delivered")

_COMMUNICATION_CONFIG_MODULE = "notifications"
_COMMUNICATION_CONFIG_KEY = "communication"


class CommunicationBlockedError(MessagingError):
    """The platform's Communication settings stop this send.

    ``reason`` is ``channel_disabled`` or ``quota_exceeded``; routers map
    them to 403s with the same ``error_code`` shape as ``QUOTA_EXCEEDED``
    in ``app.core.tenancy.quotas``.
    """

    def __init__(
        self,
        reason: str,
        *,
        channel: str,
        limit: int | None = None,
        used: int | None = None,
    ):
        super().__init__(reason)
        self.reason = reason
        self.channel = channel
        self.limit = limit
        self.used = used


def merge_communication_config(inst_config: dict | None, plan_quotas: dict) -> dict[str, Any]:
    """Effective settings: institution override → plan default → unlimited/on.

    Pure, so precedence is unit-testable without a database.
    """
    raw = (inst_config or {}).get(_COMMUNICATION_CONFIG_KEY) or {}
    raw_channels = raw.get("channels") or {}
    raw_quotas = raw.get("quotas") or {}

    channels = {
        name: bool(raw_channels[name]) if name in raw_channels else True
        for name in COMMUNICATION_CHANNELS
    }
    quotas: dict[str, int | None] = {}
    for resource in QUOTA_RESOURCE_BY_CHANNEL.values():
        override = raw_quotas.get(resource)
        if isinstance(override, bool):  # bool is an int subclass; never a quota
            override = None
        if isinstance(override, int) and override >= 0:
            quotas[resource] = override
        else:
            plan_value = (plan_quotas or {}).get(resource)
            quotas[resource] = (
                plan_value
                if isinstance(plan_value, int) and not isinstance(plan_value, bool)
                else None
            )
    return {"channels": channels, "quotas": quotas}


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


class EmailGateway(Protocol):
    """What an email gateway must do, mirroring ``SmsGateway``."""

    async def send(self, recipient: str, subject: str, body: str) -> dict[str, Any]:
        """Send one email. Returns at least {'status': 'sent'|'failed'}."""
        ...


class SmtpEmailGateway:
    """The built-in email gateway: SMTP via ``email_utils.send_email``."""

    name = "smtp"

    async def send(self, recipient: str, subject: str, body: str) -> dict[str, Any]:
        import html as _html

        from app.utils.email_utils import send_email

        html_body = (
            body
            if "<html" in body.lower()
            else f"<html><body><p>{_html.escape(body).replace(chr(10), '<br>')}</p></body></html>"
        )
        sent = await send_email(recipient, subject, html_body)
        return {
            "status": "sent" if sent else "failed",
            "provider": self.name,
            "provider_message_id": None,
        }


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

    # ── Communication settings (platform allowance) ───────────────────

    @staticmethod
    def current_tenant_id() -> str | None:
        from app.core.tenancy.context import get_required_tenant

        tctx = get_required_tenant()
        return tctx.tenant_id if tctx is not None else None

    @staticmethod
    async def effective_communication_settings(
        session: AsyncSession, institution_id: str
    ) -> dict[str, Any]:
        """Channels + monthly quotas in force for one institution."""
        from app.core.tenancy.plan_catalog import effective_plan
        from app.core.tenancy.quotas import _plan_for
        from app.models.institution_module import InstitutionModule

        row = (
            await session.execute(
                select(InstitutionModule.config).where(
                    InstitutionModule.institution_id == institution_id,
                    InstitutionModule.module_code == _COMMUNICATION_CONFIG_MODULE,
                )
            )
        ).scalar_one_or_none()
        plan = await effective_plan(session, await _plan_for(session, institution_id))
        return merge_communication_config(row, plan.get("quotas") or {})

    @staticmethod
    async def monthly_usage(session: AsyncSession, institution_id: str) -> dict[str, int]:
        """Counted sends this calendar month (UTC), per channel."""
        month_start = utc_now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        models = {
            "sms": SmsMessage,
            "whatsapp": WhatsappMessage,
            "email": EmailMessage,
        }
        usage: dict[str, int] = {}
        for channel, model in models.items():
            count = (
                await session.execute(
                    select(func.count())
                    .select_from(model)
                    .where(
                        model.institution_id == institution_id,
                        model.queued_at >= month_start,
                        model.status.in_(_COUNTED_STATUSES),
                    )
                )
            ).scalar_one()
            usage[channel] = int(count)
        usage["app"] = 0  # in-app delivery is not metered
        return usage

    @staticmethod
    async def communication_status(
        session: AsyncSession, institution_id: str
    ) -> dict[str, Any]:
        """Effective settings + this month's usage, for status screens."""
        settings = await MessagingService.effective_communication_settings(
            session, institution_id
        )
        usage = await MessagingService.monthly_usage(session, institution_id)
        return {
            "channels": {
                channel: {
                    "enabled": settings["channels"][channel],
                    "quota_resource": QUOTA_RESOURCE_BY_CHANNEL.get(channel),
                    "limit": settings["quotas"].get(
                        QUOTA_RESOURCE_BY_CHANNEL.get(channel, "")
                    ),
                    "used_this_month": usage.get(channel, 0),
                }
                for channel in COMMUNICATION_CHANNELS
            }
        }

    @staticmethod
    async def assert_can_send(
        session: AsyncSession,
        institution_id: str,
        channel: str,
        *,
        quota_exempt: bool = False,
    ) -> None:
        """Raise ``CommunicationBlockedError`` when the allowance is spent.

        Channel-enabled is always enforced; the monthly quota is skipped
        only for auth-critical sends the caller marks ``quota_exempt``
        (guardian OTP — an exhausted marketing quota must not block an
        admission).
        """
        settings = await MessagingService.effective_communication_settings(
            session, institution_id
        )
        if not settings["channels"].get(channel, True):
            raise CommunicationBlockedError("channel_disabled", channel=channel)
        if quota_exempt:
            return
        resource = QUOTA_RESOURCE_BY_CHANNEL.get(channel)
        limit = settings["quotas"].get(resource) if resource else None
        if limit is None:
            return
        used = (await MessagingService.monthly_usage(session, institution_id))[channel]
        if used >= limit:
            raise CommunicationBlockedError(
                "quota_exceeded", channel=channel, limit=limit, used=used
            )

    @staticmethod
    async def set_communication_settings(
        session: AsyncSession,
        *,
        institution_id: str,
        channels: dict[str, bool] | None = None,
        quotas: dict[str, int | None] | None = None,
    ) -> dict[str, Any]:
        """Super-admin write path: merge into the notifications module row.

        Caller commits. Returns the effective settings after the write.
        Unknown channels/resources and negative quotas are rejected so a
        typo cannot silently widen an institution's allowance.
        """
        from app.models.institution_module import InstitutionModule

        for name in channels or {}:
            if name not in COMMUNICATION_CHANNELS:
                raise MessagingError(f"Unknown communication channel: {name}")
        for resource, value in (quotas or {}).items():
            if resource not in QUOTA_RESOURCE_BY_CHANNEL.values():
                raise MessagingError(f"Unknown communication quota resource: {resource}")
            if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
                raise MessagingError(f"Invalid quota for {resource}: {value!r}")

        row = (
            await session.execute(
                select(InstitutionModule).where(
                    InstitutionModule.institution_id == institution_id,
                    InstitutionModule.module_code == _COMMUNICATION_CONFIG_MODULE,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            row = InstitutionModule(
                institution_id=institution_id,
                module_code=_COMMUNICATION_CONFIG_MODULE,
                access_mode="disabled",
                enabled=False,
                config={},
            )
            session.add(row)
            await session.flush()

        config = dict(row.config or {})
        comm = dict(config.get(_COMMUNICATION_CONFIG_KEY) or {})
        if channels is not None:
            comm_channels = dict(comm.get("channels") or {})
            comm_channels.update({k: bool(v) for k, v in channels.items()})
            comm["channels"] = comm_channels
        if quotas is not None:
            comm_quotas = dict(comm.get("quotas") or {})
            for resource, value in quotas.items():
                if value is None:
                    comm_quotas.pop(resource, None)
                else:
                    comm_quotas[resource] = value
            comm["quotas"] = comm_quotas
        config[_COMMUNICATION_CONFIG_KEY] = comm
        row.config = config
        await session.flush()
        return await MessagingService.effective_communication_settings(
            session, institution_id
        )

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
        quota_exempt: bool = False,
    ) -> dict[str, Any]:
        """Send one SMS, logging the attempt.

        A number on the DND list is skipped, not failed - the difference
        matters when a campaign reports its numbers. The institution's
        Communication allowance is enforced first (channel on, quota left)
        unless ``quota_exempt`` — auth codes pass True so an exhausted
        quota cannot block them; a platform-disabled channel still stops
        every send.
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
                quota_exempt=quota_exempt,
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
                quota_exempt=quota_exempt,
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
        quota_exempt: bool = False,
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

        tenant_id = MessagingService.current_tenant_id()
        if tenant_id is not None:
            await MessagingService.assert_can_send(
                session, tenant_id, "sms", quota_exempt=quota_exempt
            )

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
    async def send_email(
        *,
        recipient: str,
        subject: str,
        body: str,
        event: str | None = None,
        campaign_id: str | None = None,
        recipient_user_id: str | None = None,
        gateway: EmailGateway | None = None,
        session: AsyncSession | None = None,
        quota_exempt: bool = False,
    ) -> dict[str, Any]:
        """Send one email, logging the attempt like SMS does.

        Enforces the institution's Communication allowance (email channel
        on, monthly quota left) unless ``quota_exempt``.
        """
        if session is not None:
            return await MessagingService._send_email_in(
                session,
                recipient=recipient,
                subject=subject,
                body=body,
                event=event,
                campaign_id=campaign_id,
                recipient_user_id=recipient_user_id,
                gateway=gateway,
                quota_exempt=quota_exempt,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await MessagingService._send_email_in(
                own,
                recipient=recipient,
                subject=subject,
                body=body,
                event=event,
                campaign_id=campaign_id,
                recipient_user_id=recipient_user_id,
                gateway=gateway,
                quota_exempt=quota_exempt,
            )
            await own.commit()
            return out

    @staticmethod
    async def _send_email_in(
        session: AsyncSession,
        *,
        recipient: str,
        subject: str,
        body: str,
        event: str | None,
        campaign_id: str | None,
        recipient_user_id: str | None,
        gateway: EmailGateway | None,
        quota_exempt: bool = False,
    ) -> dict[str, Any]:
        address = (recipient or "").strip()
        text = (body or "").strip()
        if not address or "@" not in address:
            raise MessagingError("An email needs a valid recipient")
        if not (subject or "").strip():
            raise MessagingError("An email needs a subject")
        if not text:
            raise MessagingError("An email needs a body")

        tenant_id = MessagingService.current_tenant_id()
        if tenant_id is not None:
            await MessagingService.assert_can_send(
                session, tenant_id, "email", quota_exempt=quota_exempt
            )

        message = EmailMessage(
            recipient=address,
            subject=subject.strip()[:300],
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

        active_gateway = gateway or SmtpEmailGateway()
        try:
            result = await active_gateway.send(address, subject.strip(), text)
        except Exception as exc:
            message.status = "failed"
            message.error = f"{type(exc).__name__}: {exc}"
            message.failed_at = datetime.now(UTC)
            await session.flush()
            logger.warning("[email] failed for %s: %s", address, exc)
            return {"id": message.id, "status": "failed", "recipient": address}

        message.status = str(result.get("status") or "sent")
        message.provider = result.get("provider") or getattr(active_gateway, "name", None)
        message.provider_message_id = result.get("provider_message_id")
        if message.status == "sent":
            message.sent_at = datetime.now(UTC)
        await session.flush()
        return {"id": message.id, "status": message.status, "recipient": address}

    @staticmethod
    async def log_whatsapp_message(
        *,
        phone: str,
        body: str,
        event: str | None = None,
        campaign_id: str | None = None,
        recipient_user_id: str | None = None,
        status: str = "sent",
        error: str | None = None,
        provider: str = "openwa",
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Record one WhatsApp attempt in ``whatsapp_messages``.

        Parity with the SMS log: quota counting and campaign reports read
        these rows. Only counted statuses consume quota.
        """
        now = datetime.now(UTC)

        async def _log_in(db: AsyncSession) -> dict[str, Any]:
            message = WhatsappMessage(
                phone=MessagingService.normalise_phone(phone),
                body=body,
                event=event,
                campaign_id=campaign_id,
                recipient_user_id=recipient_user_id,
                status=status,
                provider=provider,
                error=error,
                queued_at=now,
                sent_at=now if status == "sent" else None,
                failed_at=now if status == "failed" else None,
            )
            stamp_instance(message)
            db.add(message)
            await db.flush()
            return {"id": message.id, "status": status}

        if session is not None:
            return await _log_in(session)
        factory = get_session_factory()
        async with factory() as own:
            out = await _log_in(own)
            await own.commit()
            return out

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
    "COMMUNICATION_CHANNELS",
    "CommunicationBlockedError",
    "EmailGateway",
    "LoggedSmsGateway",
    "MAX_SMS_LENGTH",
    "MessagingError",
    "MessagingService",
    "QUOTA_RESOURCE_BY_CHANNEL",
    "SmsGateway",
    "SmtpEmailGateway",
    "merge_communication_config",
]
