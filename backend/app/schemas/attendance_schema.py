"""
Pydantic schemas for attendance submission and verification
"""

from datetime import datetime

from pydantic import BaseModel, validator


class ScanSampleData(BaseModel):
    """Collection of sensor scan samples from prewarm phase"""

    gps_latitude: float | None = None
    gps_longitude: float | None = None
    gps_accuracy: float | None = None  # meters
    device_id: str


class AttendanceSubmitRequest(BaseModel):
    """Student attendance submission"""

    student_id: str  # Will be replaced by JWT token in production
    qr_token: str
    session_id: str
    scan_samples: ScanSampleData


class VerificationResult(BaseModel):
    """Verification result response"""

    status: str  # present/failed/pending
    confidence_score: float
    qr_valid: bool
    gps_score: float
    verification_notes: str  # Changed from 'message'


class AttendanceSubmitResponse(BaseModel):
    """Response after attendance submission"""

    success: bool
    attendance_id: int
    verification: VerificationResult  # Changed from 'result'


class GPSCoords(BaseModel):
    lat: float
    lng: float
    acc: float


class AttendanceSubmissionRequest(BaseModel):
    """Attendance submission from mobile app (v1.2.1) - Aligned with Golden Contract"""

    student_id: str
    session_id: str
    qr_payload: str
    qr_signature: str
    gps_latitude: float
    gps_longitude: float
    gps_accuracy: float | None = 1.0
    device_fingerprint: str
    timestamp: int  # Unix milliseconds
    integrity_token: str | None = None
    integrity_nonce: str | None = None
    is_offline: bool | None = False
    biometric_verified: bool | None = False

    @validator("student_id")
    def validate_student_id(cls, v):
        if "@" in v:
            raise ValueError("student_id must be a UID or Roll Number, not an email address.")
        return v


class AttendanceSubmissionResponse(BaseModel):
    """Response for attendance submission (Controller Version)"""

    success: bool
    message: str
    attendance_id: str | None = None
    status: str | None = None
    trust_score: int | None = None
    flags: list[str] | None = []
