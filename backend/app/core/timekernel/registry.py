"""Calendar declaration category registry.

A calendar is not only holidays: exams, academic plans and events share the
same timeline. Each category declares its teaching impact, who may author it,
and the exact shape of its typed payload. Adding a category is configuration
in this registry — never a branch in the resolver or the API.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class TeachingImpact(str, Enum):
    RESTORE = "restore"  # working day: overrides a weekly off / holiday
    RESTRICT = "restrict"  # half day: teaching only on one side
    SUPPRESS = "suppress"  # holiday / exam / event: no regular teaching
    INFORMATIONAL = "informational"  # academic plan: no attendance effect


class ExamPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    exam_name: str = Field(min_length=1)
    series: str | None = None
    session: str | None = None
    syllabus: str | None = None
    seating_window_start: str | None = None  # HH:MM
    seating_window_end: str | None = None

    @field_validator("seating_window_start", "seating_window_end")
    @classmethod
    def _valid_time(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            from datetime import time

            time.fromisoformat(value)
        except ValueError as exc:
            raise ValueError("time must be HH:MM") from exc
        return value


class AcademicPlanPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    plan_type: str = Field(min_length=1)  # registration | mid_sem | result | submission
    target: str | None = None  # program / batch / section label


class EventPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    venue: str | None = None
    audience: str | None = None
    start_time: str | None = None
    end_time: str | None = None


class EmptyPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class CategorySpec:
    code: str
    label: str
    impact: TeachingImpact
    module: str
    authority_roles: frozenset[str]
    payload_model: type[BaseModel]
    allows_half_day: bool = False
    allows_follows_day: bool = True


CATEGORIES: dict[str, CategorySpec] = {
    spec.code: spec
    for spec in (
        CategorySpec(
            code="holiday",
            label="Holiday",
            impact=TeachingImpact.SUPPRESS,
            module="attendance_core",
            authority_roles=frozenset({"admin", "principal"}),
            payload_model=EmptyPayload,
            allows_half_day=True,
        ),
        CategorySpec(
            code="working",
            label="Special working day",
            impact=TeachingImpact.RESTORE,
            module="attendance_core",
            authority_roles=frozenset({"admin", "principal"}),
            payload_model=EmptyPayload,
        ),
        CategorySpec(
            code="exam",
            label="Examination",
            impact=TeachingImpact.SUPPRESS,
            module="examinations",
            # Admin keeps complete access to the whole calendar core;
            # exam_cell/principal may author exams only.
            authority_roles=frozenset({"admin", "principal", "exam_cell"}),
            payload_model=ExamPayload,
            allows_follows_day=False,
        ),
        CategorySpec(
            code="academic_plan",
            label="Academic plan",
            impact=TeachingImpact.INFORMATIONAL,
            module="admin_console",
            authority_roles=frozenset({"admin", "principal", "hod"}),
            payload_model=AcademicPlanPayload,
        ),
        CategorySpec(
            code="event",
            label="Event",
            impact=TeachingImpact.SUPPRESS,
            module="admin_console",
            authority_roles=frozenset({"admin", "principal"}),
            payload_model=EventPayload,
        ),
    )
}


# Calendar sources are the "calendars" a user can show/hide, like Google
# Calendar's coloured checkbox list. Their colour is the single semantic colour
# used in the month grid, agenda chips and editors.
CALENDAR_SOURCES: dict[str, dict[str, Any]] = {
    "holiday": {"label": "Holidays", "color": "#ef4444", "module": "attendance_core", "visible_by_default": True},
    "working": {"label": "Special working days", "color": "#0d9488", "module": "attendance_core", "visible_by_default": True},
    "exam": {"label": "Examinations", "color": "#6366f1", "module": "examinations", "visible_by_default": True},
    "academic_plan": {"label": "Academic plans", "color": "#f59e0b", "module": "admin_console", "visible_by_default": True},
    "event": {"label": "Events", "color": "#ec4899", "module": "admin_console", "visible_by_default": True},
    "day_tasks": {"label": "Day tasks", "color": "#0ea5e9", "module": "admin_console", "visible_by_default": True},
}

IMPACT_PRECEDENCE = {
    TeachingImpact.RESTORE: 4,
    TeachingImpact.RESTRICT: 3,
    TeachingImpact.SUPPRESS: 2,
    TeachingImpact.INFORMATIONAL: 1,
}


def validate_payload(category_code: str, payload: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and normalise a category payload. Unknown keys are rejected."""
    spec = CATEGORIES.get(category_code)
    if spec is None:
        raise ValueError(f"Unknown calendar category: {category_code!r}")
    return spec.payload_model.model_validate(payload or {}).model_dump(mode="json", exclude_none=True)


def authority_for(category_code: str, role: str) -> bool:
    spec = CATEGORIES.get(category_code)
    return bool(spec and (role or "").lower() in spec.authority_roles)
