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


class AttendanceVerifyRequest(BaseModel):
    """
    IntelliAttend SmartBoard — QR Token Protocol v6.2 (Hardware-Bound)

    Comprehensive submission from the student app. Contains the decomposed QR
    parts plus hardware-backed signature, monotonic clock, spatial / device /
    biometric evidence required by the Trust Engine.
    """

    # Identity
    session_id: str = Field(..., description="Active session identifier")
    student_id: str = Field(..., description="Student email address (e.g., 23n31a6645@mrcet.ac.in)")
    student_name: str | None = Field(None, description="Display name (optional; falls back to JWT)")

    # Gate 0 — Keystore Hardware Signature
    signature: str | None = Field(
        None,
        description="ECDSA signature (hex, DER) over signed_payload_string",
    )
    signed_payload_string: str | None = Field(
        None,
        description="THE EXACT UTF-8 STRING that was signed by the hardware key. "
        "The server verifies the signature against this string byte-for-byte, "
        "then validates the embedded fields match the JSON body. "
        "This eliminates float formatting mismatches between Dart and Python. "
        "Format: 'session_id|roll_number|nonce|lat|lng|monotonic_timestamp_ms|platform'",
    )
    signature_nonce: str | None = Field(
        None, description="Cryptographic nonce used in the Gate 0 canonical payload"
    )
    platform: str | None = Field(
        None, pattern="^(android|ios)?$",
        description="Mobile OS platform — determines monotonic clock tolerance",
    )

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

    # Gate 2 — Hardware Integrity
    monotonic_timestamp_ms: int | None = Field(
        None,
        description="Device monotonic clock value (ms) at scan time — "
        "SystemClock.elapsedRealtime() on Android, mach_absolute_time() scaled to ms on iOS",
    )
    reboot_seq: int | None = Field(
        None, ge=1,
        description="Monotonic reboot counter — incremented each time the device reboots",
    )

    # Optional integrity / context
    integrity_token: str | None = None
    integrity_nonce: str | None = None
    is_rooted: bool = Field(False, description="True if the device is rooted/jailbroken")
    biometric_verified: bool = Field(False, description="Did the student authenticate biometrically?")
    grid_index: int = Field(0, description="Optional seat/grid index")
    was_offline: bool = Field(False, description="True if the scan was captured offline and queued")

    def reconstruct_token(self) -> str:
        """Build the full IATT::payload::signature string the validator expects."""
        if self.scanned_token:
            return self.scanned_token
        if self.qr_payload and self.qr_signature:
            return f"IATT::{self.qr_payload}::{self.qr_signature}"
        raise ValueError(
            "Submission must include either scanned_token or both qr_payload and qr_signature."
        )


class AttendanceVerifyContractRequest(BaseModel):
    """
    Contract-aligned request for POST /api/v1/student/attendance/verify.

    Matches the Mobile ↔ Server Contract exactly.

    v7.0 Compatibility:
    - session_id is optional when using v7.0 binary-packed QR tokens
      (resolved server-side from the 6-byte session ID hash in the token)
    - qr_signature is optional for v7.0 (HMAC is embedded in the binary payload)
    """

    student_id: str = Field(..., description="Firebase Auth UID")
    student_name: str | None = Field(None, description="Display name")
    session_id: str | None = Field(None, description="From decoded QR payload (optional for v7.0 tokens)")
    qr_payload: str = Field(..., description="Raw base64 payload from QR (or full v7.0 token without IATT:: prefix)")
    qr_signature: str | None = Field(None, description="HMAC from QR (not needed for v7.0 — embedded in binary)")
    is_v7: bool = Field(False, description="True if QR token uses v7.0 binary-packed format")
    gps_latitude: float = Field(..., description="From phone GPS")
    gps_longitude: float = Field(..., description="From phone GPS")
    gps_accuracy: float = Field(..., description="GPS accuracy in meters")
    device_fingerprint: str = Field(..., description="SHA-256 of device hardware identifiers")
    timestamp: int = Field(..., description="Phone's virtual clock time (epoch ms) when scan was processed")
    is_offline: bool = Field(False, description="True if scan was queued offline and submitted later")
    monotonic_timestamp: int | None = Field(
        None, description="SystemClock.elapsedRealtime() value — used for monotonic progression check"
    )
    reboot_seq: int | None = Field(
        None, ge=1,
        description="Monotonic reboot counter — incremented each time the device reboots",
    )
    crypto_signature: str | None = Field(
        None, description="ECDSA signature over session_id|student_id|nonce|lat|lng|monotonic_timestamp"
    )
    keystore_public_key: str | None = Field(
        None, description="Public key from Android KeyStore / iOS Secure Enclave"
    )
    nonce: str | None = Field(
        None, description="Server-issued nonce (online) or SHA-256 of qr_payload|qr_signature (offline)"
    )
    signed_payload_string: str | None = Field(
        None, description="The exact UTF-8 string that was signed by the hardware key"
    )
    biometric_verified: bool = Field(False, description="True if biometric auth succeeded before scan")

    # Idempotency
    client_request_id: str = Field(
        "", description="Client-generated idempotency key (also sent as Idempotency-Key header)"
    )

    # T-3 Anchor (GPS stillness verification)
    t3_lat: float = Field(default=0.0, description="GPS latitude at T-3 minutes before scan")
    t3_lng: float = Field(default=0.0, description="GPS longitude at T-3 minutes before scan")
    t3_acc: float = Field(default=0.0, description="GPS accuracy at T-3 minutes before scan")
    anchor_step_count: int | None = Field(None, description="Pedometer steps at T-3 anchor")
    pedometer_delta: int | None = Field(None, description="Steps walked since T-3 anchor")
    t3_timestamp_ms: int | None = Field(None, description="Epoch ms of T-3 anchor recording")

    # Shadow trail (breadcrumb GPS)
    shadow_trail: list[dict] | None = Field(None, description="Breadcrumb GPS trail points")


class AttendanceVerifyContractResponse(BaseModel):
    success: bool
    message: str
    attendance_id: str | None = None
    status: str
    trust_score: float | None = None
    flags: list[str] = []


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
    signed_payload_string: str | None = Field(
        None,
        description="THE EXACT UTF-8 STRING that was signed by the hardware key. "
        "The server verifies the signature against this string byte-for-byte, "
        "then validates the embedded fields match the JSON body. "
        "Format: 'session_id|roll_number|nonce|lat|lng|monotonic_timestamp_ms|platform'",
    )
    signature_nonce: str | None = Field(
        None, description="Cryptographic nonce used in the Gate 0 canonical payload"
    )
    platform: str | None = Field(
        None, pattern="^(android|ios)?$",
        description="Mobile OS platform — determines monotonic clock tolerance",
    )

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

    # Gate 2 — Hardware Integrity
    monotonic_timestamp_ms: int | None = Field(
        None,
        description="Device monotonic clock value (ms) at scan time — "
        "SystemClock.elapsedRealtime() on Android, mach_absolute_time() scaled to ms on iOS",
    )
    reboot_seq: int | None = Field(
        None, ge=1,
        description="Monotonic reboot counter — incremented each time the device reboots",
    )

    # Optional integrity / context
    integrity_token: str | None = None
    integrity_nonce: str | None = None
    is_rooted: bool = Field(False, description="True if the device is rooted/jailbroken")
    biometric_verified: bool = Field(False, description="Did the student authenticate biometrically?")
    grid_index: int = Field(0, description="Optional seat/grid index")
    was_offline: bool = Field(False, description="True if the scan was captured offline and queued")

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
