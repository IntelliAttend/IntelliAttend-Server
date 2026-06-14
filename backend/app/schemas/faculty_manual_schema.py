"""
Pydantic schemas for faculty manual attendance marking
"""

from pydantic import BaseModel, Field


class FacultyManualMarkRequest(BaseModel):
    session_id: str
    student_id: str
    notes: str | None = Field(None, description="Optional remark from faculty")
    device_info: dict | None = Field(None, description="Device metadata")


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


class OfflineSyncRecord(BaseModel):
    student_id: str
    session_id: str
    status: str = Field("present", description="present or absent")
    timestamp: str | None = None


class OfflineSyncRequest(BaseModel):
    sync_batch_id: str = Field(..., description="Unique batch identifier for replay protection")
    sync_timestamp: int = Field(..., description="Unix timestamp of sync initiation")
    records: list[OfflineSyncRecord] = Field(..., min_length=1, description="Attendance records to sync")


class OfflineSyncResponse(BaseModel):
    success: bool
    synced_count: int
    results: list[dict]
