"""Fees API schemas."""

from datetime import date

from pydantic import BaseModel, Field, field_validator


class FeeFirmCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=40)
    name: str = Field(..., min_length=1, max_length=120)
    description: str | None = None


class FeeFirmUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=120)
    description: str | None = None


class FeeHeadCreate(BaseModel):
    firm_code: str = Field(..., min_length=1, max_length=40)
    code: str = Field(..., min_length=1, max_length=40)
    name: str = Field(..., min_length=1, max_length=120)
    recurrence: str = Field("once", description="once | term | month | year")
    is_mandatory: bool = True


class FeeStructureLine(BaseModel):
    head_code: str = Field(..., min_length=1, max_length=40)
    amount: float = Field(..., ge=0)


class FeeStructureCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=60)
    name: str = Field(..., min_length=1, max_length=120)
    lines: list[FeeStructureLine] = Field(..., min_length=1)
    programme_id: str | None = Field(None, max_length=20)
    campus_id: str | None = Field(None, max_length=20)
    academic_year: str | None = Field(None, max_length=9)


class FeeStructureReviseRequest(BaseModel):
    lines: list[FeeStructureLine] = Field(..., min_length=1)
    name: str | None = Field(None, max_length=120)
    effective_from: date | None = None


class FeeApplyRequest(BaseModel):
    student_id: str = Field(..., min_length=1, max_length=128)
    structure_code: str = Field(..., min_length=1, max_length=60)
    academic_year: str | None = Field(None, max_length=9)
    admission_id: str | None = Field(None, max_length=40)


class FeeCollectRequest(BaseModel):
    student_id: str = Field(..., min_length=1, max_length=128)
    amount: float = Field(..., gt=0)
    mode: str = Field("cash", description="cash | cheque | online | transfer")
    head_id: str | None = Field(None, max_length=40)
    agreement_id: str | None = Field(None, max_length=40)
    reference: str | None = Field(None, max_length=80)
    received_from: str | None = Field(None, max_length=150)
    period_label: str | None = Field(None, max_length=40)
    academic_year: str | None = Field(None, max_length=7, description="YYYY-YY")
    campus_id: str | None = Field(None, max_length=50)
    remarks: str | None = Field(None, max_length=1000)


class FeeAdjustRequest(BaseModel):
    student_id: str = Field(..., min_length=1, max_length=128)
    amount: float = Field(..., ge=0)
    kind: str = Field("credit", description="credit | debit | waiver | concession | advance")
    head_id: str | None = Field(None, max_length=40)
    agreement_id: str | None = Field(None, max_length=40)
    academic_year: str | None = Field(None, max_length=7, description="YYYY-YY")
    reason: str | None = None

    @field_validator("kind")
    @classmethod
    def allowed_kind(cls, value: str) -> str:
        allowed = {"credit", "debit", "waiver", "concession", "advance"}
        if value not in allowed:
            raise ValueError(f"kind must be one of {sorted(allowed)}")
        return value


class FeeRolloverRequest(BaseModel):
    from_year: str = Field(..., max_length=7, description="YYYY-YY")
    to_year: str = Field(..., max_length=7, description="YYYY-YY")
    structure_code: str = Field(..., min_length=1, max_length=60)
    student_ids: list[str] | None = None


class FeeRefundRequest(BaseModel):
    student_id: str = Field(..., min_length=1, max_length=128)
    amount: float = Field(..., gt=0)
    reason: str | None = None
    receipt_id: str | None = Field(None, max_length=40)
    head_id: str | None = Field(None, max_length=40)
    agreement_id: str | None = Field(None, max_length=40)
    attachment_ids: list[str] = Field(default_factory=list)


class FeeReceiptCancelRequest(BaseModel):
    reason: str | None = Field(None, max_length=500)


class FeeRefundPayRequest(BaseModel):
    note: str | None = Field(None, max_length=500)
