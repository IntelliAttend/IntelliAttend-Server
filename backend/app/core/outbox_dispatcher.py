"""The outbox dispatcher - the background worker that retries failures.

Inline dispatch covers the critical path: when the office clicks "apply", the
student moves now. But inline dispatch can fail - the fee service is down, a
subscriber raised - and then the event stays pending.

This worker is what makes the outbox honest. It picks up the events that
failed or were never dispatched and tries again, with a backoff. Nothing is
lost, and nothing is applied twice (the subscribers are idempotent).

Register it with the runtime supervisor at startup:

    supervisor.register("outbox", dispatch_loop, interval=60,
                        owner="OutboxDispatcher")
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.models.domain_event import DomainEventRecord

logger = logging.getLogger(__name__)

# How long to wait before retrying, by attempt number.
BACKOFF_SECONDS = (30, 120, 600, 3600)

# An event that has failed this many times is parked for a human.
MAX_ATTEMPTS = 8


def next_attempt_at(attempts: int) -> datetime:
    """When an event with this many attempts should next be tried."""
    index = min(max(attempts - 1, 0), len(BACKOFF_SECONDS) - 1)
    return datetime.now(UTC) + timedelta(seconds=BACKOFF_SECONDS[index])


async def claim_pending(
    session: AsyncSession, *, limit: int = 50, now: datetime | None = None
) -> list[DomainEventRecord]:
    """The events that are due for another attempt."""
    moment = now or datetime.now(UTC)
    stmt = (
        select(DomainEventRecord)  # audit-exempt: cross-tenant claim under system_context + RLS
        .where(
            DomainEventRecord.status.in_(("pending", "failed")),
            DomainEventRecord.attempts < MAX_ATTEMPTS,
        )
        .order_by(DomainEventRecord.occurred_at)
        .limit(limit)
    )
    events = list((await session.execute(stmt)).scalars().all())
    due = []
    for event in events:
        if event.status == "failed" and event.attempts > 0:
            if next_attempt_at(event.attempts) > moment:
                continue
        due.append(event)
    return due


async def dispatch_once(*, limit: int = 50) -> dict:
    """One pass over the pending events.

    Returns what happened, so a health endpoint or a test can see it.
    """
    from app.core.outbox import Outbox
    from app.core.tenancy.context import system_context

    factory = get_session_factory()
    async with factory() as session:
        with system_context("outbox"):
            events = await claim_pending(session, limit=limit)
            if not events:
                return {"scanned": 0, "delivered": 0, "failed": 0, "skipped": 0}

            # Dispatch only the events that claim_pending actually selected.
            # Re-selecting the oldest pending/failed rows here lets a parked,
            # repeatedly failing event occupy every retry slot.
            result = await Outbox._dispatch_in(
                session, limit=limit, event_ids=[event.id for event in events]
            )
        await session.commit()
        return result


async def dispatch_loop(interval: int = 60) -> None:
    """The supervisor task: dispatch forever."""
    from app.core.time import utc_now

    logger.info("OutboxDispatcher started (interval=%ss)", interval)
    while True:
        try:
            result = await dispatch_once()
            if result.get("delivered") or result.get("failed"):
                logger.info(
                    "OutboxDispatcher pass: %s",
                    {k: v for k, v in result.items() if k != "errors"},
                )
        except Exception:
            logger.exception("OutboxDispatcher pass failed")
        import asyncio

        await asyncio.sleep(interval)


__all__ = [
    "BACKOFF_SECONDS",
    "MAX_ATTEMPTS",
    "claim_pending",
    "dispatch_loop",
    "dispatch_once",
    "next_attempt_at",
]


# ?? webhook delivery retries ???????????????????????????????????????????
# A webhook is an outbound call to somebody else's server, so it fails for
# reasons that have nothing to do with us: their server is down, their DNS
# is slow, they deployed a bad release. Those are worth retrying.
#
# The delivery row carries the attempt count, so the backoff is the same
# shape as the outbox's.

WEBHOOK_BACKOFF_SECONDS = (60, 300, 1800, 7200, 21600)
WEBHOOK_MAX_ATTEMPTS = 6


def webhook_next_attempt_at(attempts: int) -> datetime:
    """When a webhook delivery with this many attempts should be retried."""
    index = min(max(attempts - 1, 0), len(WEBHOOK_BACKOFF_SECONDS) - 1)
    return datetime.now(UTC) + timedelta(seconds=WEBHOOK_BACKOFF_SECONDS[index])


async def retry_webhooks(*, limit: int = 25) -> dict:
    """One pass over the webhook deliveries that are due for a retry."""
    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.integration import WebhookDelivery, WebhookEndpoint
    from app.services.integration_service import IntegrationService

    factory = get_session_factory()
    async with factory() as session:
        stmt = (
            scope_select(select(WebhookDelivery), WebhookDelivery)
            .where(
                WebhookDelivery.status == "failed",
                WebhookDelivery.attempt < WEBHOOK_MAX_ATTEMPTS,
            )
            .order_by(WebhookDelivery.created_at)
            .limit(limit)
        )
        deliveries = list((await session.execute(stmt)).scalars().all())

        retried = 0
        failed = 0
        for delivery in deliveries:
            if webhook_next_attempt_at(delivery.attempt) > datetime.now(UTC):
                continue
            endpoint = (
                await session.execute(
                    scope_select(
                        select(WebhookEndpoint).where(
                            WebhookEndpoint.id == delivery.endpoint_id
                        ),
                        WebhookEndpoint,
                    )
                )
            ).scalar_one_or_none()
            if endpoint is None or not endpoint.is_active:
                delivery.status = "abandoned"
                await session.flush()
                continue

            delivery.attempt += 1
            result = await IntegrationService.deliver(
                session,
                endpoint=endpoint,
                event_type=delivery.event_type,
                payload=dict(delivery.payload or {}),
            )
            if result.get("status") == "delivered":
                retried += 1
            else:
                failed += 1
        await session.commit()
        return {"scanned": len(deliveries), "retried": retried, "failed": failed}
