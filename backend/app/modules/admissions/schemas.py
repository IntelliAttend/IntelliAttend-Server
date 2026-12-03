"""Admission API schemas."""

from datetime import date

from pydantic import BaseModel, Field


class StudentGuardianCreate(BaseModel):
    relation: str | None = Field(None, max_length=30)
    name: str = Field(..., min_length=1, max_length=150)
    occupation: str | None = Field(None, max_length=80)
    qualification: str | None = Field(None, max_length=120)
    annual_income: float | None = None
    mobile_phone: str | None = Field(None, max_length=20)
    land_phone: str | None = Field(None, max_length=20)
    email: str | None = Field(None, max_length=255)
    pancard_no: str | None = Field(None, max_length=20)
    is_primary: bool = False


class StudentGuardianOut(BaseModel):
    id: str
    relation: str | None = None
    name: str
    occupation: str | None = None
    qualification: str | None = None
    annual_income: float | None = None
    mobile_phone: str | None = None
    land_phone: str | None = None
    email: str | None = None
    pancard_no: str | None = None  # masked to last 4 on read
    is_primary: bool = False


class StudentAddressCreate(BaseModel):
    kind: str = Field(..., pattern="^(correspondence|permanent)$")
    house_no: str | None = Field(None, max_length=50)
    street: str | None = Field(None, max_length=200)
    city: str | None = Field(None, max_length=80)
    state_name: str | None = Field(None, max_length=80)
    country: str | None = Field(None, max_length=80)
    pincode: str | None = Field(None, max_length=12)


class StudentAddressOut(BaseModel):
    id: str
    kind: str
    house_no: str | None = None
    street: str | None = None
    city: str | None = None
    state_name: str | None = None
    country: str | None = None
    pincode: str | None = None


class AdmissionContactCreate(BaseModel):
    kind: str = Field(..., pattern="^(performance|emergency)$")
    name: str | None = Field(None, max_length=150)
    phone: str | None = Field(None, max_length=20)
    email: str | None = Field(None, max_length=255)


class AdmissionContactOut(BaseModel):
    id: str
    kind: str
    name: str | None = None
    phone: str | None = None
    email: str | None = None


class AdmissionCreate(BaseModel):
    """Stage 0 - an enquiry."""

    student_name: str = Field(..., min_length=1, max_length=150)

    # applicant name components (E1)
    first_name: str | None = Field(None, max_length=80)
    middle_name: str | None = Field(None, max_length=80)
    last_name: str | None = Field(None, max_length=80)
    surname: str | None = Field(None, max_length=80)
    full_name: str | None = Field(None, max_length=200)
    house_name: str | None = Field(None, max_length=80)

    # admission identity / placement (E1)
    admission_date: date | None = None
    branch: str | None = Field(None, max_length=80)
    category: str | None = Field(None, max_length=20)
    study_session: str | None = Field(None, max_length=10)
    date_of_joining: date | None = None
    student_mobile: str | None = Field(None, max_length=20)
    student_email: str | None = Field(None, max_length=255)
    performance_contact: str | None = Field(None, max_length=20)
    emergency_contact: str | None = Field(None, max_length=20)
    contact_emails: str | None = None

    # nested child entities (E1)
    guardians: list[StudentGuardianCreate] | None = None
    addresses: list[StudentAddressCreate] | None = None
    contacts: list[AdmissionContactCreate] | None = None

    # applicant
    dob: date | None = None
    gender: str | None = Field(None, max_length=10)
    blood_group: str | None = Field(None, max_length=10)
    address: str | None = None
    city: str | None = Field(None, max_length=80)
    state_name: str | None = Field(None, max_length=80)
    pincode: str | None = Field(None, max_length=12)

    # guardian (legacy mirror)
    guardian_name: str | None = Field(None, max_length=150)
    guardian_relation: str | None = Field(None, max_length=30)
    guardian_phone: str | None = Field(None, max_length=20)
    guardian_email: str | None = Field(None, max_length=255)
    guardian_occupation: str | None = Field(None, max_length=80)

    # previous education
    previous_school: str | None = Field(None, max_length=200)
    previous_class: str | None = Field(None, max_length=60)
    previous_board: str | None = Field(None, max_length=80)
    previous_percentage: float | None = None
    previous_year: int | None = None

    # medical
    allergies: str | None = None
    chronic_conditions: str | None = None
    medication: str | None = None
    medical_notes: str | None = None

    # office use
    source: str | None = Field(None, max_length=60)
    campaign: str | None = Field(None, max_length=80)
    counsellor: str | None = Field(None, max_length=128)
    enquiry_fee: float | None = None
    remarks: str | None = None

    # placement
    programme_id: str | None = Field(None, max_length=20)
    campus_id: str | None = Field(None, max_length=20)
    section_id: str | None = Field(None, max_length=50)
    batch_year: int | None = None
    academic_year: str | None = Field(None, max_length=7, description="YYYY-YY")
    batch_id: int | None = Field(None, description="admission_batches.id")
    admission_type: str | None = Field(None, max_length=30)


class AdmissionAct(BaseModel):
    """Move an admission along its workflow."""

    action: str = Field(
        ...,
        min_length=2,
        max_length=40,
        description="submit | agree_fee | approve | reject | cancel | enrol",
    )
    comment: str | None = Field(None, max_length=2000)
    fee_structure_id: str | None = Field(
        None, max_length=40, description="Required for the agree_fee action."
    )


class AdmissionEnrol(BaseModel):
    """Stage 3 - create the student."""

    roll_number: str = Field(..., min_length=1, max_length=30)
    academic_year: str = Field(..., min_length=4, max_length=9, description="e.g. 2026-27")
    semester: str = Field("1", max_length=20)


class AdmissionOut(BaseModel):
    id: str
    application_no: str
    admission_no: str | None = None
    state: str
    student_name: str
    # E1 identity/placement fields
    first_name: str | None = None
    middle_name: str | None = None
    last_name: str | None = None
    surname: str | None = None
    full_name: str | None = None
    admission_date: str | None = None
    branch: str | None = None
    category: str | None = None
    study_session: str | None = None
    date_of_joining: str | None = None
    student_mobile: str | None = None
    student_email: str | None = None
    performance_contact: str | None = None
    emergency_contact: str | None = None
    contact_emails: str | None = None
    # guardian (legacy mirror)
    guardian_name: str | None = None
    guardian_phone: str | None = None
    source: str | None = None
    programme_id: str | None = None
    campus_id: str | None = None
    section_id: str | None = None
    roll_number: str | None = None
    fee_structure_id: str | None = None
    student_id: str | None = None
    created_at: str | None = None
    # E1 nested
    guardians: list[StudentGuardianOut] = []
    addresses: list[StudentAddressOut] = []
    contacts: list[AdmissionContactOut] = []


class AdmissionListOut(BaseModel):
    items: list[AdmissionOut]
    total: int
    limit: int
    offset: int
