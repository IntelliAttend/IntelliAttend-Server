from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class BoardNotificationCreate(BaseModel):
    smart_board_id: str = Field(..., description="Board identifier (e.g. IASB-4208)")
    title: Optional[str] = Field(
        None, description="Headline text. Defaults to 'Notification' on the board."
    )
    body: Optional[str] = Field(None, description="Full notification message body.")
    type: Optional[str] = Field(
        None, description="Category: emergency, alert, warning, attendance, system, message, info"
    )
    priority: str = Field(
        "P3", description="P0 (emergency) / P1 (alert) / P2 (warning) / P3 (info)"
    )
    display_mode: str = Field("default", description="full_screen / overlay / reminder / default")
    duration_seconds: Optional[int] = Field(
        None,
        description="Display duration for overlay/reminder modes. Client default applied when absent.",
    )
    requires_acknowledgement: bool = Field(
        False, description="Whether the board user must acknowledge this notification"
    )
    location: Optional[str] = Field(None, description="P0 emergency: location description")
    safe_exit: Optional[str] = Field(None, description="P0 emergency: safe exit route")
    assembly_point: Optional[str] = Field(None, description="P0 emergency: assembly point")
    precautionary_steps: Optional[list[str]] = Field(
        None, description="P0 emergency: list of precautionary steps"
    )


class BoardNotificationBatchCreate(BaseModel):
    notifications: list[BoardNotificationCreate]


class BoardNotificationResponse(BaseModel):
    id: str
    smart_board_id: str
    title: Optional[str] = None
    body: Optional[str] = None
    type: str = "info"
    priority: str = "P3"
    display_mode: str = "default"
    duration_seconds: Optional[int] = None
    requires_acknowledgement: bool = False
    location: Optional[str] = None
    safe_exit: Optional[str] = None
    assembly_point: Optional[str] = None
    precautionary_steps: Optional[list[str]] = None
    created_at: datetime
    read: bool = False
