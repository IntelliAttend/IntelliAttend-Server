from datetime import datetime
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field


class GatePassStatus(str, Enum):
    ACTIVE = "active"
    CONSUMED = "consumed"
    EXPIRED = "expired"


class SyncType(str, Enum):
    ONLINE_LIVE = "online_live"
    OFFLINE_SYNC = "offline_sync"


class GatePassCreate(BaseModel):
    student_roll_number: str
    ttl_minutes: int = Field(default=30, ge=5, le=1440)


class GatePassResponse(BaseModel):
    id: str
    student_id: str
    student_name: str
    roll_number: str
    issued_at: datetime
    expires_at: datetime
    status: GatePassStatus
    token: Optional[str] = None


class ScanRequest(BaseModel):
    watchman_id: str
    gate_id: str
    scanned_jwt: str


class OfflineAuditLog(BaseModel):
    token_id: str
    student_id: str
    roll_number: str
    gate_id: str
    watchman_id: str
    exit_timestamp: datetime


class SyncOfflineLogs(BaseModel):
    logs: List[OfflineAuditLog]


class ManualExitRequest(BaseModel):
    student_roll_number: str
    watchman_id: str
    gate_id: str


class PerimeterLookupResponse(BaseModel):
    student_id: str
    student_name: str
    student_photo_url: Optional[str] = None
    roll_number: str
    active_pass: Optional[GatePassResponse] = None


class PublicKeyResponse(BaseModel):
    public_key: str
