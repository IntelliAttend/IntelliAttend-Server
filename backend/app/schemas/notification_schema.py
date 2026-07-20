from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

NotificationSourceType = Literal[
    "admin", "system", "attendance", "academic", "placement", "emergency"
]
NotificationType = Literal[
    "broadcast", "emergency", "attendance", "academic", "placement", "system", "chat"
]
NotificationPriority = Literal["P0", "P1", "P2", "P3"]
NotificationStatus = Literal["DRAFT", "SCHEDULED", "DISPATCHING", "ACTIVE", "EXPIRED", "ARCHIVED"]
ChannelStatus = Literal["pending", "delivered", "failed"]


class NotificationCreateRequest(BaseModel):
    title: str
    body: str
    priority: NotificationPriority = "P3"
    notification_type: NotificationType
    source_type: NotificationSourceType
    target_spec: dict[str, Any]
    requires_acknowledgement: bool = False
    severity: int | None = None
    display_mode: str | None = None
    duration_seconds: int | None = None
    scheduled_at: datetime | None = None
    expires_at: datetime | None = None


class NotificationUpdateRequest(BaseModel):
    title: str | None = None
    body: str | None = None
    priority: NotificationPriority | None = None
    status: NotificationStatus | None = None
    expires_at: datetime | None = None


class NotificationResponse(BaseModel):
    id: str
    institution_id: str
    version: int
    source_type: str
    notification_type: str
    priority: str
    severity: int | None
    status: str
    title: str | None
    body: str | None
    target_spec: dict[str, Any] | None
    audience_count: int | None
    audience_hash: str | None
    requires_acknowledgement: bool
    created_by: str | None
    created_at: datetime
    updated_at: datetime
    scheduled_at: datetime | None
    expires_at: datetime | None

    model_config = ConfigDict(from_attributes=True)


class NotificationDeliveryResponse(BaseModel):
    id: str
    notification_id: str
    user_id: str
    channels: list[str] | None
    ws_status: str | None
    fcm_status: str | None
    board_status: str | None
    acknowledged: bool
    acknowledged_at: datetime | None
    read: bool
    read_at: datetime | None
    dismissed: bool
    dismissed_at: datetime | None
    first_delivered_at: datetime | None
    error: str | None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class NotificationPreferenceResponse(BaseModel):
    channel: str
    priority_min: str
    enabled: bool

    model_config = ConfigDict(from_attributes=True)


class NotificationPreferenceUpdateRequest(BaseModel):
    channel: str
    priority_min: NotificationPriority = "P3"
    enabled: bool = True


class NotificationListResponse(BaseModel):
    notifications: list[NotificationResponse]
    total: int


class NotificationInboxItem(BaseModel):
    id: str
    notification_id: str | None
    type: str
    priority: str | None
    notification_type: str | None
    severity: int | None
    requires_acknowledgement: bool
    acknowledged: bool
    acknowledged_at: datetime | None
    dismissed: bool
    dismissed_at: datetime | None
    event_id: str | None
    title: str | None
    body: str | None
    data: dict[str, Any] | None
    read: bool
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class NotificationInboxResponse(BaseModel):
    notifications: list[NotificationInboxItem]
    total: int
    unread_count: int = 0


class TokenRegisterRequest(BaseModel):
    token: str
    platform: str | None = None


class TokenRegisterResponse(BaseModel):
    status: str
    device_token_id: str


class NotificationMetricResponse(BaseModel):
    notification_id: str
    sent_count: int
    ws_delivered: int
    fcm_sent: int
    fcm_delivered: int
    read_count: int
    ack_count: int
    dismiss_count: int

    model_config = ConfigDict(from_attributes=True)


class NotificationDeliveryStats(BaseModel):
    total_recipients: int = 0
    read_count: int = 0
    acknowledged_count: int = 0
    dismissed_count: int = 0
    read_percentage: float = 0.0


class NotificationAdminDetailResponse(NotificationResponse):
    delivery_stats: NotificationDeliveryStats | None = None
