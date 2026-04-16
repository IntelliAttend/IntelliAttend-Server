"""
Gate Pass Schemas
"""

from datetime import datetime
from enum import Enum

from pydantic import BaseModel


class GatePassStatus(str, Enum):
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    USED = "USED"


class GatePassRequestType(str, Enum):
    MEDICAL_LEAVE = "MEDICAL_LEAVE"
    PERSONAL_LEAVE = "PERSONAL_LEAVE"
    OFFICIAL_DUTY = "OFFICIAL_DUTY"
    EMERGENCY = "EMERGENCY"


class GatePassRequest(BaseModel):
    """Initial request from Student App"""

    student_id: str
    request_type: GatePassRequestType
    target_hod_id: str
    requested_exit_time: datetime
    reason_notes: str
    device_hardware_id: str


class GatePassResponse(BaseModel):
    """Standard response from FastAPI"""

    status: GatePassStatus
    gatepass_id: str
    message: str


class GatePassVerificationResponse(BaseModel):
    """Response for Watchman app"""

    valid: bool
    student_name: str
    student_id: str
    exit_time: datetime
    status: str
    reason: str
