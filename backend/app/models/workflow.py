"""Workflow definitions, transitions and instances.

One engine for every approval-bearing operation in the platform.

Why
---
The student lifecycle (admission -> enrolment -> promotion -> exit) and the
money lifecycle (fee structure -> invoice -> collection -> refund) both need
approvals. Writing them as bespoke operations is how a system ends up with a
hundred near-duplicate endpoints and no shared semantics.

So a workflow is *data*:

  workflow_definitions   the flow, keyed by code, versioned
  workflow_transitions   the legal moves: (from_state, action) -> to_state
  workflow_instances     one live run of a flow against one entity

A definition plus its transitions are seeded, not coded. Adding "refund
approval" or "transfer certificate approval" is a seed row, not a module.

Invariants
----------
* An instance only ever moves along a declared transition.
* A transition may require a capability; the actor must hold it.
* A terminal state accepts no further action.
* Every transition writes the acting user and the time.
* Instances are tenant-scoped like everything else (MULTITENANCY.md D7).

See docs/architecture/STUDENT_SPINE.md for the lifecycle this serves.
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
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    return uuid4().hex


class WorkflowDefinition(Base):
    """A named, versioned flow. Keyed by a stable string code."""

    __tablename__ = "workflow_definitions"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    module_code: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
        index=True,
        comment="Entitlement this workflow belongs to; hides the flow when the module is off.",
    )
    entity: Mapped[str] = mapped_column(
        String(60),
        nullable=False,
        index=True,
        comment="What the flow governs, e.g. 'admission', 'fee_refund'.",
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    initial_state: Mapped[str] = mapped_column(
        String(40),
        nullable=False,
        default="draft",
        comment="State a freshly started instance sits in.",
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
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

    __table_args__ = (UniqueConstraint("id", name="uq_workflow_definitions_id"),)


class WorkflowTransition(Base):
    """One legal move: from a state, an action, to a state.

    ``required_capability`` gates the actor. Capabilities, not role names
    (CONTEXT.md rule 7) - the same move may be available to a principal, a
    HOD or an admin office clerk depending on how the tenant seeded it.
    """

    __tablename__ = "workflow_transitions"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    workflow_code: Mapped[str] = mapped_column(
        String(80), ForeignKey("workflow_definitions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    from_state: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    to_state: Mapped[str] = mapped_column(String(40), nullable=False)
    label: Mapped[str] = mapped_column(
        String(80), nullable=False, default="", comment="Human label for the action button."
    )
    required_capability: Mapped[str | None] = mapped_column(
        String(80), nullable=True, comment="Capability the actor must hold."
    )
    allowed_roles: Mapped[list[str] | None] = mapped_column(
        JSONB().with_variant(JSON, "sqlite"),
        nullable=True,
        comment="Optional role hints. Advisory only - capability is the gate.",
    )
    sla_hours: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="Hours before this step is considered overdue."
    )
    is_terminal: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
        comment="True when to_state accepts no further action.",
    )
    order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    requires_comment: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint(
            "workflow_code", "from_state", "action", name="uq_workflow_transition_action"
        ),
    )


class WorkflowInstance(Base):
    """One live (or finished) run of a workflow against one entity.

    ``entity_type`` + ``entity_id`` is a soft reference on purpose: the same
    engine drives admission, fee refund, promotion and transfer certificate
    without the workflow tables knowing anything about those tables.
    """

    __tablename__ = "workflow_instances"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    workflow_code: Mapped[str] = mapped_column(
        String(80), ForeignKey("workflow_definitions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    entity_type: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    entity_id: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    state: Mapped[str] = mapped_column(
        String(40), nullable=False, default="draft", index=True
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB().with_variant(JSON, "sqlite"),
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
        comment="Snapshot of the subject at the time the instance was started.",
    )
    context: Mapped[dict[str, Any]] = mapped_column(
        JSONB().with_variant(JSON, "sqlite"),
        nullable=False,
        default=dict,
        server_default=text("'{}'"),
        comment="Mutable working data - cleared on each transition.",
    )
    history: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB().with_variant(JSON, "sqlite"),
        nullable=False,
        default=list,
        server_default=text("'[]'"),
        comment="Append-only transition log: action, from, to, actor, at, comment.",
    )
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC), index=True
    )
    state_entered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    decided_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True, comment="SLA deadline for the current step."
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    __table_args__ = (
        UniqueConstraint("id", name="uq_workflow_instances_id"),
    )
