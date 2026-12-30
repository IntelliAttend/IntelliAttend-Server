from datetime import date, datetime

from pydantic import BaseModel, Field, field_validator

from app.core.validation import email_format, past_date


class StudentResponse(BaseModel):
    id: str
    student_id: str | None = None
    name: str
    full_name: str | None = None
    email: str
    roll_number: str | None = None
    admission_no: str | None = None
    class_level: str | None = None
    guardian_name: str | None = None
    guardian_phone: str | None = None
    department_id: str | None = None
    department: str | None = None
    section_id: str | None = None
    section: str | None = None
    year: int | None = None
    updated_at: datetime | None = None
    status: str | None = None

    # Extended profile fields
    dob: date | None = None
    gender: str | None = None
    personal_email: str | None = None
    phone: str | None = None
    father_name: str | None = None
    father_phone: str | None = None
    permanent_address: str | None = None
    admission_type: str | None = None
    entrance_rank: int | None = Field(None, ge=0, le=1_000_000)
    ssc_school: str | None = None
    ssc_score: float | None = Field(None, ge=0, le=100)
    ssc_passout_year: int | None = None
    inter_college: str | None = None
    inter_score: float | None = Field(None, ge=0, le=100)
    inter_passout_year: int | None = None
    diploma_college: str | None = None
    diploma_score: float | None = Field(None, ge=0, le=100)
    diploma_passout_year: int | None = None
    btech_cgpa: float | None = Field(None, ge=0, le=10)
    backlogs_count: int | None = Field(None, ge=0, le=200)

    # Optional ID-card fields (flower_new_one theme)
    photo_url: str | None = None
    village: str | None = None
    category: str | None = None

    class Config:
        from_attributes = True


class CreateStudentRequest(BaseModel):
    roll_number: str = Field(..., min_length=2, max_length=20)
    name: str = Field(..., min_length=2, max_length=150)
    email: str = Field(..., min_length=5, max_length=255)
    department_id: str | None = None
    section_id: str | None = None
    year: int | None = Field(None, ge=1, le=5)
    enrollment_year: int | None = None

    # Extended profile fields
    dob: date | None = None
    gender: str | None = None
    personal_email: str | None = None
    phone: str | None = None
    father_name: str | None = None
    father_phone: str | None = None
    permanent_address: str | None = None
    admission_type: str | None = None
    entrance_rank: int | None = Field(None, ge=0, le=1_000_000)
    ssc_school: str | None = None
    ssc_score: float | None = Field(None, ge=0, le=100)
    ssc_passout_year: int | None = None
    inter_college: str | None = None
    inter_score: float | None = Field(None, ge=0, le=100)
    inter_passout_year: int | None = None
    diploma_college: str | None = None
    diploma_score: float | None = Field(None, ge=0, le=100)
    diploma_passout_year: int | None = None
    btech_cgpa: float | None = Field(None, ge=0, le=10)
    backlogs_count: int | None = Field(None, ge=0, le=200)

    @field_validator("dob")
    @classmethod
    def _dob_not_future(cls, value):
        return past_date(value)

    @field_validator("email", "personal_email")
    @classmethod
    def _emails_valid(cls, value):
        return email_format(value)

    # Optional ID-card fields (flower_new_one theme)
    photo_url: str | None = None
    village: str | None = None
    category: str | None = None


class UpdateStudentRequest(BaseModel):
    # ADMIN-004: send back the updated_at you loaded to detect stale saves.
    expected_updated_at: datetime | None = None
    name: str | None = Field(None, min_length=2, max_length=150)
    department_id: str | None = None
    section_id: str | None = None
    year: int | None = Field(None, ge=1, le=5)
    enrollment_year: int | None = None

    # Extended profile fields
    dob: date | None = None
    gender: str | None = None
    personal_email: str | None = None
    phone: str | None = None
    father_name: str | None = None
    father_phone: str | None = None
    permanent_address: str | None = None
    admission_type: str | None = None
    entrance_rank: int | None = Field(None, ge=0, le=1_000_000)
    ssc_school: str | None = None
    ssc_score: float | None = Field(None, ge=0, le=100)
    ssc_passout_year: int | None = None
    inter_college: str | None = None
    inter_score: float | None = Field(None, ge=0, le=100)
    inter_passout_year: int | None = None
    diploma_college: str | None = None
    diploma_score: float | None = Field(None, ge=0, le=100)
    diploma_passout_year: int | None = None
    btech_cgpa: float | None = Field(None, ge=0, le=10)
    backlogs_count: int | None = Field(None, ge=0, le=200)

    @field_validator("dob")
    @classmethod
    def _dob_not_future(cls, value):
        return past_date(value)

    @field_validator("personal_email")
    @classmethod
    def _emails_valid(cls, value):
        return email_format(value)

    # Optional ID-card fields (flower_new_one theme)
    photo_url: str | None = None
    village: str | None = None
    category: str | None = None


class ToggleStatusRequest(BaseModel):
    current_status: str = Field(..., pattern="^(ACTIVE|LOCKED|BLOCKED|active|inactive)$")


class ToggleStatusResponse(BaseModel):
    success: bool = True
    user_id: str
    new_status: str


class AllotSectionRequest(BaseModel):
    student_ids: list[str] = Field(..., min_length=1)
    section_id: str = Field(..., min_length=1)


class SwapSectionsRequest(BaseModel):
    student_id: str = Field(..., min_length=1)
    other_student_id: str = Field(..., min_length=1)


class AllotRollNumbersRequest(BaseModel):
    assignments: list[dict] = Field(..., min_length=1)


class ResetDeviceResponse(BaseModel):
    success: bool = True
    student_id: str
    message: str = "Device binding cleared"
