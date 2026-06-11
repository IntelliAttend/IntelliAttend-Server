"""
Pydantic schemas for faculty manual attendance marking
"""

from pydantic import BaseModel, Field


class FacultyManualMarkRequest(BaseModel):
    session_id: str
    student_id: str
    notes: str | None = Field(None, description="Optional remark from faculty")


class FacultyManualMarkResponse(BaseModel):
    success: bool
    message: str
    attendance_id: str | None = None
    status: str = "present"


class ManualAuditEntry(BaseModel):
    audit_id: str
    session_id: str
    student_id: str
    faculty_id: str
    marked_at: str
    notes: str | None = None
    ip_address: str | None = None
    device_info: str | None = None


class ManualAuditLogResponse(BaseModel):
    session_id: str
    entries: list[ManualAuditEntry]
    total: int
