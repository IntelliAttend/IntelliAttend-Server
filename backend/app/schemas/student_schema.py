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
    IntelliAttend SmartBoard — QR Token Protocol v6.1 (Spatial Auth)

    Comprehensive submission from the student app. Contains the decomposed QR
    parts plus the spatial / device / biometric evidence required by the
    Trust Engine. The server reconstructs the IATT::payload::signature token
    internally for HMAC validation when `scanned_token` is not provided.
    """

    # Identity
    session_id: str = Field(..., description="Active session identifier")
    student_id: str = Field(..., description="Student email address (e.g., 23n31a6645@mrcet.ac.in)")
    student_name: str | None = Field(None, description="Display name (optional; falls back to JWT)")

    # QR token — decomposed (preferred) or full (legacy)
    qr_payload: str | None = Field(None, description="Base64 payload from the IATT QR")
    qr_signature: str | None = Field(None, description="HMAC-SHA256 hex signature from the IATT QR")
    scanned_token: str | None = Field(
        None, description="Full IATT::payload::signature token (legacy form)"
    )

    # Spatial evidence
    gps_latitude: float = Field(..., description="Student GPS latitude")
    gps_longitude: float = Field(..., description="Student GPS longitude")
    gps_accuracy: float = Field(1.0, description="GPS accuracy in meters")

    # Device evidence
    device_fingerprint: str = Field(..., description="Stable hardware fingerprint")
    timestamp: int = Field(..., description="Client clock at scan time (ms since epoch)")

    # Optional integrity / context
    integrity_token: str | None = None
    integrity_nonce: str | None = None
    is_offline: bool = Field(False, description="True if the student was offline at scan time")
    biometric_verified: bool = Field(False, description="Did the student authenticate biometrically?")
    grid_index: int = Field(0, description="Optional seat/grid index")

    @field_validator("student_id")
    @classmethod
    def normalize_student_id(cls, v: str) -> str:
        """Accept email, roll number, or UID - normalize to lowercase for comparison."""
        if isinstance(v, str):
            return v.strip().lower()
        return v

    def reconstruct_token(self) -> str:
        """Build the full IATT::payload::signature string the validator expects."""
        if self.scanned_token:
            return self.scanned_token
        if self.qr_payload and self.qr_signature:
            return f"IATT::{self.qr_payload}::{self.qr_signature}"
        raise ValueError(
            "Submission must include either scanned_token or both qr_payload and qr_signature."
        )
