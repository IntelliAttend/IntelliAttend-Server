from datetime import datetime

from pydantic import BaseModel, Field


class CreateSectionRequest(BaseModel):
    term_id: str | None = None
    batch_id: int | None = None
    name: str = Field(..., min_length=1, max_length=100)
    # Institution-defined class level, never an intake batch year.
    class_level: str | None = Field(None, max_length=60)
    program_id: str | None = None
    academic_year: str = Field(..., min_length=4, max_length=9)
    semester: str = Field(..., min_length=1, max_length=20)
    capacity: int | None = Field(None, ge=0)
    color: str | None = Field(None, pattern=r"^#[0-9a-fA-F]{6}$")


class UpdateSectionRequest(BaseModel):
    expected_updated_at: datetime | None = None
    term_id: str | None = None
    batch_id: int | None = None
    name: str | None = Field(None, min_length=1, max_length=100)
    class_level: str | None = Field(None, max_length=60)
    program_id: str | None = None
    academic_year: str | None = Field(None, min_length=4, max_length=9)
    semester: str | None = Field(None, min_length=1, max_length=20)
    capacity: int | None = Field(None, ge=0)
    color: str | None = Field(None, pattern=r"^#[0-9a-fA-F]{6}$")


class SectionResponse(BaseModel):
    id: str
    name: str
    class_level: str | None = None
    program_id: str | None = None
    term_id: str | None = None
    batch_id: int | None = None
    academic_year: str
    semester: str
    capacity: int | None = None
    color: str | None = None
    student_count: int = 0
    #: Active students whose profile is currently allotted to this section.
    roster_count: int = 0
    created_at: str | None = None
    updated_at: str | None = None
