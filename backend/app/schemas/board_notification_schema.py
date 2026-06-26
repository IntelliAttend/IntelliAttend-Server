from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class BoardNotificationCreate(BaseModel):
    smart_board_id: str = Field(..., description="Board identifier (e.g. IASB-4208)")
    title: Optional[str] = Field(None, description="Headline text. Defaults to 'Notification' on the board.")
    body: Optional[str] = Field(None, description="Full notification message body.")
    type: Optional[str] = Field(None, description="Category: emergency, alert, warning, attendance, system, message, info")
    duration_seconds: Optional[int] = Field(None, description="Display duration for overlay/reminder modes. Client default applied when absent.")


class BoardNotificationBatchCreate(BaseModel):
    notifications: list[BoardNotificationCreate]


class BoardNotificationResponse(BaseModel):
    id: str
    smart_board_id: str
    title: str
    body: str
    type: str
    created_at: datetime
    read: bool
