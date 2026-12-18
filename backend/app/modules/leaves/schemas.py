from datetime import date

from pydantic import BaseModel, Field, field_validator

LEAVE_TYPES = ("CL", "SL", "EL", "OD")


class LeaveApplyRequest(BaseModel):
    leave_type: str = Field(..., description="One of CL, SL, EL, OD")
    from_date: date
    to_date: date
    reason: str = Field(..., min_length=3, max_length=2000)
    substitute_faculty_id: str | None = None
    attachment_ids: list[str] = Field(default_factory=list)

    @field_validator("leave_type")
    @classmethod
    def validate_type(cls, v: str) -> str:
        v = v.upper().strip()
        if v not in LEAVE_TYPES:
            raise ValueError(f"leave_type must be one of {LEAVE_TYPES}")
        return v


class LeaveReviewRequest(BaseModel):
    action: str = Field(..., description="approve or reject")
    comment: str | None = Field(None, max_length=500)

    @field_validator("action")
    @classmethod
    def validate_action(cls, v: str) -> str:
        v = v.lower().strip()
        if v not in ("approve", "reject"):
            raise ValueError("action must be 'approve' or 'reject'")
        return v


class LeaveCancelRequest(BaseModel):
    comment: str | None = None


class LeaveAttachmentOut(BaseModel):
    artifact_id: str
    file_name: str
    mime: str
    size_bytes: int
    security_status: str


class LeaveOut(BaseModel):
    id: str
    faculty_id: str
    faculty_name: str | None = None
    leave_type: str
    from_date: date
    to_date: date
    days: int
    reason: str
    substitute_faculty_id: str | None = None
    status: str
    reviewed_by: str | None = None
    reviewer_name: str | None = None
    review_comment: str | None = None
    created_at: str | None = None
    attachments: list[LeaveAttachmentOut] = Field(default_factory=list)
