"""
Pydantic schemas for student endpoints
"""

from datetime import time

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
    start_time: str # HH:MM format
    end_time: str # HH:MM format
    status: str # current, upcoming, completed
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
    wifi_ssid: str | None
    wifi_bssid: str | None
    ble_beacons: list[str]  # UUID list


class DeviceRegistrationRequest(BaseModel):
    """Request schema for GPay-style device binding"""

    student_id: str
    device_id: str


class RegistrationInitiateRequest(BaseModel):
    """Step 1: Initiation with user ID"""

    user_id: str  # unified identifier


class RegistrationVerifyRequest(BaseModel):
    """Step 2: Verification with OTP"""

    user_id: str
    otp: str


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
    """Step 3: Completion with nested mobile payload"""
    user_id: str
    password: str
    device_info: DeviceInfo
    security_metadata: SecurityMetadata | None = None
