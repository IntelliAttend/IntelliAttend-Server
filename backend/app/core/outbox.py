"""Outbox - the transactional event bus for cross-module effects.

Two event systems live in this codebase, and they do different jobs:

``app.core.events.EventBus``
    In-process, fire-and-forget. Session and attendance lifecycle events on
    the hot path. Listeners are called inline; nothing is persisted; a
    listener that raises is logged and ignored.

``app.core.outbox.Outbox``
    Durable. A state change and the *intent* to change other things are
    written in one transaction, then delivered afterwards. Used for the
    effects that must not be lost - admission committed, promotion applied,
    promotion applied, absence recorded.

Why the outbox for the spine
----------------------------
A student is admitted. Five things must happen: the fee template is applied,
a seat is reserved, an ID-card request is raised, the onboarding checklist
opens, the guardian is told.

If those five calls sit in the request handler, then:

  * a failure half way leaves the student admitted but not enrolled;
  * a caller who forgets one call leaves a silent inconsistency;
  * the same logic has to be written again wherever an admission happens.

So the state change and the intent are committed together, and a dispatcher
delivers the intent:

    async with session:
        admission = Admission(...)
        session.add(admission)
        await Outbox.publish(
            session,
            event_type="admission.committed",
            aggregate_type="admission",
            aggregate_id=admission.id,
            payload={...},
        )
        await session.commit()      # the event is committed with the row

    await Outbox.dispatch_pending()

Guarantees
----------
* **Atomic with the state change.** The event row is in the same transaction
  as the thing that happened. Either both land or neither does.
* **At-least-once delivery.** The dispatcher may deliver twice (a crash after
  delivering but before marking published). Subscribers must be idempotent;
  ``dedupe_key`` exists for exactly that.
* **Tenant scoped.** Every event carries ``institution_id`` and is read
  through ``scope_select``.
* **Never silently dropped.** A failing subscriber records the error and the
  attempt count on the event row; the event stays pending.

Usage
-----
    # in the caller's transaction
    await Outbox.publish(
        session,
        event_type="admission.committed",
        aggregate_type="admission",
        aggregate_id=admission.id,
        payload={"student_name": "..."},
        dedupe_key=f"admission.committed:{admission.id}",
    )
    await session.commit()

    # afterwards, by a worker or inline
    await Outbox.dispatch_pending()

Registering a handler::

    @Outbox.register("admission.committed")
    async def apply_fee_template(session, event):
        ...
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any, Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select, stamp_instance
from app.models.domain_event import DomainEventRecord

logger = logging.getLogger(__name__)

# An inline handler that hangs (e.g. a slow external call) must not hold the
# caller's HTTP transaction open for minutes; the event is marked failed and
# retried by OutboxDispatcher instead.
HANDLER_TIMEOUT_SECONDS = 15.0

# event_type -> list of handlers
_HANDLERS: dict[str, list[Callable[[AsyncSession, DomainEventRecord], Awaitable[Any]]]] = {}


class OutboxError(Exception):
    """Base class for outbox failures."""


class Outbox:
    """The durable event bus."""

    # ------------------------------------------------------------------
    # registration
    # ------------------------------------------------------------------
    @staticmethod
    def register(event_type: str):
        """Decorator: register a handler for one event type.

        A handler receives ``(session, event)`` and may raise. A raising
        handler does not stop the other handlers, does not lose the event,
        and records the error on the row.
        """

        def decorator(fn):
            _HANDLERS.setdefault(event_type, []).append(fn)
            return fn

        return decorator

    @staticmethod
    def handlers_for(
        event_type: str,
    ) -> list[Callable[[AsyncSession, DomainEventRecord], Awaitable[Any]]]:
        return list(_HANDLERS.get(event_type, []))

    @staticmethod
    def registered_types() -> list[str]:
        return sorted(_HANDLERS.keys())

    # ------------------------------------------------------------------
    # publishing
    # ------------------------------------------------------------------
    @staticmethod
    async def publish(
        session: AsyncSession,
        *,
        event_type: str,
        aggregate_type: str,
        aggregate_id: str,
        payload: dict[str, Any] | None = None,
        dedupe_key: str | None = None,
    ) -> DomainEventRecord:
        """Record an event in the caller's transaction.

        Does not commit. The event becomes durable when the caller commits,
        which is what makes it atomic with the state change.
        """
        event = DomainEventRecord(
            event_type=event_type,
            aggregate_type=aggregate_type,
            aggregate_id=str(aggregate_id),
            payload=payload or {},
            dedupe_key=dedupe_key,
            status="pending",
            occurred_at=datetime.now(UTC),
        )
        stamp_instance(event)
        session.add(event)
        await session.flush()
        logger.debug(
            "outbox event recorded: %s %s/%s", event_type, aggregate_type, aggregate_id
        )
        return event

    # ------------------------------------------------------------------
    # dispatching
    # ------------------------------------------------------------------
    @staticmethod
    async def dispatch_pending(
        limit: int = 100,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Deliver pending events to their handlers.

        At-least-once: an event that fails stays pending and is retried on the
        next pass. An event with no handler is marked published anyway -
        there is nothing to wait for, and holding it would block the queue.
        """
        if session is not None:
            return await Outbox._dispatch_in(session, limit)

        factory = get_session_factory()
        async with factory() as own:
            result = await Outbox._dispatch_in(own, limit)
            await own.commit()
            return result

    @staticmethod
    async def _dispatch_in(
        session: AsyncSession,
        limit: int,
        *,
        event_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        # Background dispatch is cross-tenant: the caller supplies the platform
        # RLS exemption, so no application-level tenant filter is applicable.
        stmt = select(DomainEventRecord).where(  # audit-exempt: cross-tenant outbox dispatch under system_context + RLS
            DomainEventRecord.status.in_(("pending", "failed"))
        )
        if event_ids is not None:
            # Targeted dispatch: deliver the event(s) the caller just claimed
            # or published. Without this, publish_and_dispatch can deliver an
            # older failing event instead of its own, starving the new effect.
            stmt = stmt.where(DomainEventRecord.id.in_(event_ids))
        stmt = stmt.order_by(DomainEventRecord.occurred_at).limit(limit)
        events = list((await session.execute(stmt)).scalars().all())

        delivered = 0
        failed = 0
        skipped = 0
        errors: list[dict[str, str]] = []

        for event in events:
            handlers = Outbox.handlers_for(event.event_type)
            if not handlers:
                event.status = "published"
                event.published_at = datetime.now(UTC)
                skipped += 1
                continue

            event.attempts += 1
            event_failure: str | None = None
            for handler in handlers:
                try:
                    # Savepoint keeps the caller's transaction usable when a
                    # cancelled handler had already issued SQL on this session.
                    async with session.begin_nested():
                        await asyncio.wait_for(
                            handler(session, event), timeout=HANDLER_TIMEOUT_SECONDS
                        )
                except Exception as exc:  # one bad handler must not stop the rest
                    logger.exception(
                        "outbox handler failed: %s for %s", event.event_type, event.id
                    )
                    event_failure = (
                        f"TimeoutError: handler exceeded {HANDLER_TIMEOUT_SECONDS}s"
                        if isinstance(exc, TimeoutError)
                        else f"{type(exc).__name__}: {exc}"
                    )
                    errors.append(
                        {
                            "event_id": event.id,
                            "event_type": event.event_type,
                            "error": event_failure,
                        }
                    )

            if event_failure:
                event.status = "failed"
                event.last_error = event_failure
                failed += 1
            else:
                event.status = "published"
                event.published_at = datetime.now(UTC)
                event.last_error = None
                delivered += 1

        await session.flush()
        return {
            "scanned": len(events),
            "delivered": delivered,
            "failed": failed,
            "skipped": skipped,
            "errors": errors,
        }

    @staticmethod
    async def publish_and_dispatch(
        session: AsyncSession,
        *,
        event_type: str,
        aggregate_type: str,
        aggregate_id: str,
        payload: dict[str, Any] | None = None,
        dedupe_key: str | None = None,
    ) -> DomainEventRecord:
        """Record an event and deliver it in the same transaction.

        Use this when the caller wants the effect to be immediate. The event
        row is still committed with the caller's transaction, so a crash
        mid-delivery leaves the event pending and a later dispatch retries it.
        """
        event = await Outbox.publish(
            session,
            event_type=event_type,
            aggregate_type=aggregate_type,
            aggregate_id=aggregate_id,
            payload=payload,
            dedupe_key=dedupe_key,
        )
        await Outbox._dispatch_in(session, limit=1, event_ids=[event.id])
        return event


__all__ = ["DomainEventRecord", "Outbox", "OutboxError"]
