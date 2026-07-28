"""
Pydantic schemas for attendance submission and verification.

K-12 model: SmartBoard tap-to-mark. Students do NOT use phones for attendance.
The original college model (QR scanning, GPS, trust scoring) does not apply.
"""

from datetime import datetime

from pydantic import BaseModel, validator


class AttendanceSubmissionRequest(BaseModel):
    """Legacy attendance submission schema (deprecated — kept for backward compatibility)."""

    student_id: str
    session_id: str
    qr_payload: str = ""
    qr_signature: str = ""
    gps_latitude: float = 0.0
    gps_longitude: float = 0.0
    gps_accuracy: float | None = 1.0
    device_fingerprint: str = ""
    timestamp: int = 0
    is_offline: bool | None = False

    @validator("student_id")
    def validate_student_id(cls, v):
        if "@" in v:
            raise ValueError("student_id must be a UID or Roll Number, not an email address.")
        return v


class AttendanceSubmissionResponse(BaseModel):
    """Response for attendance submission."""

    success: bool
    message: str
    attendance_id: str | None = None
    status: str | None = None
    flags: list[str] | None = []
