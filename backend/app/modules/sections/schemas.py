from pydantic import BaseModel, Field


class CreateSectionRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    program_id: str | None = None
    academic_year: str = Field(..., min_length=4, max_length=9)
    semester: str = Field(..., min_length=1, max_length=20)


class UpdateSectionRequest(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=100)
    program_id: str | None = None
    academic_year: str | None = Field(None, min_length=4, max_length=9)
    semester: str | None = Field(None, min_length=1, max_length=20)


class SectionResponse(BaseModel):
    id: str
    name: str
    program_id: str | None = None
    academic_year: str
    semester: str
    student_count: int = 0
    created_at: str | None = None
    updated_at: str | None = None
