from pydantic import BaseModel, Field
from typing import Optional


class AllocationCreate(BaseModel):
    institution_id: str
    faculty_id: str
    course_code: str
    section_id: str
    academic_year: str
    semester: int = Field(ge=1, le=8)
    regulation_id: str
    is_primary: bool = True


class AllocationBulkCreate(BaseModel):
    institution_id: str
    faculty_id: str
    course_code: str
    section_ids: list[str]
    academic_year: str
    semester: int = Field(ge=1, le=8)
    regulation_id: str
    is_primary: bool = True


class AllocationUpdate(BaseModel):
    faculty_id: Optional[str] = None
    is_primary: Optional[bool] = None
    is_active: Optional[bool] = None


class AllocationResponse(BaseModel):
    id: str
    institution_id: str
    faculty_id: str
    faculty_name: Optional[str] = None
    faculty_email: Optional[str] = None
    course_code: str
    course_name: Optional[str] = None
    section_id: str
    section_name: Optional[str] = None
    academic_year: str
    semester: int
    regulation_id: str
    regulation_code: Optional[str] = None
    is_primary: bool
    is_active: bool
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
