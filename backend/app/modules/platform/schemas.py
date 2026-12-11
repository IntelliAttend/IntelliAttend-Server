"""Pydantic schemas for the platform (super-admin) surface."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.core.config import settings
from app.services.onboarding.gate_validator import OnboardingGatesPayload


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
    timezone: str = settings.TIMEZONE
    plan: str = "campus_core"


class AssignBoardRoomRequest(BaseModel):
    room_id: str | None = None  # null unassigns the board


class SetBoardStatusRequest(BaseModel):
    status: str = Field(pattern=r"^(active|deactivated)$")


class IssueBoardCommandRequest(BaseModel):
    command: str = Field(pattern=r"^(restart|shutdown|cancel_shutdown)$")
    delay_seconds: int = 60
    reason: str = ""


class FirmwareRolloutRequest(BaseModel):
    rollout_percentage: int = Field(ge=0, le=100)


class AutomationEnabledRequest(BaseModel):
    enabled: bool


class AutomationTestRequest(BaseModel):
    kind: str = Field(pattern=r"^(calendar_action|media_push)$")
    item_id: str


class SetModuleRequest(BaseModel):
    module_code: str
    enabled: bool
    access_mode: str | None = None  # active | grace_read_only | disabled
    plan_code: str | None = None
    with_dependencies: bool = False


class CommunicationSettingsRequest(BaseModel):
    """Super-admin allowance for one institution's Communication channels.

    ``channels``: subset of whatsapp|sms|email|app → on/off.
    ``quotas``: monthly send caps by resource (whatsapp_messages,
    sms_messages, email_messages); ``None`` removes the institution
    override (falls back to the plan quota, then unlimited).
    """

    channels: dict[str, bool] | None = None
    quotas: dict[str, int | None] | None = None


class UpdateProfileRequest(BaseModel):
    """Editable tenant identity. Only known fields can be written."""

    name: str | None = Field(default=None, min_length=2, max_length=150)
    timezone: str | None = None
    legal_name: str | None = Field(default=None, min_length=2, max_length=255)
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    institution_type: str | None = Field(
        default=None, pattern=r"^(k12|college|university|coaching)$"
    )
    affiliation_board: str | None = Field(default=None, max_length=120)
    affiliation_code: str | None = Field(default=None, max_length=40)
    address_line1: str | None = Field(default=None, max_length=200)
    address_line2: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, max_length=100)
    state: str | None = Field(default=None, max_length=100)
    postal_code: str | None = Field(default=None, max_length=20)
    country: str | None = Field(default=None, max_length=60)
    contact_email: str | None = Field(default=None, max_length=255)
    contact_phone: str | None = Field(default=None, max_length=40)
    fiscal_year_start_month: int | None = Field(default=None, ge=1, le=12)
    progression_rule: str | None = Field(
        default=None, pattern=r"^(annual_grade|credit_based)$"
    )


class SetClientRequest(BaseModel):
    client_code: str
    enabled: bool | None = None
    priority: int | None = None


class SetDomainRequest(BaseModel):
    domain: str = Field(max_length=253)
    is_primary: bool = False


class SetFunctionRequest(BaseModel):
    client_code: str
    function_code: str
    enabled: bool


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


class SetPersonaPresenceRequest(BaseModel):
    persona: str
    present: bool


class SetCapabilityTemplateRequest(BaseModel):
    template: str


class SaveRoleRequest(BaseModel):
    role_key: str
    name: str
    description: str | None = None
    axis: str | None = None
    scope_class: str = "institution"
    rank: int = 0
    use_static_floor: bool = True
    permissions: dict[str, bool] = {}


class AssignRoleRequest(BaseModel):
    user_id: str
    role_key: str
    scope_type: str | None = None
    scope_id: str | None = None


class SaveGroupRequest(BaseModel):
    group_id: str | None = None
    group_key: str
    name: str
    description: str | None = None
    is_active: bool = True


class GroupMemberRequest(BaseModel):
    group_id: str
    user_id: str


class GroupRoleRequest(BaseModel):
    group_id: str
    role_key: str
    scope_type: str | None = None
    scope_id: str | None = None


class CreateTokenRequest(BaseModel):
    name: str
    role_keys: list[str] = []
    scope_type: str | None = None
    scope_id: str | None = None
    expires_days: int | None = None


class TokenActionRequest(BaseModel):
    token_id: str


class RoleCapabilitiesRequest(BaseModel):
    capabilities: dict[str, bool] = {}


class RoleActionRequest(BaseModel):
    user_id: str
    role_key: str | None = None


class SaveSetupDraftRequest(BaseModel):
    draft_id: str | None = None
    institution_id: str | None = None
    mode: str
    config: dict[str, Any] = {}


class PreviewSetupRequest(BaseModel):
    institution_id: str
    config: dict[str, Any]
    persona: str


class PublishSetupRequest(BaseModel):
    draft_id: str
    reason: str | None = None


class ProvisionOperatorRequest(BaseModel):
    institution_id: str
    name: str
    email: str | None = None
    responsibilities: list[dict[str, Any]] = []


class ValidateGatesRequest(BaseModel):
    gates: OnboardingGatesPayload
    archetype: str
    state: str
    mode: str = "new"
    prior_locked_sha256: str | None = None


class PublishOnboardingRequest(BaseModel):
    institution_id: str
    gates: OnboardingGatesPayload
    archetype: str
    state: str
    mode: str = "new"
    prior_locked_sha256: str | None = None
    reason: str


class HandoverRequest(BaseModel):
    institution_id: str
    operator_name: str
    operator_email: str | None = None
    reason: str | None = None


class OperatorActionRequest(BaseModel):
    institution_id: str
    user_id: str


class SetModuleSeatRequest(BaseModel):
    user_id: str
    module_code: str
    enabled: bool = True


class TransferAssignmentRequest(BaseModel):
    user_id: str
    from_unit_id: str
    to_unit_id: str
    bundle_id: str
    reason: str


class LinkScopeNodeResourceRequest(BaseModel):
    resource_type: str
    resource_id: str


class SavePlanRequest(BaseModel):
    code: str
    name: str
    description: str | None = None
    modules: list[str] = []
    quotas: dict[str, Any] = {}
    feature_flags: dict[str, bool] = {}
    is_active: bool = True


class ApplyScopePresetRequest(BaseModel):
    preset: str
    root_admin_user_id: str


class SaveRoleBundleRequest(BaseModel):
    code: str
    name: str
    capabilities: list[str] = []


class AssignScopeBundleRequest(BaseModel):
    user_id: str
    scope_node_id: str
    bundle_id: str
    inherit: bool = True
