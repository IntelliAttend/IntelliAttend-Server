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
    amount: float = Field(
        ...,
        description="Line amount; a negative amount is a discount line",
    )


def _structure_total_non_negative(lines: list[FeeStructureLine]) -> list[FeeStructureLine]:
    total = sum(line.amount for line in lines)
    if total < 0:
        raise ValueError("Fee structure total cannot be negative; discount lines must not exceed the charges")
    return lines


class FeeStructureCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=60)
    name: str = Field(..., min_length=1, max_length=120)
    lines: list[FeeStructureLine] = Field(..., min_length=1)
    programme_id: str | None = Field(None, max_length=20)
    # Tenant-scoped campus ids are "<slug>:<code>" (fee_structures.campus_id
    # is varchar(50)); 20 chars rejected real branches like
    # "shantiniketan:SANKALP-1" with 422 VALIDATION_ERROR.
    campus_id: str | None = Field(None, max_length=50)
    class_level: str | None = Field(None, max_length=60, description="Institution class level; null = all levels")
    variant: str | None = Field(None, max_length=30, description="Fee schedule variant (e.g. CBSE, AC); null = all variants")
    service: str | None = Field(
        None, max_length=20,
        description="Admission service this structure belongs to; null = all services",
    )
    academic_year: str | None = Field(None, max_length=9)

    @field_validator("lines")
    @classmethod
    def _lines_total(cls, value: list[FeeStructureLine]) -> list[FeeStructureLine]:
        return _structure_total_non_negative(value)


class FeeStructureReviseRequest(BaseModel):
    lines: list[FeeStructureLine] = Field(..., min_length=1)
    name: str | None = Field(None, max_length=120)
    effective_from: date | None = None

    @field_validator("lines")
    @classmethod
    def _lines_total(cls, value: list[FeeStructureLine]) -> list[FeeStructureLine]:
        return _structure_total_non_negative(value)


class FeeApplyRequest(BaseModel):
    student_id: str = Field(..., min_length=1, max_length=128)
    structure_code: str = Field(..., min_length=1, max_length=60)
    academic_year: str | None = Field(None, max_length=9)
    admission_id: str | None = Field(None, max_length=40)
    optional_head_ids: list[str] | None = Field(
        None, description="Selected optional fee head codes/IDs; mandatory heads are always included"
    )
    transport_zone_id: str | None = Field(
        None, max_length=40, description="Transport zone to price the optional transport head"
    )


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
    student_institution_id: str | None = Field(None, max_length=64)
    beneficiary_institution_id: str | None = Field(None, max_length=64)
    service_domain: str | None = Field(None, max_length=32)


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
