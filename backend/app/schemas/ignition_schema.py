from datetime import datetime

from pydantic import BaseModel, Field


class IgnitionRequest(BaseModel):
    smartboard_id: str = Field(..., description="The SmartBoard ID (e.g. IASB-4208)")
    faculty_id: str = Field(..., description="Faculty email or Firebase UID")
    classroom_id: str = Field(..., description="Classroom ID the board is bound to")
    section_id: str = Field(..., description="Section enrolled in this slot")
    subject_id: str = Field(..., description="Subject code for this session")
    slot_id: str | None = Field(None, description="Timetable slot ID (scheduled class). Matches preflight derivation.")


class IgnitionResponse(BaseModel):
    status: str = "otp_sent"
    session_id: str
    expires_at: datetime | None = None
    message: str = "OTP sent to faculty device. Check your email."


class ActivateRequest(BaseModel):
    session_id: str = Field(..., description="Session ID from ignition phase")
    otp: str = Field(..., min_length=6, max_length=6, description="6-digit OTP from faculty email")
    device_id: str = Field(..., description="SmartBoard hardware device ID for dual-lock verification")


class ActivateResponse(BaseModel):
    status: str = "activated"
    session_id: str
    session_secret: str
    server_timestamp_ms: int
    message: str = "Session activated successfully"
