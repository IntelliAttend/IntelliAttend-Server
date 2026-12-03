"""Checklists - what the school hands over and what it collects.

A checklist is a template of items, instantiated against something (an
admission, a fee collection, a hostel allotment, an issue desk) and worked
through item by item.

Two families, the same machinery:

  issue    what the school hands over - books, uniform, ID card, bus pass
  collect  what the school takes back - fees, documents, previous records

SKOOL4U hard-codes these two families inside the admission page
(getIssueCheck_List / getCollectCheck_List with their own modify
operations). Here they are one generic module, so the same machinery serves
onboarding, the fee counter, the hostel desk and the exam hall.

Item lifecycle: pending -> done | waived | not_applicable.
Each completion records who, when, and any remark.
"""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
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


class ChecklistTemplate(Base):
    """A reusable list of items for a given purpose."""

    __tablename__ = "checklist_templates"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    code: Mapped[str] = mapped_column(
        String(60),
        nullable=False,
        index=True,
        comment="Stable key, e.g. 'admission.issue', 'admission.collect'.",
    )
    family: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="issue",
        index=True,
        comment="issue = we hand over; collect = we take back.",
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    module_code: Mapped[str] = mapped_column(
        String(40), nullable=False, default="attendance_core", index=True
    )
    items: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB().with_variant(JSON, "sqlite"),
        nullable=False,
        default=list,
        server_default=text("'[]'"),
        comment="Ordered item definitions: {key, label, required, remark_hint}.",
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class ChecklistInstance(Base):
    """One worked-through checklist against one subject.

    ``subject_type`` + ``subject_id`` is a soft reference: the same machinery
    serves admissions, fee collections and hostel allocations without the
    checklist tables knowing about any of them.
    """

    __tablename__ = "checklist_instances"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    template_code: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    family: Mapped[str] = mapped_column(
        String(20), nullable=False, default="issue", index=True
    )
    subject_type: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    subject_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="open",
        index=True,
        comment="open | closed",
    )
    closed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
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


class ChecklistItem(Base):
    """One line of a worked-through checklist."""

    __tablename__ = "checklist_items"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    instance_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("checklist_instances.id", ondelete="CASCADE"), nullable=False, index=True
    )
    item_key: Mapped[str] = mapped_column(String(60), nullable=False)
    label: Mapped[str] = mapped_column(String(160), nullable=False)
    is_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="pending",
        index=True,
        comment="pending | done | waived | not_applicable",
    )
    remark: Mapped[str | None] = mapped_column(Text, nullable=True)
    completed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
