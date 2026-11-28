"""Progression API schemas."""

from datetime import date

from pydantic import BaseModel, Field


class PromotionRequest(BaseModel):
    student_id: str = Field(..., min_length=1, max_length=128)
    to_section_id: str | None = Field(None, max_length=50)
    to_programme_id: str | None = Field(None, max_length=20)
    to_academic_year: str | None = Field(None, max_length=9)
    new_roll_number: str | None = Field(None, max_length=30)
    reason: str | None = None


class TransferRequest(BaseModel):
    student_id: str = Field(..., min_length=1, max_length=128)
    kind: str = Field("section", description="section | programme | campus | session")
    to_section_id: str | None = Field(None, max_length=50)
    to_programme_id: str | None = Field(None, max_length=20)
    effective_from: date | None = None
    reason: str | None = None


class ProgressionAct(BaseModel):
    action: str = Field(
        ...,
        min_length=2,
        max_length=40,
        description="approve | reject | apply | cancel",
    )
    comment: str | None = Field(None, max_length=2000)
