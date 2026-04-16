"""
Pydantic schemas for attendance submission and verification
"""

from datetime import datetime

from pydantic import BaseModel


class BLESample(BaseModel):
    """Single BLE beacon detection"""

    uuid: str
    rssi: int
    timestamp: datetime


class ScanSampleData(BaseModel):
    """Collection of sensor scan samples from prewarm phase"""

    ble_samples: list[BLESample] | None = []
    wifi_ssid: str | None = None
    wifi_bssid: str | None = None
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
    ble_score: float
    wifi_score: float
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


class BLESignal(BaseModel):
    uuid: str
    rssi: int


class AttendanceSubmissionRequest(BaseModel):
    """Attendance submission from mobile app (v1.2.1)"""

    student_id: str
    session_id: str
    qr_token: str
    gps_coords: GPSCoords
    wifi_bssid: str
    ble_signal: BLESignal
    timestamp: int  # Unix milliseconds
    device_fingerprint_hash: str
    integrity_token: str | None = None
    integrity_nonce: str | None = None
    is_offline: bool | None = False
    biometric_verified: bool | None = False


class AttendanceSubmissionResponse(BaseModel):
    """Response for attendance submission (Controller Version)"""

    success: bool
    message: str
    attendance_id: str | None = None
    status: str | None = None
    trust_score: int | None = None
    flags: list[str] | None = []
