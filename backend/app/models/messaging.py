"""Messaging channels, SMS delivery log and the DND registry.

Three things the incumbent has and we did not:

  notification_channels  which channel a school uses for what, per scope
  sms_messages           the delivery log - one row per SMS, with its status
  dnd_registry           the do-not-disturb list, so a bulk campaign skips it

The channel is configuration, not a hard-wired call. A school without an SMS
gateway still gets app notifications; a school with one gets SMS on the same
notification. The gateway is an adapter we own, with a built-in implementation
and room for the school's own.
"""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    return uuid4().hex


class NotificationChannel(Base):
    """Which channel delivers a notification, for which scope."""

    __tablename__ = "notification_channels"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    scope_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="institution"
    )
    scope_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    event: Mapped[str] = mapped_column(
        String(60),
        nullable=False,
        index=True,
        comment="The notification event, e.g. 'attendance.absence'.",
    )
    channel: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="app",
        comment="app | sms | voice | email | whatsapp",
    )
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    template_id: Mapped[str | None] = mapped_column(
        String(80), nullable=True, index=True, comment="Template used for the message body."
    )
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class SmsMessage(Base):
    """One SMS, and what happened to it.

    The delivery log is what makes bulk messaging trustworthy: a campaign can
    say "812 sent, 3 failed, 12 skipped as DND" because every attempt is a
    row here.
    """

    __tablename__ = "sms_messages"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    phone: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    event: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    campaign_id: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    recipient_user_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="queued", index=True
    )
    provider: Mapped[str | None] = mapped_column(String(40), nullable=True)
    provider_message_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    segments: Mapped[int | None] = mapped_column(Integer, nullable=True)
    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC), index=True
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class WhatsappMessage(Base):
    """One WhatsApp message, and what happened to it.

    Mirrors ``sms_messages`` so the Communication quota can count sends per
    institution per month, and a campaign can report what actually happened
    on the WhatsApp channel too.
    """

    __tablename__ = "whatsapp_messages"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    phone: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    event: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    campaign_id: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    recipient_user_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="queued", index=True
    )
    provider: Mapped[str | None] = mapped_column(String(40), nullable=True)
    provider_message_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC), index=True
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class EmailMessage(Base):
    """One email, and what happened to it. Mirrors ``sms_messages``."""

    __tablename__ = "email_messages"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    recipient: Mapped[str] = mapped_column(String(320), nullable=False, index=True)
    subject: Mapped[str] = mapped_column(String(300), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    event: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    campaign_id: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    recipient_user_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="queued", index=True
    )
    provider: Mapped[str | None] = mapped_column(String(40), nullable=True)
    provider_message_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC), index=True
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class DndEntry(Base):
    """A number on the do-not-disturb list."""

    __tablename__ = "dnd_registry"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    phone: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    reason: Mapped[str | None] = mapped_column(String(120), nullable=True)
    source: Mapped[str | None] = mapped_column(
        String(60), nullable=True, comment="Where the request came from."
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC), index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
