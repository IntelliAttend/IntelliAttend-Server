"""Request models for institution configuration."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class SettingsUpdate(BaseModel):
    id_code_prefix: str | None = Field(default=None, min_length=2, max_length=6)
    enabled_audiences: list[str] | None = None
    qr_settings: dict[str, Any] | None = None
    reason: str = Field(min_length=3, max_length=200)


class WorkflowUpdate(BaseModel):
    workflow: dict[str, Any]
    reason: str = Field(min_length=3, max_length=200)


class RfidSettingsUpdate(BaseModel):
    rfid_enabled: bool | None = None
    zone_settings: dict[str, bool] | None = None
    reason: str = Field(min_length=3, max_length=200)


class ZoneUpdate(BaseModel):
    enabled: bool
    reason: str = Field(min_length=3, max_length=200)


class PolicyUpdate(BaseModel):
    allowed_roles: list[str] | None = None
    allowed_person_ids: list[str] | None = None
    days_of_week: list[int] | None = None
    allowed_from: str | None = None
    allowed_until: str | None = None
    require_active_card: bool = True
    priority: int = 0
    enabled: bool = True
    effective_from: datetime | None = None
    effective_until: datetime | None = None
    reason: str = Field(min_length=3, max_length=200)
