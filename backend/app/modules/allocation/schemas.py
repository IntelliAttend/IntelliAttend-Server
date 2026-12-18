from typing import Optional

from pydantic import BaseModel, Field


class AllocationCreate(BaseModel):
    # Optional and IGNORED when it disagrees with the authenticated tenant
    # context (the router rejects mismatches; the tenant is always derived
    # server-side from ctx — never trusted from the client).
    institution_id: str | None = None
    faculty_id: str
    course_code: str
    section_id: str
    academic_year: str
    semester: int = Field(ge=1, le=8)
    regulation_id: str
    is_primary: bool = True


class AllocationBulkCreate(BaseModel):
    institution_id: str | None = None  # see AllocationCreate — server-derived
    faculty_id: str
    course_code: str
    section_ids: list[str]
    academic_year: str
    semester: int = Field(ge=1, le=8)
    regulation_id: str
    is_primary: bool = True


class AllocationUpdate(BaseModel):
    faculty_id: str | None = None
    is_primary: bool | None = None
    is_active: bool | None = None


class AllocationResponse(BaseModel):
    id: str
    institution_id: str
    faculty_id: str
    faculty_name: str | None = None
    faculty_email: str | None = None
    course_code: str
    course_name: str | None = None
    section_id: str
    section_name: str | None = None
    academic_year: str
    semester: int
    regulation_id: str
    regulation_code: str | None = None
    is_primary: bool
    is_active: bool
    created_at: str | None = None
    updated_at: str | None = None
