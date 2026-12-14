"""Schemas for platform-level ID Card governance."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.core.tenancy.capabilities import Capability


class BlueprintCreate(BaseModel):
    template_code: str = Field(min_length=2, max_length=50, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=2, max_length=120)
    audience: str = Field(min_length=2, max_length=30)
    orientation: str = Field(default="PORTRAIT", pattern=r"^(PORTRAIT|LANDSCAPE)$")
    description: str | None = Field(default=None, max_length=500)
    front_layout: dict[str, Any] = Field(default_factory=dict)
    back_layout: dict[str, Any] = Field(default_factory=dict)
    palette: dict[str, Any] = Field(default_factory=dict)
    field_layout: list[Any] = Field(default_factory=list)
    animation_preset: str | None = Field(default=None, max_length=50)
    # Data-driven design document (canvas, backgrounds, positioned elements).
    # Legacy blueprints leave this empty and keep their hardcoded renderer.
    design: dict[str, Any] | None = Field(default=None)
    reason: str = Field(default="", max_length=200)


class BlueprintOut(BaseModel):
    id: str
    template_code: str
    name: str
    audience: str
    orientation: str
    description: str | None = None
    status: str
    latest_version: int
    created_by: str
    created_at: datetime
    updated_at: datetime


class TemplateVersionOut(BaseModel):
    id: str
    blueprint_id: str
    version: int
    status: str
    snapshot: dict[str, Any]
    published_at: datetime | None = None
    published_by: str | None = None
    created_at: datetime


class BlueprintDetailOut(BlueprintOut):
    versions: list[TemplateVersionOut] = Field(default_factory=list)


class PublishedVersionOut(BaseModel):
    version_id: str
    blueprint_id: str
    template_code: str
    name: str
    audience: str
    orientation: str
    version: int
    snapshot: dict[str, Any]


class SelectTemplateInput(BaseModel):
    version_id: str = Field(min_length=1, max_length=40)


class FeatureUpdate(BaseModel):
    enabled: bool
    reason: str = Field(default="", max_length=200)


class InstitutionFeatureUpdate(BaseModel):
    enabled: bool
    reason: str = Field(default="", max_length=200)


class QrConfigCreate(BaseModel):
    config_key: str = Field(default="DEFAULT", min_length=2, max_length=50)
    expiry_seconds: int = Field(default=300, ge=30, le=86400)
    payload_type: str = Field(default="SIGNED_TOKEN", pattern=r"^SIGNED_TOKEN$")
    exposed_fields: list[str] = Field(default_factory=lambda: ["institution_name", "status"])
    verification_url: str | None = Field(default=None, max_length=500)
    reason: str = Field(default="", max_length=200)


class WorkflowPresetCreate(BaseModel):
    code: str = Field(min_length=2, max_length=50, pattern=r"^[A-Za-z0-9_-]+$")
    name: str = Field(min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    approval_required: bool = True
    generate_before_issue: bool = True
    allowed_transitions: list[str] = Field(default_factory=list)
    reason: str = Field(default="", max_length=200)


class InstitutionTemplateOut(BaseModel):
    id: int
    institution_id: str
    blueprint_version_id: str
    tenant_template_id: int | None = None
    status: str
    selected_by: str | None = None
    selected_at: datetime



class GrantAdminRequest(BaseModel):
    platform_admin_id: str = Field(min_length=1, max_length=40)


class BootstrapRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=200)


class AdminRoleOut(BaseModel):
    id: str
    platform_admin_id: str
    platform_admin_email: str | None = None
    platform_admin_name: str | None = None
    scope: str
    status: str
    granted_by: str | None = None
    created_at: datetime
    updated_at: datetime


class ConfigurationAuditOut(BaseModel):
    id: str
    actor_id: str
    actor_email: str | None = None
    action: str
    target_type: str
    target_id: str | None = None
    detail: dict[str, Any]
    created_at: datetime


class PlatformDashboardOut(BaseModel):
    """Platform aggregates only — no tenant card/student/RFID records."""

    institutions_using_id_cards: int
    active_institutions: int
    disabled_institutions: int
    active_platform_admins: int
    recent_changes: list[ConfigurationAuditOut]


class AvailableCapability(BaseModel):
    code: str
    module: str | None = None


class CapabilityCatalogOut(BaseModel):
    """Read-only catalog for later stages; enables feature governance."""

    capabilities: list[AvailableCapability]


def capability_catalog() -> CapabilityCatalogOut:
    from app.core.tenancy.capabilities import CAPABILITY_MODULE

    # Local import keeps the module-level registry lightweight.
    return CapabilityCatalogOut(
        capabilities=[
            AvailableCapability(code=cap.value, module=CAPABILITY_MODULE.get(cap))
            for cap in sorted(Capability, key=lambda value: value.value)
        ]
    )
