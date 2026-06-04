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


class ShadowTrailPoint(BaseModel):
    lat: float
    lng: float
    accuracy: float
    timestamp_ms: int

class AttendanceSubmissionRequest(BaseModel):
    """Attendance submission from mobile app (v7.0) - Aligned with Golden Contract"""

    student_id: str
    student_name: str | None = None
    session_id: str | None = None
    qr_payload: str
    qr_signature: str | None = None
    gps_latitude: float | None = None
    gps_longitude: float | None = None
    gps_accuracy: float | None = 5.0
    device_fingerprint: str
    timestamp: int  # Unix milliseconds
    is_offline: bool | None = False
    is_v7: bool | None = True
    monotonic_timestamp: int | None = None
    crypto_signature: str | None = None
    keystore_public_key: str | None = None
    nonce: str | None = None
    signed_payload_string: str | None = None
    biometric_verified: bool | None = False
    
    # T-3 & Pedometer signals
    t3_lat: float | None = None
    t3_lng: float | None = None
    t3_acc: float | None = None
    anchor_step_count: int | None = None
    pedometer_delta: int | None = None
    t3_timestamp_ms: int | None = None
    shadow_trail: list[ShadowTrailPoint] | None = []

    @validator("student_id")
    def validate_student_id(cls, v):
        # We allow email addresses now as they are primary keys in Firebase for this project
        return v


class AttendanceSubmissionResponse(BaseModel):
    """Response for attendance submission (Controller Version)"""

    success: bool
    message: str
    attendance_id: str | None = None
    status: str | None = None
    trust_score: int | None = None
    flags: list[str] | None = []
