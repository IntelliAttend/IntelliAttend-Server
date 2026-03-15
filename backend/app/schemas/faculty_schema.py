"""
Pydantic schemas for faculty endpoints
"""

from datetime import datetime

from pydantic import BaseModel


class SessionCreateRequest(BaseModel):
    """Request to create new session"""

    slot_id: str | None = None
    class_id: str | None = None


class FacultyCohort(BaseModel):
    """A unique cohort (Year + Section + Subject) assigned to a faculty"""
    year: int
    section_id: str
    section_name: str
    subject_id: str
    subject_name: str
    subject_code: str


class FacultyCohortsResponse(BaseModel):
    """List of all cohorts assigned to a faculty"""
    faculty_id: str
    cohorts: list[FacultyCohort]


class SlotDetail(BaseModel):
    """Detail of a specific timetable slot"""
    slot_id: str
    subject_name: str
    subject_code: str
    section_name: str
    room_number: str
    start_time: str
    end_time: str
    status: str # upcoming, current, completed
    can_start: bool


class FacultyScheduleResponse(BaseModel):
    """Daily schedule for a faculty"""
    date: str
    day: str
    current_time: str
    classes: list[SlotDetail]


class OTPResponse(BaseModel):
    """OTP for SmartBoard linking"""

    otp: str
    expires_at: datetime
    session_id: str


class QRGenerateRequest(BaseModel):
    """Request to generate QR token"""

    session_id: str
    otp: str  # Verify OTP before generating QR


class QRTokenResponse(BaseModel):
    """Generated QR token"""

    qr_token: str
    sequence_number: int
    expires_at: datetime


class AttendanceStats(BaseModel):
    """Live attendance statistics"""

    total_students: int
    present_count: int
    pending_count: int
    failed_count: int
    present_percentage: float


class StudentAttendanceStatus(BaseModel):
    """Individual student status"""

    student_id: str
    name: str
    status: str  # present/pending/failed
    confidence_score: float | None
    submitted_at: datetime | None


class LiveStatusResponse(BaseModel):
    """Live session status for faculty dashboard"""

    session_id: str
    status: str  # active/expired/completed
    stats: AttendanceStats
    students: list[StudentAttendanceStatus]
