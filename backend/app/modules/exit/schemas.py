"""Exit API schemas."""

from pydantic import BaseModel, Field


class ExitRequestCreate(BaseModel):
    student_id: str = Field(..., min_length=1, max_length=128)
    reason: str | None = None
    destination: str | None = Field(None, max_length=150)
    last_day: str | None = Field(None, max_length=20)
    attachment_ids: list[str] = Field(default_factory=list)


class ExitActRequest(BaseModel):
    action: str = Field(..., min_length=2, max_length=40)
    comment: str | None = Field(None, max_length=2000)


class ClearanceSetRequest(BaseModel):
    kind: str = Field(..., description="documents | conduct")
    cleared: bool = True
    detail: str | None = None


class ExitIssueRequest(BaseModel):
    kinds: list[str] | None = Field(
        None,
        description="Defaults to the transfer certificate. "
        "Also: study_certificate, bonafide, migration.",
    )
