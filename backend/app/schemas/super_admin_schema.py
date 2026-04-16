from typing import Any

from pydantic import BaseModel, EmailStr, Field


class AdminUserCreate(BaseModel):
    id: str = Field(..., min_length=3, description="Unique username/ID for the admin")
    password: str = Field(..., min_length=8)
    name: str
    email: EmailStr
    role: str = Field(..., pattern="^(admin|super_admin)$")


class TenantCreate(BaseModel):
    full_name: str = Field(..., min_length=3, description="Full name of the college/university")
    short_name: str = Field(
        ...,
        min_length=2,
        max_length=20,
        pattern="^[a-zA-Z0-9]+$",
        description="Short identifier for URL/ID generation",
    )
    address: str
    contact_email: EmailStr
    tier: str = Field("standard", pattern="^(standard|premium|enterprise)$")
    region: str = "Asia/Kolkata"
    max_students: int = 1000


class TenantResponse(BaseModel):
    tenant_id: str
    name: str
    status: str
    subscription_tier: str
    created_at: Any


class TenantUpdate(BaseModel):
    status: str | None = Field(None, pattern="^(ACTIVE|SUSPENDED|ARCHIVED)$")
    tier: str | None = Field(None, pattern="^(standard|premium|enterprise)$")


class GlobalConfigUpdate(BaseModel):
    qr_rotation_seconds: int | None = Field(None, ge=1, le=60)
    attendance_window_minutes: int | None = Field(None, ge=1, le=120)
    gps_radius_meters: int | None = Field(None, ge=10, le=500)
    ble_rssi_threshold: int | None = Field(None, ge=-100, le=-30)
    wifi_trust_strictness: str | None = Field(None, pattern="^(high|medium|low)$")
    fraud_detection_enabled: bool | None = None
    maintenance_mode: bool | None = None


class AuditLogResponse(BaseModel):
    id: str
    actor_id: str
    action_type: str
    resource: str
    resource_id: str
    details: dict[str, Any]
    ip_address: str | None = None
    timestamp: Any
