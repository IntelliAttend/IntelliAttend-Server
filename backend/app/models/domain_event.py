"""Domain events - the transactional outbox.

Why an outbox
-------------
A student is admitted. Five things must happen: the fee template is applied,
a seat is reserved, an ID card is requested, the onboarding checklist opens,
the guardian is told.

If those five calls sit in the request handler, then:

  * a failure half way leaves the student admitted but not enrolled;
  * a caller who forgets one call leaves a silent inconsistency;
  * the same logic has to be written again wherever an admission happens.

So the state change and the *intent* to change other things are written in
one transaction, and a dispatcher delivers the intent afterwards:

    async with session:
        admission = Admission(...)
        session.add(admission)
        await EventBus.publish(
            session,
            event_type="admission.committed",
            aggregate_type="admission",
            aggregate_id=admission.id,
            payload={...},
        )
        await session.commit()      # the event is committed with the row

    # a dispatcher (or the caller, right after commit) delivers it
    await EventBus.dispatch_pending()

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
"""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    return uuid4().hex


class DomainEventRecord(Base):
    """One recorded fact, waiting to be delivered."""

    __tablename__ = "domain_events"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    event_type: Mapped[str] = mapped_column(
        String(80), nullable=False, index=True, comment="e.g. 'admission.committed'."
    )
    aggregate_type: Mapped[str] = mapped_column(
        String(60), nullable=False, index=True, comment="What the event is about."
    )
    aggregate_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB().with_variant(JSON, "sqlite"),
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
    )
    dedupe_key: Mapped[str | None] = mapped_column(
        String(160),
        nullable=True,
        index=True,
        comment="Idempotency key for the subscriber; unique per tenant when set.",
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="pending",
        index=True,
        comment="pending | published | failed",
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC), index=True
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_domain_events_pending", "status", "occurred_at"),
        Index("uq_domain_events_dedupe", "institution_id", "dedupe_key", unique=True),
    )
