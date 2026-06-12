"""
Pydantic schemas for student endpoints
"""

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class StudentProfile(BaseModel):
    """
    Unified Student Profile Schema
    Ensures consistent data mapping from Firestore to Mobile App
    """

    student_id: str = Field(..., alias="roll_number")
    roll_number: str
    name: str = "Student"
    email: EmailStr
    phone_number: str | None = None
    branch: str | None = None
    year_of_study: str | None = None
    semester: str | None = None
    section_id: str | None = None
    primary_classroom: str | None = None
    parent_name: str | None = None
    parent_phone: str | None = None
    lifetime_in_college: str | None = None
    attendance_percentage: float = 0.0
    is_registered: bool = False
    profile_pic_url: str | None = None

    @field_validator("roll_number", "student_id", mode="before")
    @classmethod
    def normalize_roll(cls, v):
        if isinstance(v, str):
            return v.strip().lower()
        return v

    model_config = ConfigDict(populate_by_name=True, from_attributes=True)


class ClassSchedule(BaseModel):
    """Refined Class schedule item for mobile usage"""

    slot_id: str
    subject_name: str
    subject_code: str
    faculty_name: str
    room_number: str
    start_time: str  # HH:MM format
    end_time: str  # HH:MM format
    status: str  # current, upcoming, completed
    geofence: dict | None = None


class StudentTimetableResponse(BaseModel):
    """Unified timetable response for students"""

    date: str
    day: str
    current_time: str
    section_id: str
    total_classes: int
    classes: list[ClassSchedule]


class TimetableResponse(BaseModel):
    """Student timetable (Legacy wrapper)"""

    student: StudentProfile
    timetable: StudentTimetableResponse


class RoomData(BaseModel):
    """Room sensor configuration for student app"""

    latitude: float
    longitude: float
    geofence_radius: int


class DeviceRegistrationRequest(BaseModel):
    """Request schema for GPay-style device binding"""

    student_id: str
    device_id: str


class RegistrationInitiateRequest(BaseModel):
    """Step 1: Initiation with email ONLY (v3.2)"""

    email: EmailStr
    user_id: str | None = None  # Deprecated in v3.2


class RegistrationVerifyRequest(BaseModel):
    """Step 2: Verification with OTP and email (v3.2)"""

    email: EmailStr
    otp: str
    user_id: str | None = None  # Deprecated in v3.2


class DeviceInfo(BaseModel):
    device_id: str
    device_fingerprint: str
    brand: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    hardware: str | None = None
    os_version: str | None = None
    api_level: int | None = None
    device_status: str | None = None
    biometrics_enabled: bool | None = False
    is_rooted: bool | None = False
    app_version: str | None = None
    firebase_fid: str | None = None


class SecurityMetadata(BaseModel):
    integrity_nonce: str | None = None
    integrity_token: str | None = None


class RegistrationCompleteRequest(BaseModel):
    """Step 3: Completion with email and device info (v3.2)"""

    email: EmailStr
    password: str
    device_info: DeviceInfo
    user_id: str | None = None  # Deprecated in v3.2
    security_metadata: SecurityMetadata | None = None


class GPSData(BaseModel):
    latitude: float
    longitude: float
    accuracy: float


class LocationData(BaseModel):
    gps: GPSData | None = None


class AttendanceSubmissionRequest(BaseModel):
    """Request for marking attendance via QR scan (Legacy/Internal)"""

    session_id: str
    qr_token: str
    location_data: LocationData
    device_info: DeviceInfo
    is_offline: bool = False


class AttendanceVerifyRequest(BaseModel):
    """
    IntelliAttend SmartBoard — QR Token Protocol v6.0
    Request schema for the specific /verify endpoint used by the student app.
    """

    session_id: str = Field(..., description="Active session identifier")
    student_id: str = Field(..., description="Student roll number or unique ID")
    student_name: str = Field(..., description="Display name of the student")
    scanned_token: str = Field(..., description="The raw IATT::... token from the QR code")
    grid_index: int = Field(0, description="Optional seat/grid index")


class NonceResponse(BaseModel):
    nonce: str = Field(..., description="Cryptographically random, at least 32 bytes hex-encoded")


class ChallengeResponse(BaseModel):
    challenge: str = Field(..., description="Random hex string for KeyStore attestation challenge")


class EnrollmentContractRequest(BaseModel):
    public_key: str = Field(
        ...,
        description="Base64-encoded SEC 1 format EC public key",
    )
    attestation: str | None = Field(
        None,
        description="Optional. Android: comma-joined X.509 cert chain from KeyStore attestation. iOS: DCAppAttest assertion.",
    )


class EnrollmentContractResponse(BaseModel):
    status: str
    key_id: str
    message: str = ""
    enrolled_at: int
