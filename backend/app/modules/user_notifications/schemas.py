from pydantic import BaseModel, Field
from typing import Literal, Optional


class SendUserNotificationRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=255, description="Notification title")
    body: str = Field(..., min_length=1, description="Notification body text")
    priority: Literal["P1", "P2", "P3"] = Field("P2", description="Priority level")
    notification_type: Literal[
        "broadcast", "emergency", "attendance", "academic", "placement", "system", "chat"
    ] = Field("system", description="Type of notification")
    requires_acknowledgement: bool = Field(False, description="Whether recipient must acknowledge")
    severity: Optional[int] = Field(None, ge=0, le=10, description="Severity level 0-10")


class SendUserNotificationResponse(BaseModel):
    success: bool
    notification_id: str
    message: str
