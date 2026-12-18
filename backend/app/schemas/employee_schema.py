from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class EmployeeCreate(BaseModel):
    first_name: str = Field(min_length=1, max_length=80)
    middle_name: str | None = Field(default=None, max_length=80)
    last_name: str | None = Field(default=None, max_length=80)
    display_name: str | None = Field(default=None, max_length=200)
    dob: date | None = None
    gender: str | None = None
    mobile_number: str = Field(min_length=10, max_length=20)
    personal_email: EmailStr | None = None
    date_of_joining: date | None = None
    department_id: str | None = None
    designation: str | None = None
    hierarchy: str | None = None
    branch: str | None = None
    branch_group: str | None = None
    reporting_manager_user_id: str | None = None
    employment_type: str | None = None
    employee_category: str | None = None
    system_role: str | None = "faculty"
    aadhaar_number: str | None = Field(default=None, min_length=12, max_length=12, description="Full Aadhaar; stored encrypted/masked, never returned")


class EmployeeUpdate(BaseModel):
    first_name: str | None = Field(default=None, min_length=1, max_length=80)
    middle_name: str | None = Field(default=None, max_length=80)
    last_name: str | None = Field(default=None, max_length=80)
    display_name: str | None = Field(default=None, max_length=200)
    dob: date | None = None
    gender: str | None = None
    blood_group: str | None = None
    marital_status: str | None = None
    photo_url: str | None = None
    mobile_number: str | None = Field(default=None, min_length=10, max_length=20)
    personal_email: EmailStr | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    city: str | None = None
    state_name: str | None = None
    postal_code: str | None = None
    country: str | None = None
    date_of_joining: date | None = None
    department_id: str | None = None
    designation: str | None = None
    hierarchy: str | None = None
    branch: str | None = None
    branch_group: str | None = None
    reporting_manager_user_id: str | None = None
    employment_type: str | None = None
    employee_category: str | None = None
    system_role: str | None = None
    qualifications: list[dict[str, Any]] | None = None
    experience: list[dict[str, Any]] | None = None
    emergency_contacts: list[dict[str, Any]] | None = None
    skills: dict[str, Any] | None = None
    documents: list[dict[str, Any]] | None = None
    notes: str | None = None


class EmployeeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    institution_id: str | None = None
    employee_code: str
    official_email: str | None = None
    user_id: str | None = None
    first_name: str
    middle_name: str | None = None
    last_name: str | None = None
    display_name: str
    dob: date | None = None
    gender: str | None = None
    blood_group: str | None = None
    marital_status: str | None = None
    photo_url: str | None = None
    # Raw mobile_number deliberately NOT exposed (D3 PII minimisation):
    # read views use the masked form; write flows submit the number they entered.
    mobile_masked: str | None = None
    personal_email: str | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    city: str | None = None
    state_name: str | None = None
    postal_code: str | None = None
    country: str | None = None
    date_of_joining: date | None = None
    department_id: str | None = None
    designation: str | None = None
    hierarchy: str | None = None
    branch: str | None = None
    branch_group: str | None = None
    reporting_manager_user_id: str | None = None
    reporting_manager_name: str | None = None
    employment_type: str | None = None
    employee_category: str | None = None
    system_role: str | None = None
    aadhaar_last4: str | None = None
    mobile_verified_at: datetime | None = None
    status: str
    onboarding_status: str
    onboarding_progress: int = 0
    onboarding_tabs: dict[str, bool] | None = None
    is_active: bool
    deactivated_at: datetime | None = None
    deactivation_reason: str | None = None
    qualifications: list[dict[str, Any]] | None = None
    experience: list[dict[str, Any]] | None = None
    emergency_contacts: list[dict[str, Any]] | None = None
    skills: dict[str, Any] | None = None
    documents: list[dict[str, Any]] | None = None
    notes: str | None = None
    created_at: datetime
    updated_at: datetime


class EmployeeListOut(BaseModel):
    items: list[EmployeeOut]
    total: int
    page: int
    page_size: int


class EmployeeActionRequest(BaseModel):
    reason: str | None = None


class OnboardingQuestionCreate(BaseModel):
    label: str = Field(..., min_length=1, max_length=255)
    category: str = Field(default="general", max_length=80)
    response_type: str = Field(default="bool", description="bool | text | choice")
    options: list[str] | None = None
    required: bool = True
    sort_order: int | None = None


class OnboardingQuestionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    institution_id: str
    key: str
    label: str
    category: str
    response_type: str
    options: list[Any] | None = None
    required: bool
    is_active: bool
    sort_order: int


class OnboardingQuestionUpdate(BaseModel):
    is_active: bool | None = None
    label: str | None = Field(default=None, max_length=255)
    required: bool | None = None


class EmployeeInviteResponse(BaseModel):
    employee_id: str
    invitation_id: str
    onboarding_url: str
    expires_at: datetime
    delivery_status: str
    message: str


class EmployeePhoneOtpSendRequest(BaseModel):
    phone: str = Field(..., min_length=7, max_length=20)
    employee_name: str | None = Field(None, max_length=120)


class EmployeePhoneOtpVerifyRequest(BaseModel):
    phone: str = Field(..., min_length=7, max_length=20)
    code: str = Field(..., min_length=6, max_length=6)


class EmployeeStatsOut(BaseModel):
    total: int
    active: int
    inactive: int
    pending_onboarding: int
    submitted_onboarding: int
    completed_onboarding: int
    by_department: list[dict[str, Any]]
    recent: list[dict[str, Any]]
