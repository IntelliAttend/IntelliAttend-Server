"""Pydantic schemas for the platform (super-admin) surface."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class DashboardResponse(BaseModel):
    live_tenants: int
    suspended: int
    archived: int
    modules_shipping: int
    boards_online: int
    boards_total: int
    attention: list[dict[str, Any]] = Field(default_factory=list)
    recent_activity: list[dict[str, Any]] = Field(default_factory=list)


class InstitutionSummary(BaseModel):
    id: str
    slug: str
    name: str
    timezone: str
    status: str
    plan_code: str | None = None
    module_count: int = 0
    user_count: int = 0
    board_count: int = 0
    address: str = ""


class InstitutionDetail(InstitutionSummary):
    isolation_mode: str = "pool"
    created_at: datetime | None = None
    modules: list[dict[str, Any]] = Field(default_factory=list)
    domains: list[str] = Field(default_factory=list)


class CreateInstitutionRequest(BaseModel):
    name: str = Field(min_length=2, max_length=150)
    slug: str = Field(pattern=r"^[a-z][a-z0-9-]{2,31}$")
    timezone: str = "Asia/Kolkata"
    plan: str = "campus_core"


class SetModuleRequest(BaseModel):
    module_code: str
    enabled: bool
    plan_code: str | None = None
    with_dependencies: bool = False


class UpdateProfileRequest(BaseModel):
    name: str | None = None
    timezone: str | None = None


class SetClientRequest(BaseModel):
    client_code: str
    enabled: bool | None = None
    priority: int | None = None


class SetStatusRequest(BaseModel):
    status: str = Field(pattern=r"^(active|suspended|archived)$")


class OpenSupportRequest(BaseModel):
    institution_id: str
    reason: str = ""


class CloseSupportRequest(BaseModel):
    session_id: str


class SetCapabilityRequest(BaseModel):
    persona: str
    capability: str
    allowed: bool
