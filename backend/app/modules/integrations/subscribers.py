"""Webhook delivery subscriber.

The outbox carries what happened; this turns it into a POST to whoever asked
to be told. One subscriber, every event type - a tenant registers an
endpoint for the events it cares about, and the rest is automatic.

The payload is signed with the endpoint's secret, so the receiver can prove
it came from us and was not altered in transit.
"""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.outbox import Outbox
from app.models.domain_event import DomainEventRecord
from app.services.integration_service import IntegrationService

logger = logging.getLogger(__name__)


@Outbox.register("*")
async def on_any_event(session: AsyncSession, event: DomainEventRecord) -> None:
    """Deliver the event to every endpoint that asked for it."""
    endpoints = await IntegrationService.endpoints_for_event(session, event.event_type)
    if not endpoints:
        return
    for endpoint in endpoints:
        try:
            await IntegrationService.deliver(
                session,
                endpoint=endpoint,
                event_type=event.event_type,
                payload={"event_id": event.id, **dict(event.payload or {})},
            )
        except Exception:
            logger.exception(
                "webhook delivery failed endpoint=%s event=%s",
                endpoint.id,
                event.event_type,
            )


def register() -> None:
    """Attach this module's handlers to the Outbox."""
    Outbox.register("*")(on_any_event)
