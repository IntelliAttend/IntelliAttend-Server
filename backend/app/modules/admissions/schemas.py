"""Admission API schemas."""

from datetime import date

from pydantic import BaseModel, Field, field_validator

from app.core.validation import email_format, past_date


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


class StudentAdditionalInfoCreate(BaseModel):
    nationality: str | None = Field(None, max_length=60)
    mother_tongue: str | None = Field(None, max_length=60)
    religion: str | None = Field(None, max_length=60)
    caste_category: str | None = Field(None, max_length=60)
    caste: str | None = Field(None, max_length=60)
    aadhaar_card_no: str | None = Field(None, max_length=20)
    pan_ration_card_no: str | None = Field(None, max_length=20)
    father_aadhaar_no: str | None = Field(None, max_length=20)
    mother_aadhaar_no: str | None = Field(None, max_length=20)
    mother_bank_acc_no: str | None = Field(None, max_length=30)
    bank_name: str | None = Field(None, max_length=120)
    apaar_id: str | None = Field(None, max_length=30)
    ifsc_code: str | None = Field(None, max_length=20)
    bank_branch: str | None = Field(None, max_length=120)
    primary_admn_no: str | None = Field(None, max_length=40)
    previous_school_class: str | None = Field(None, max_length=60)
    place_of_birth: str | None = Field(None, max_length=120)
    district: str | None = Field(None, max_length=80)
    taluka: str | None = Field(None, max_length=80)
    country: str | None = Field(None, max_length=80)
    house: str | None = Field(None, max_length=80)
    second_language: str | None = Field(None, max_length=60)
    third_language: str | None = Field(None, max_length=60)
    identification_mark_1: str | None = Field(None, max_length=200)
    identification_mark_2: str | None = Field(None, max_length=200)
    child_id: str | None = Field(None, max_length=40)
    pen_no: str | None = Field(None, max_length=40)
    ncc_no: str | None = Field(None, max_length=40)


class StudentAdditionalInfoOut(BaseModel):
    id: str
    nationality: str | None = None
    mother_tongue: str | None = None
    religion: str | None = None
    caste_category: str | None = None
    caste: str | None = None
    aadhaar_card_no: str | None = None
    pan_ration_card_no: str | None = None
    father_aadhaar_no: str | None = None
    mother_aadhaar_no: str | None = None
    mother_bank_acc_no: str | None = None
    bank_name: str | None = None
    apaar_id: str | None = None
    ifsc_code: str | None = None
    bank_branch: str | None = None
    primary_admn_no: str | None = None
    previous_school_class: str | None = None
    place_of_birth: str | None = None
    district: str | None = None
    taluka: str | None = None
    country: str | None = None
    house: str | None = None
    second_language: str | None = None
    third_language: str | None = None
    identification_mark_1: str | None = None
    identification_mark_2: str | None = None
    child_id: str | None = None
    pen_no: str | None = None
    ncc_no: str | None = None


class StudentSiblingCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=150)
    relation: str | None = Field(None, max_length=60)
    course_studying: str | None = Field(None, max_length=120)
    institution: str | None = Field(None, max_length=200)


class StudentSiblingOut(BaseModel):
    id: str
    name: str
    relation: str | None = None
    course_studying: str | None = None
    institution: str | None = None


class StudentNoteCreate(BaseModel):
    note_text: str = Field(..., min_length=1)
    recorded_by: str | None = Field(None, max_length=128)


class StudentNoteOut(BaseModel):
    id: str
    note_text: str
    recorded_by: str | None = None
    created_at: str | None = None


class StudentMedicalNoteUpsert(BaseModel):
    notes: str | None = None


class StudentMedicalNoteOut(BaseModel):
    id: str
    notes: str | None = None


class StudentMedicalObservationCreate(BaseModel):
    observed_on: date | None = None
    obs_type: str | None = Field(None, max_length=80)
    result: str | None = Field(None, max_length=200)


class StudentMedicalObservationOut(BaseModel):
    id: str
    observed_on: str | None = None
    obs_type: str | None = None
    result: str | None = None


class StudentIllnessRecordCreate(BaseModel):
    recorded_on: date | None = None
    recorded_at: str | None = Field(None, max_length=20)  # HH:MM or HH:MM:SS
    reported_by: str | None = Field(None, max_length=120)
    illness_details: str | None = None
    treatment_details: str | None = None
    further_details: str | None = None
    attachments: list[dict] | None = None


class StudentIllnessRecordOut(BaseModel):
    id: str
    recorded_on: str | None = None
    recorded_at: str | None = None
    reported_by: str | None = None
    illness_details: str | None = None
    treatment_details: str | None = None
    further_details: str | None = None
    attachments: list[dict] | None = None


class StudentOfficeFlagCreate(BaseModel):
    particular: str | None = Field(None, max_length=200)
    kind: str = Field("approval", pattern="^(approval|collection)$")
    approved: bool = False
    approval_date: date | None = None
    issued_date: date | None = None
    collected: bool = False
    collected_date: date | None = None
    remarks: str | None = None


class StudentOfficeFlagOut(BaseModel):
    id: str
    particular: str | None = None
    kind: str = "approval"
    approved: bool = False
    approval_date: str | None = None
    issued_date: str | None = None
    collected: bool = False
    collected_date: str | None = None
    remarks: str | None = None


class StudentOfficeUseUpsert(BaseModel):
    admission_status: str | None = Field(None, max_length=40)
    hostel_allotted: bool = False
    transport_allotted: bool = False
    bus_route: str | None = Field(None, max_length=120)
    stage: str | None = Field(None, max_length=80)
    special_care: str | None = None
    declaration: str | None = None
    special_observations: str | None = None
    special_instructions: str | None = None
    fee_adjustments: str | None = None
    remarks: list[str] | None = None
    flags: list[StudentOfficeFlagCreate] | None = None


class StudentOfficeUseOut(BaseModel):
    id: str
    admission_status: str | None = None
    hostel_allotted: bool = False
    transport_allotted: bool = False
    bus_route: str | None = None
    stage: str | None = None
    special_care: str | None = None
    declaration: str | None = None
    special_observations: str | None = None
    special_instructions: str | None = None
    fee_adjustments: str | None = None
    remarks: list[str] | None = None
    flags: list[StudentOfficeFlagOut] = []


class StudentDocumentCreate(BaseModel):
    received_on: date | None = None
    document_title: str | None = Field(None, max_length=80)
    doc_type: str | None = Field(None, max_length=80)
    received_by: str | None = Field(None, max_length=128)
    doc_location: str | None = Field(None, max_length=120)
    collected_by: str | None = Field(None, max_length=128)
    remarks: str | None = None
    attachment_key: str | None = Field(
        None,
        max_length=500,
        pattern=r"^admissions/[^/]+/[^/]+/documents/[^/]+$",
    )
    attachment_name: str | None = Field(None, max_length=255)
    size_bytes: int | None = None
    returned_on: date | None = None
    returned_by: str | None = Field(None, max_length=128)
    signature_thumb_taken: bool = False


class StudentDocumentOut(BaseModel):
    id: str
    received_on: str | None = None
    document_title: str | None = None
    doc_type: str | None = None
    received_by: str | None = None
    doc_location: str | None = None
    collected_by: str | None = None
    remarks: str | None = None
    attachment_key: str | None = None
    attachment_name: str | None = None
    size_bytes: int | None = None
    returned_on: str | None = None
    returned_by: str | None = None
    signature_thumb_taken: bool = False
    attachment_url: str | None = None


class StudentFamilyPhotoCreate(BaseModel):
    attachment_key: str | None = Field(
        None,
        max_length=500,
        pattern=r"^admissions/[^/]+/[^/]+/family-photos/[^/]+$",
    )
    attachment_name: str | None = Field(None, max_length=255)
    content_type: str | None = Field(None, max_length=100)
    size_bytes: int | None = None
    sha256: str | None = Field(None, max_length=64)
    caption: str | None = None


class StudentFamilyPhotoOut(BaseModel):
    id: str
    attachment_key: str | None = None
    attachment_name: str | None = None
    content_type: str | None = None
    size_bytes: int | None = None
    sha256: str | None = None
    caption: str | None = None
    url: str | None = None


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

    # additional info (E4)
    additional_info: StudentAdditionalInfoCreate | None = None

    # E6 medical record
    medical_note: StudentMedicalNoteUpsert | None = None
    medical_observations: list[StudentMedicalObservationCreate] | None = None
    illness_records: list[StudentIllnessRecordCreate] | None = None

    # E8 office use
    office_use: StudentOfficeUseUpsert | None = None

    # E9 documents
    documents: list[StudentDocumentCreate] | None = None
    # D1 family photo
    family_photos: list[StudentFamilyPhotoCreate] | None = None

    # E7 siblings
    siblings: list[StudentSiblingCreate] | None = None
    # E10a notes (append-only on write; server sets recorded_by if not provided)
    notes: list[StudentNoteCreate] | None = None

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
    # Campuses use composite ids ("<institution>:<code>", up to the
    # String(50) column) — the old 20-char cap rejected real campus ids.
    campus_id: str | None = Field(None, max_length=50)
    section_id: str | None = Field(None, max_length=50)
    class_level: str | None = Field(None, max_length=60, description="Institution-defined class level from the program's class_levels")
    batch_year: int | None = None
    academic_year: str | None = Field(None, max_length=7, description="YYYY-YY")
    batch_id: int | None = Field(None, description="admission_batches.id")
    admission_type: str | None = Field(None, max_length=30)
    quota: str | None = Field(None, max_length=30, description="Institution-configured reservation/category basis")
    term_id: str | None = Field(None, max_length=40, description="academic_terms.id for the intended term")
    fee_structure_id: str | None = Field(
        None, max_length=40, description="Preferred fee structure chosen in the wizard; agreement still happens via agree_fee."
    )
    attachment_ids: list[str] = Field(default_factory=list)

    @field_validator("dob")
    @classmethod
    def _dob_not_future(cls, value):
        return past_date(value)

    @field_validator("student_email", "guardian_email", "contact_emails")
    @classmethod
    def _emails_valid(cls, value):
        return email_format(value)

    @field_validator("guardians")
    @classmethod
    def _guardian_emails_valid(cls, value):
        if value:
            for guardian in value:
                guardian.email = email_format(guardian.email)
        return value

    @field_validator("contacts")
    @classmethod
    def _contact_emails_valid(cls, value):
        if value:
            for contact in value:
                contact.email = email_format(contact.email)
        return value


class PublicAdmissionApply(BaseModel):
    """Unauthenticated online application (public portal)."""

    student_name: str = Field(..., min_length=1, max_length=150)
    dob: date | None = None
    gender: str | None = Field(None, max_length=10)
    address: str | None = None
    city: str | None = Field(None, max_length=80)
    state_name: str | None = Field(None, max_length=80)
    pincode: str | None = Field(None, max_length=12)
    previous_school: str | None = Field(None, max_length=200)
    previous_class: str | None = Field(None, max_length=60)
    previous_percentage: float | None = None
    guardian_name: str | None = Field(None, max_length=150)
    guardian_relation: str | None = Field(None, max_length=30)
    guardian_phone: str | None = Field(None, max_length=20)
    guardian_email: str | None = Field(None, max_length=255)
    programme_id: str | None = Field(None, max_length=20)
    section_id: str | None = Field(None, max_length=50)
    class_level: str | None = Field(None, max_length=60)
    academic_year: str | None = Field(None, max_length=7)
    admission_type: str | None = Field(None, max_length=30)
    quota: str | None = Field(None, max_length=30)
    term_id: str | None = Field(None, max_length=40)
    category: str | None = Field(None, max_length=20, description="Admission service enabled by the institution")
    campus_id: str | None = Field(None, max_length=50)
    remarks: str | None = None

    @field_validator("dob")
    @classmethod
    def _dob_not_future(cls, value):
        return past_date(value)

    @field_validator("guardian_email")
    @classmethod
    def _guardian_email_valid(cls, value):
        return email_format(value)


class DocumentVerifyRequest(BaseModel):
    verified: bool


class AttestRequest(BaseModel):
    """Mark an onboarding tab as attested-none (truthfully empty)."""

    tab: str = Field(..., min_length=3, max_length=30, description="medical | siblings | notes | family_photos")


class GuardianOtpSendRequest(BaseModel):
    phone: str = Field(..., min_length=7, max_length=20)
    # Optional personalisation for the welcome message (pre-admission wizard).
    # The institution name is always derived server-side from the tenant.
    parent_name: str | None = Field(None, max_length=120)
    student_name: str | None = Field(None, max_length=120)


class GuardianOtpVerifyRequest(BaseModel):
    phone: str = Field(..., min_length=7, max_length=20)
    code: str = Field(..., min_length=6, max_length=6)


class AdmissionGuardianOtpVerifyRequest(BaseModel):
    """Verify an OTP issued for one admission (approval dialog)."""

    code: str = Field(..., min_length=6, max_length=6)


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


class AdmissionCommit(AdmissionCreate):
    """Unified intake: create the admission and student in one call.

    ``admission_no`` is supplied by hand by the office staff when they manage
    numbering; when omitted, the tenant's series allocates one automatically.
    """

    admission_no: str | None = Field(None, max_length=40)
    roll_number: str | None = Field(None, max_length=30)
    academic_year: str = Field(..., min_length=4, max_length=9, description="e.g. 2026-27")
    semester: str = Field("1", max_length=20)


class AdmissionEnrol(BaseModel):
    """Stage 3 - create the student."""

    roll_number: str = Field(..., min_length=1, max_length=30)
    academic_year: str = Field(..., min_length=4, max_length=9, description="e.g. 2026-27")
    semester: str = Field("1", max_length=20)


class AdmissionEdit(AdmissionCreate):
    """Full administrative edit of an existing admission (any workflow state)."""

    admission_no: str | None = Field(None, max_length=40)
    roll_number: str | None = Field(None, max_length=30)


class AdmissionFacilityCustomize(BaseModel):
    """Service-context facilities (hostel / transport) changed from the customizer."""

    hostel_allotted: bool | None = None
    transport_allotted: bool | None = None
    bus_route: str | None = Field(None, max_length=120)
    stage: str | None = Field(None, max_length=80)


class AdmissionCustomize(BaseModel):
    """Administrative changes to an existing admission (draft or enrolled)."""

    admission_no: str | None = Field(None, max_length=40)
    roll_number: str | None = Field(None, max_length=30)
    admission_date: date | None = None
    date_of_joining: date | None = None
    academic_year: str | None = Field(None, max_length=7)
    class_level: str | None = Field(None, max_length=60)
    programme_id: str | None = Field(None, max_length=20)
    section_id: str | None = Field(None, max_length=50)
    term_id: str | None = Field(None, max_length=40)
    campus_id: str | None = Field(None, max_length=50)
    batch_year: int | None = None
    admission_type: str | None = Field(None, max_length=30)
    category: str | None = Field(None, max_length=20)
    quota: str | None = Field(None, max_length=30)
    branch: str | None = Field(None, max_length=80)
    study_session: str | None = Field(None, max_length=10)
    fee_structure_id: str | None = Field(None, max_length=40)
    office_use: AdmissionFacilityCustomize | None = None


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
    class_level: str | None = None
    roll_number: str | None = None
    fee_structure_id: str | None = None
    student_id: str | None = None
    created_at: str | None = None
    # E1 nested
    guardians: list[StudentGuardianOut] = []
    addresses: list[StudentAddressOut] = []
    contacts: list[AdmissionContactOut] = []
    medical_note: StudentMedicalNoteOut | None = None
    medical_observations: list[StudentMedicalObservationOut] = []
    illness_records: list[StudentIllnessRecordOut] = []
    office_use: StudentOfficeUseOut | None = None
    documents: list[StudentDocumentOut] = []
    family_photos: list[StudentFamilyPhotoOut] = []
    siblings: list[StudentSiblingOut] = []
    notes: list[StudentNoteOut] = []


class AdmissionListOut(BaseModel):
    items: list[AdmissionOut]
    total: int
    limit: int
    offset: int
