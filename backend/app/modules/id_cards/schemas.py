"""Request/response schemas for the identity-card engine."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class TemplateCreate(BaseModel):
    code: str = Field(min_length=2, max_length=50)
    name: str = Field(min_length=2, max_length=120)
    audience: str = Field(min_length=2, max_length=30)
    preview_url: str | None = None
    palette: dict[str, Any] | None = None
    field_layout: list[Any] | None = None
    animation_preset: str | None = None
    design: dict[str, Any] | None = None
    enabled: bool = True


class TemplateOut(BaseModel):
    id: int
    code: str
    name: str
    audience: str
    preview_url: str | None = None
    palette: dict[str, Any] | None = None
    field_layout: list[Any] | None = None
    animation_preset: str | None = None
    design: dict[str, Any] | None = None
    enabled: bool
    version: int

    model_config = {"from_attributes": True}


class OrderCreate(BaseModel):
    template_id: int
    person_id: str = Field(min_length=1, max_length=128)
    person_role: str = Field(min_length=1, max_length=30)
    customisation: dict[str, Any] | None = None
    animation_id: str | None = None
    source: str = "MANUAL"
    created_by: str | None = None


class OrderOut(BaseModel):
    id: int
    id_code: str
    template_id: int
    person_id: str
    person_role: str
    status: str
    source: str
    customisation: dict[str, Any] | None = None
    animation_id: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class CardOut(BaseModel):
    id: int
    order_id: int
    person_id: str
    person_role: str
    card_number: str
    status: str
    version: int
    valid_from: datetime | None = None
    valid_until: datetime | None = None
    artifact_url: str | None = None
    data_snapshot: dict[str, Any] | None = None

    model_config = {"from_attributes": True}


class LifecycleAction(BaseModel):
    reason: str = Field(min_length=3, max_length=200)
    actor: str | None = None


class BulkIssueRequest(BaseModel):
    person_ids: list[str] = Field(min_length=1, max_length=500)
    person_role: str = Field(min_length=1, max_length=30)
    # person_id -> template_id. Lets one batch print different designs.
    # Unknown/disabled/role-mismatched templates are rejected before any card
    # is created; people not listed fall back to `audience`'s first template.
    template_assignments: dict[str, int] = Field(default_factory=dict)
    audience: str | None = None
    source: str = "BULK"
    created_by: str | None = None
