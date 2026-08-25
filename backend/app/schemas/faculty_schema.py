"""
Pydantic schemas for faculty endpoints
"""

import enum
from datetime import datetime

from pydantic import BaseModel, Field


class CorrectionReason(str, enum.Enum):
    late_arrival = "late_arrival"
    missed_scan = "missed_scan"
    system_error = "system_error"
    other = "other"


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
    course_code: str | None = None
    student_count: int = 0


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
    status: str  # upcoming, current, completed
    can_start: bool


class FacultyScheduleResponse(BaseModel):
    """Daily schedule for a faculty"""

    date: str
    day: str
    current_time: str
    classes: list[SlotDetail]


class OTPResponse(BaseModel):
    """OTP for SmartBoard linking with rotation metadata"""

    otp: str
    expires_at: datetime
    current_time: datetime
    seconds_remaining: int
    session_id: str
    websocket_url: str | None = None


class OTPRefreshRequest(BaseModel):
    """Request to refresh OTP for an existing session"""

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


class DaySchedule(BaseModel):
    """Schedule for a specific day"""

    day: str
    classes: list[SlotDetail]


class AdhocSlotDetail(SlotDetail):
    """Detail of an ad-hoc/unexpected class"""

    date: str
    assignment_note: str | None = None


class FacultyCohortV2(BaseModel):
    """A cohort (section + course) assigned to a faculty"""

    section_id: str
    section_name: str
    course_code: str
    course_name: str
    short_name: str | None = None
    academic_year: str | None = None
    semester: str | None = None


class FacultyHydrateResponse(BaseModel):
    """Faculty hydration response — matches mobile app expectations"""

    profile: dict
    faculty_profile: dict
    cohorts: list[FacultyCohortV2]
    schedule: dict[str, list[dict]]
    schedule_list: list[dict]
    rosters: dict[str, list[dict]]
    topics: dict[str, list[dict]] = {}
    attendance_stats: dict[str, dict] = {}
    adhoc_sessions: list[dict]
    manifest_hash: str
    manifest_version: int = 1
    current_server_time: str
    timezone: str = "Asia/Kolkata"


# ── School Attendance Marking ──────────────────────────────────────────


class MarkAttendanceRequest(BaseModel):
    session_id: str
    student_id: str
    status: str = "present"
    reason_code: str | None = None
    notes: str | None = None
    source: str = "smartboard"


class BulkMarkRequest(BaseModel):
    session_id: str
    student_ids: list[str]
    status: str = "present"
    reason_code: str | None = None
    source: str = "smartboard"


class RosterStudent(BaseModel):
    student_id: str
    name: str
    roll_number: str | None = None
    status: str = "pending"


class SessionRosterResponse(BaseModel):
    session_id: str
    section_id: str
    course_code: str
    subject_name: str
    students: list[RosterStudent]
    stats: AttendanceStats


class DailyRegisterEntry(BaseModel):
    student_id: str
    name: str
    roll_number: str | None = None
    period_1: str | None = None
    period_2: str | None = None
    period_3: str | None = None
    period_4: str | None = None
    period_5: str | None = None
    period_6: str | None = None
    period_7: str | None = None
    period_8: str | None = None


class DailyRegisterResponse(BaseModel):
    date: str
    section_id: str
    section_name: str
    students: list[DailyRegisterEntry]


# ── Kept for backward compatibility ────────────────────────────────────


class FacultySyncResponse(BaseModel):
    """Unified synchronization response for faculty"""

    faculty_id: str
    name: str
    email: str
    department_id: str
    designation: str | None = None
    cohorts: list[FacultyCohort]
    weekly_schedule: list[DaySchedule]
    adhoc_sessions: list[AdhocSlotDetail]
    current_server_time: datetime
    timezone: str = "UTC"


class AdhocAssignmentRequest(BaseModel):
    """Request to assign an unexpected class to a faculty"""

    faculty_id: str
    subject_id: str
    section_id: str
    classroom_id: str
    date: str  # YYYY-MM-DD
    start_time: str  # HH:MM
    end_time: str  # HH:MM
    slot_number: int | None = None
    note: str | None = None


class DeviceRegisterRequest(BaseModel):
    """Request to bind a hardware device to a faculty account"""

    device_id: str
    device_model: str | None = None
    device_brand: str | None = None
    os_version: str | None = None
    fingerprint: str | None = None


class DeviceRegisterResponse(BaseModel):
    """Response after device binding"""

    success: bool
    message: str
    device_id: str
    registered_at: datetime


class CorrectionRequest(BaseModel):
    session_id: str
    student_id: str
    reason: CorrectionReason
    notes: str | None = None


class CorrectionResponse(BaseModel):
    success: bool
    attendance_id: str
    student_id: str
    session_id: str
    reason: CorrectionReason
    marked_by: str = "faculty_correction"


class BatchAttendanceRecord(BaseModel):
    student_id: str
    status: str = Field(..., pattern="^(present|absent|late|leave)$")


class BatchAttendanceRequest(BaseModel):
    session_id: str
    section_id: str
    course_code: str
    records: list[BatchAttendanceRecord] = Field(..., min_length=1)
    notes: str | None = None


class BatchAttendanceResponse(BaseModel):
    success: bool
    session_id: str
    marked_count: int
    skipped_count: int
    errors: list[dict] = []
