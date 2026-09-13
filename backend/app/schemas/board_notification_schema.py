from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class BoardNotificationCreate(BaseModel):
    smart_board_id: str = Field(..., description="Board identifier (e.g. IASB-4208)")
    title: str | None = Field(
        default=None, description="Headline text. Defaults to 'Notification' on the board."
    )
    body: str | None = Field(default=None, description="Full notification message body.")
    type: str | None = Field(
        default=None,
        description="Category: emergency, alert, warning, attendance, system, message, info",
    )
    priority: str = Field(
        default="P3", description="P0 (emergency) / P1 (alert) / P2 (warning) / P3 (info)"
    )
    display_mode: str = Field(
        default="default", description="full_screen / overlay / reminder / default"
    )
    duration_seconds: int | None = Field(
        default=None,
        description="Display duration for overlay/reminder modes. Client default applied when absent.",
    )
    requires_acknowledgement: bool = Field(
        default=False, description="Whether the board user must acknowledge this notification"
    )
    location: str | None = Field(default=None, description="P0 emergency: location description")
    safe_exit: str | None = Field(default=None, description="P0 emergency: safe exit route")
    assembly_point: str | None = Field(default=None, description="P0 emergency: assembly point")
    precautionary_steps: list[str] | None = Field(
        default=None, description="P0 emergency: list of precautionary steps"
    )


class BoardNotificationBatchCreate(BaseModel):
    notifications: list[BoardNotificationCreate]


class BoardNotificationResponse(BaseModel):
    id: str
    smart_board_id: str
    title: str | None = None
    body: str | None = None
    type: str = "info"
    priority: str = "P3"
    display_mode: str = "default"
    duration_seconds: int | None = None
    requires_acknowledgement: bool = False
    location: str | None = None
    safe_exit: str | None = None
    assembly_point: str | None = None
    precautionary_steps: list[str] | None = None
    created_at: datetime
    read: bool = False
