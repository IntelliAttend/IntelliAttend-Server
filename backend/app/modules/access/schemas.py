from datetime import datetime

from pydantic import BaseModel, Field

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
    email: str = Field(..., min_length=3, max_length=255)
    name: str = Field(..., min_length=1, max_length=120)
    role_key: str = "admission_clerk"
    #: Branches this login may access. Required for branch-scoped roles.
    campus_ids: list[str] = Field(default_factory=list)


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
