"""
Pydantic schemas for faculty manual attendance marking
"""

from pydantic import BaseModel, Field


class OfflineSyncRecord(BaseModel):
    student_id: str
    session_id: str
    status: str = Field("present", description="present or absent")
    timestamp: str | None = None


class OfflineSyncRequest(BaseModel):
    sync_batch_id: str = Field(..., description="Unique batch identifier for replay protection")
    sync_timestamp: int = Field(..., description="Unix timestamp of sync initiation")
    records: list[OfflineSyncRecord] = Field(
        ..., min_length=1, description="Attendance records to sync"
    )


class OfflineSyncResponse(BaseModel):
    success: bool
    synced_count: int
    results: list[dict]
