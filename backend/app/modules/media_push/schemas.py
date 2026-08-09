from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class TargetConfig(BaseModel):
    board_ids: list[str] | None = Field(None, description="Specific board IDs")
    building: str | None = Field(None, description="Building name filter")
    floor: str | None = Field(None, description="Floor filter")
    department: str | None = Field(None, description="Department filter (academic)")
    section: str | None = Field(None, description="Section filter (academic)")
    timetable_condition: str | None = Field(
        None,
        description="Timetable filter: on_break | no_class | has_class_in_X_min",
    )
    timetable_minutes: int | None = Field(
        None, description="Minutes for has_class_in_X_min condition"
    )


class ScheduleConfig(BaseModel):
    recurrence: str = Field(
        ..., description="daily | weekdays | weekly | custom"
    )
    start_time: str = Field(..., description="HH:MM start time")
    end_time: str = Field(..., description="HH:MM end time")
    days_of_week: list[int] | None = Field(
        None, description="0=Mon..6=Sun, null=all days"
    )
    start_date: str | None = Field(None, description="YYYY-MM-DD")
    end_date: str | None = Field(None, description="YYYY-MM-DD")


class MediaPushRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    media_url: str = Field(..., description="R2 presigned URL of uploaded media")
    media_type: str = Field(..., description="video | image")
    display_duration_seconds: int | None = Field(
        None, description="Auto-clear after N seconds. Null = until cleared."
    )
    target_config: TargetConfig = Field(...)
    schedule: ScheduleConfig | None = Field(
        None, description="Null = immediate push. Set for recurring."
    )


class MediaPushClearRequest(BaseModel):
    pass


class MediaPushResponse(BaseModel):
    id: str
    title: str
    media_url: str
    media_type: str
    status: str
    display_duration_seconds: int | None = None
    target_config: dict[str, Any]
    schedule_config: dict[str, Any] | None = None
    created_by: str
    started_at: datetime | None = None
    expires_at: datetime | None = None
    created_at: datetime


class MediaPushActionResult(BaseModel):
    id: str
    title: str
    status: str
    targeted_count: int
    ws_delivered_count: int
    rest_fallback_count: int


class MediaPushActiveResponse(BaseModel):
    pushes: list[MediaPushResponse]


class MediaPushScheduleResponse(BaseModel):
    id: str
    title: str
    media_url: str
    media_type: str
    status: str
    schedule_config: dict[str, Any]
    next_fire_at: datetime | None = None
    last_fired_at: datetime | None = None
    created_at: datetime
