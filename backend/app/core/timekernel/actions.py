"""Calendar action registry — tenant-configurable scheduled work.

The timeline engine decides *when/what*; action handlers decide *how*. Adding a
new capability is a registry entry plus a handler, never a per-tenant branch.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class NotificationPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1)
    body: str = Field(min_length=1)
    audience: str = "all"
    channel: str = "in_app"


class SmartBoardExamPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    board_id: str = Field(min_length=1)
    exam_session_id: int | None = None
    message: str | None = None


class ResultReleasePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exam_name: str = Field(min_length=1)
    audience: str = "students"
    notice: str | None = None


class InventoryReorderPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_code: str = Field(min_length=1)
    threshold: float
    quantity: float
    vendor: str | None = None


class AuditPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1)
    checklist: list[str] = Field(default_factory=list)


class CalendarAnnouncePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1)
    body: str = Field(min_length=1)
    source_code: str | None = None


@dataclass(frozen=True)
class ActionSpec:
    code: str
    label: str
    module: str
    payload_model: type[BaseModel]
    authority_roles: frozenset[str]
    description: str


CALENDAR_ACTIONS: dict[str, ActionSpec] = {
    spec.code: spec
    for spec in (
        ActionSpec(
            code="notification.send",
            label="Send notification",
            module="notifications",
            payload_model=NotificationPayload,
            authority_roles=frozenset({"admin", "principal"}),
            description="Deliver a notification at an exact local date/time.",
        ),
        ActionSpec(
            code="smartboard.exam_context",
            label="SmartBoard exam context",
            module="smartboard",
            payload_model=SmartBoardExamPayload,
            authority_roles=frozenset({"admin", "principal", "exam_cell"}),
            description="Push an exam-day context update to a board.",
        ),
        ActionSpec(
            code="result.release",
            label="Release results",
            module="admin_console",
            payload_model=ResultReleasePayload,
            authority_roles=frozenset({"admin", "principal"}),
            description="Publish results at a precise local time (00:00 / 12:00 supported).",
        ),
        ActionSpec(
            code="inventory.reorder",
            label="Inventory reorder",
            module="resources",
            payload_model=InventoryReorderPayload,
            authority_roles=frozenset({"admin", "principal"}),
            description="Raise a purchase order when a stock threshold is met.",
        ),
        ActionSpec(
            code="audit.create",
            label="Create audit task",
            module="admin_console",
            payload_model=AuditPayload,
            authority_roles=frozenset({"admin", "principal"}),
            description="Create an audit/order follow-up on a resolved day.",
        ),
        ActionSpec(
            code="calendar.announce",
            label="Calendar announcement",
            module="notifications",
            payload_model=CalendarAnnouncePayload,
            authority_roles=frozenset({"admin", "principal"}),
            description="Announce a calendar source event to a target audience.",
        ),
    )
}


TRIGGER_TYPES = ("time", "calendar_event", "threshold")
ACTION_STATUSES = ("draft", "published", "paused", "cancelled")


def validate_action_payload(action_type: str, payload: dict[str, Any] | None) -> dict[str, Any]:
    spec = CALENDAR_ACTIONS.get(action_type)
    if spec is None:
        raise ValueError(f"Unknown calendar action: {action_type!r}")
    return spec.payload_model.model_validate(payload or {}).model_dump(mode="json", exclude_none=True)
