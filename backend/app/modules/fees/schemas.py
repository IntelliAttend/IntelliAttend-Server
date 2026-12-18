"""Fees API schemas."""

from datetime import date

from pydantic import BaseModel, Field


class FeeFirmCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=40)
    name: str = Field(..., min_length=1, max_length=120)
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
    remarks: str | None = None
    campus_id: str | None = Field(None, max_length=20)
    # ── structured cheque intake (mode="cheque") ────────────────────
    cheque_no: str | None = Field(None, max_length=60)
    bank_name: str | None = Field(None, max_length=150)
    cheque_date: date | None = None
    firm_id: str | None = Field(None, max_length=40)


class FeeAdjustRequest(BaseModel):
    student_id: str = Field(..., min_length=1, max_length=128)
    amount: float = Field(..., ge=0)
    kind: str = Field("credit", description="credit | debit")
    head_id: str | None = Field(None, max_length=40)
    agreement_id: str | None = Field(None, max_length=40)
    reason: str | None = None


class FeeRefundRequest(BaseModel):
    student_id: str = Field(..., min_length=1, max_length=128)
    amount: float = Field(..., gt=0)
    reason: str | None = None
    receipt_id: str | None = Field(None, max_length=40)
    head_id: str | None = Field(None, max_length=40)
    agreement_id: str | None = Field(None, max_length=40)
    attachment_ids: list[str] = Field(default_factory=list)
