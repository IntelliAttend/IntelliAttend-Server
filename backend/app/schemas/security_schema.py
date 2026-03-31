from pydantic import BaseModel, Field
from typing import Optional, Dict, Any
from datetime import datetime

class SecurityEventCreate(BaseModel):
    event_type: str = Field(..., pattern="^(DEVICE_MISMATCH|SMARTBOARD_SPOOF|ROOTED_DEVICE|LOCATION_SPOOF|UNAUTHORIZED_ACCESS)$")
    user_id: Optional[str] = None
    role: Optional[str] = None
    description: str
    metadata: Dict[str, Any] = Field(default_factory=dict) # device_id, room_id, ip_address etc.
    severity: str = "HIGH" # LOW, MEDIUM, HIGH, CRITICAL

class SecurityEventResponse(SecurityEventCreate):
    id: str
    timestamp: datetime
    is_resolved: bool = False
    resolved_by: Optional[str] = None
    resolved_at: Optional[datetime] = None

class ForceClearRequest(BaseModel):
    user_id: str
    reason: str = "Authorized device replacement"
