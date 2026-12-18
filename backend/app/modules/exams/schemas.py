"""Exams API schemas."""

from datetime import date

from pydantic import BaseModel, Field


class ExamTypeCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=40)
    name: str = Field(..., min_length=1, max_length=120)
    weight: float = Field(1.0, ge=0)
    is_public: bool = False


class GradeBandSpec(BaseModel):
    code: str = Field(..., min_length=1, max_length=40)
    name: str = Field(..., min_length=1, max_length=80)
    min_percentage: float = Field(..., ge=0, le=100)
    max_percentage: float = Field(..., ge=0, le=100)
    grade_point: float | None = None
    is_passing: bool = False


class GradeScaleCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=60)
    name: str = Field(..., min_length=1, max_length=120)
    bands: list[GradeBandSpec] = Field(..., min_length=1)
    passing_percentage: float = Field(33.0, ge=0, le=100)
    scope_type: str = Field("institution", description="institution | campus | department | programme")
    scope_id: str | None = Field(None, max_length=40)


class ExamCycleCreate(BaseModel):
    exam_type_code: str = Field(..., min_length=1, max_length=40)
    name: str = Field(..., min_length=1, max_length=120)
    section_id: str | None = Field(None, max_length=50)
    programme_id: str | None = Field(None, max_length=20)
    academic_year: str | None = Field(None, max_length=9)
    term_id: str | None = Field(None, max_length=40)
    exam_date: date | None = None
    passing_percentage: float | None = Field(None, ge=0, le=100)


class ExamSubjectCreate(BaseModel):
    subject_code: str = Field(..., min_length=1, max_length=40)
    name: str = Field(..., min_length=1, max_length=150)
    max_marks: float = Field(100.0, gt=0)
    weight: float = Field(1.0, ge=0)
    exam_date: date | None = None


class SeatingAllocate(BaseModel):
    room_ids: list[str] = Field(..., min_length=1)


class MarkEntry(BaseModel):
    registration_id: str = Field(..., min_length=1, max_length=40)
    exam_subject_id: str = Field(..., min_length=1, max_length=40)
    marks_obtained: float | None = Field(None, ge=0)
    remarks: str | None = Field(None, max_length=255)


class MarksEntry(BaseModel):
    marks: list[MarkEntry] = Field(..., min_length=1)


class ExamAct(BaseModel):
    action: str = Field(
        ...,
        min_length=2,
        max_length=40,
        description="schedule | approve | conduct | evaluate | publish | cancel",
    )
    comment: str | None = Field(None, max_length=2000)
