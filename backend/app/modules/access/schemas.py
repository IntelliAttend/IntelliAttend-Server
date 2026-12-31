from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.core.tenancy.capabilities import PERSONAS


class RoleAssignmentBase(BaseModel):
    persona: str = Field(..., description=f"One of {sorted(PERSONAS)}")
    hostel_id: str | None = None
    stock_location_id: str | None = None
    #: Branch access for this person. None = leave existing assignments alone.
    campus_ids: list[str] | None = None


class CreateRoleAssignmentRequest(RoleAssignmentBase):
    user_id: str = Field(..., description="Existing user id/email in this institution")


class UpdateRoleAssignmentRequest(BaseModel):
    persona: str | None = None
    hostel_id: str | None = None
    stock_location_id: str | None = None
    campus_ids: list[str] | None = None


class UserCampusesRequest(BaseModel):
    campus_ids: list[str] = Field(default_factory=list)


class RoleAssignmentResponse(BaseModel):
    id: str
    institution_id: str
    user_id: str
    user_email: str
    user_name: str
    persona: str
    hostel_id: str | None = None
    hostel_name: str | None = None
    stock_location_id: str | None = None
    stock_location_name: str | None = None
    campus_ids: list[str] = Field(default_factory=list)
    is_active: bool
    granted_by: str | None = None
    created_at: datetime


class ScopeOption(BaseModel):
    id: str
    name: str
    code: str


class AssignableUser(BaseModel):
    id: str
    email: str
    name: str
    role: str


class ProvisionStaffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(..., min_length=3, max_length=255)
    name: str = Field(..., min_length=1, max_length=120)
    role_key: str = Field("admission_clerk", min_length=3, max_length=40, pattern=r"^[a-z][a-z0-9_]{2,39}$")
    #: Branches this login may access. Required for branch-scoped roles.
    campus_ids: list[str] = Field(default_factory=list)
    confirm_high_privilege: bool = False


class ProvisionStaffResponse(BaseModel):
    user_id: str
    email: str
    role_key: str
    temp_password: str
    campus_ids: list[str] = Field(default_factory=list)


class MyAccessResponse(BaseModel):
    tenant_id: str
    user_id: str
    persona: str | None = None
    hostel_id: str | None = None
    stock_location_id: str | None = None
    modules: list[str] = Field(default_factory=list)
    capabilities: list[str] = Field(default_factory=list)
    first_login_completed: bool = True
    must_change_password: bool = False


class SaveRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role_key: str = Field(..., min_length=3, max_length=40, pattern=r"^[a-z][a-z0-9_]{2,39}$")
    name: str = Field(..., min_length=1, max_length=120)
    description: str | None = Field(None, max_length=500)
    axis: str | None = Field(None, pattern=r"^[a-z_]{2,40}$")
    scope_class: str = Field("institution", pattern=r"^(self|class|department|program|campus|institution|platform)$")
    rank: int = Field(0, ge=0, le=100)
    use_static_floor: bool = False
    permissions: dict[str, bool] = Field(default_factory=dict)


class CloneRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    new_role_key: str = Field(..., min_length=3, max_length=40, pattern=r"^[a-z][a-z0-9_]{2,39}$")
    new_name: str | None = Field(None, max_length=120)


class ResetRoleDefaultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SaveRoleCapabilitiesRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    capabilities: dict[str, bool] = Field(default_factory=dict)


class CreateAccessAssignmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = Field(..., min_length=1, max_length=128)
    role_key: str = Field(..., min_length=3, max_length=40, pattern=r"^[a-z][a-z0-9_]{2,39}$")
    scope_type: str | None = Field(None, pattern=r"^(department|section|program|campus|hostel|stock_location)$")
    scope_id: str | None = Field(None, max_length=50)
    campus_ids: list[str] = Field(default_factory=list)


class UpdateAccessAssignmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    persona: str | None = None
    hostel_id: str | None = None
    stock_location_id: str | None = None
    campus_ids: list[str] | None = None


class ProvisionStaffRequestV2(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(..., min_length=3, max_length=255)
    name: str = Field(..., min_length=1, max_length=120)
    role_key: str = Field("admission_clerk", min_length=3, max_length=40, pattern=r"^[a-z][a-z0-9_]{2,39}$")
    campus_ids: list[str] = Field(default_factory=list)
    confirm_high_privilege: bool = False


class DeactivateUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ResetPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PermissionCatalogItem(BaseModel):
    model_config = ConfigDict(frozen=True)
    permission: str
    module: str
    action: str
    label: str
    capabilities: list[str] = Field(default_factory=list)
    grantable_by_actor: bool = False


class PermissionCatalogModule(BaseModel):
    model_config = ConfigDict(frozen=True)
    module_key: str
    label: str
    matrix: dict[str, list[PermissionCatalogItem]] = Field(default_factory=dict)
    domain_actions: list[PermissionCatalogItem] = Field(default_factory=list)


class PermissionCatalogResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    standard_actions: list[str]
    modules: list[PermissionCatalogModule]


class RoleTemplatePermissionItem(BaseModel):
    model_config = ConfigDict(frozen=True)
    permission: str
    grantable_by_actor: bool = False


class RoleTemplateResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    template_key: str
    name: str
    description: str
    category: str
    axis: str
    scope_class: str
    rank: int
    permissions: list[str]
    grantable_permissions: list[str]
    non_grantable_count: int
    capabilities: list[str]
    already_exists: bool
    can_create_directly: bool


class RoleTemplateListResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    templates: list[RoleTemplateResponse]


class CreateInvitationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(..., min_length=3, max_length=255)
    name: str | None = Field(None, max_length=120)
    role_key: str = Field(..., min_length=3, max_length=40, pattern=r"^[a-z][a-z0-9_]{2,39}$")
    scope_type: str | None = Field(None, pattern=r"^(department|section|program|campus|hostel|stock_location)$")
    scope_id: str | None = Field(None, max_length=64)
    campus_ids: list[str] = Field(default_factory=list)
    confirm_high_privilege: bool = False
    expires_in_hours: int = Field(72, ge=1, le=168)


class InvitationResponse(BaseModel):
    id: str
    institution_id: str
    email: str
    name: str | None = None
    role_key: str
    scope_type: str | None = None
    scope_id: str | None = None
    campus_ids: list[str] = Field(default_factory=list)
    expires_at: datetime
    accepted_at: datetime | None = None
    revoked_at: datetime | None = None
    created_at: datetime
    invite_token: str | None = None


class AcceptInvitationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(..., min_length=10)


class InvitationListResponse(BaseModel):
    items: list[InvitationResponse]
    total: int
