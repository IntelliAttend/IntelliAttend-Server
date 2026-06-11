"""
Pydantic schemas for the Student Attendance Report endpoint.

Three major blocks in the response:
  1. HorizonAggregator  — bunk buffer & recovery streak calculations
  2. OfflineSyncChannel — PRESENT vs PENDING_AUDIT quarantine breakdown
  3. ChronoBehavioral   — absentee time-slot clustering & anomaly insights
"""

from pydantic import BaseModel, Field


class SubjectHorizon(BaseModel):
    subject_id: str = Field(..., description="Subject identifier")
    subject_name: str = ""
    total_sessions: int = 0
    present_count: int = 0
    absent_count: int = 0
    attendance_ratio: float = 0.0
    bunk_buffer: int = Field(
        0,
        description="Consecutive upcoming sessions the student can skip "
        "before the ratio drops below 75%",
    )
    recovery_streak: int | None = Field(
        None,
        description="Consecutive sessions the student must attend to push "
        "the ratio back to 75% (null if already ≥ 75%)",
    )


class HorizonAggregator(BaseModel):
    subjects: list[SubjectHorizon] = Field(
        default_factory=list,
        description="Per-subject horizon calculations",
    )


class OfflineSyncRecord(BaseModel):
    session_id: str
    status: str = Field(..., description="present | pending_audit")
    subject_id: str = ""
    subject_name: str = ""
    recorded_at_ms: int = 0
    trust_score: int = 0


class OfflineSyncChannel(BaseModel):
    present_count: int = 0
    pending_audit_count: int = 0
    records: list[OfflineSyncRecord] = Field(
        default_factory=list,
        description="All attendance records, labelled by sync state",
    )


class ChronoSlot(BaseModel):
    day_of_week: str = Field(..., description="Monday, Tuesday, ...")
    time_slot: str = Field(..., description="Morning, Afternoon, Evening")
    absent_count: int = 0


class ChronoBehavioralPattern(BaseModel):
    absent_by_slot: list[ChronoSlot] = Field(
        default_factory=list,
        description="Absentee distribution across day-of-week × time-slot",
    )
    absentee_rate: float = 0.0
    behavioral_insights: list[str] = Field(
        default_factory=list,
        description="Contextual warnings when anomaly thresholds are breached",
    )


class ReportResponse(BaseModel):
    student_id: str
    generated_at_ms: int = Field(
        ..., description="Server timestamp when the report was generated"
    )
    horizon: HorizonAggregator = Field(
        default_factory=HorizonAggregator,
    )
    offline_sync: OfflineSyncChannel = Field(
        default_factory=OfflineSyncChannel,
    )
    behavioral: ChronoBehavioralPattern = Field(
        default_factory=ChronoBehavioralPattern,
    )
