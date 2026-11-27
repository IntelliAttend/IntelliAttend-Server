"""Request/response schemas for the RFID registry and adaptive access."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from app.modules.rfid.roles import unsupported_roles


class PhysicalCardCreate(BaseModel):
    uid: str = Field(min_length=4, max_length=32)
    technology: str = "MIFARE"
    printed_serial: str | None = None
    batch: str | None = None
    vendor: str | None = None
    acquired_at: datetime | None = None


class PhysicalCardOut(BaseModel):
    id: int
    uid: str
    technology: str
    printed_serial: str | None = None
    batch: str | None = None
    vendor: str | None = None
    state: str
    created_at: datetime

    model_config = {"from_attributes": True}


class AssignRequest(BaseModel):
    uid: str = Field(min_length=4, max_length=32)
    person_id: str = Field(min_length=1, max_length=128)
    person_role: str = Field(min_length=1, max_length=30)
    card_id: int | None = None
    actor: str | None = None


class AssignmentOut(BaseModel):
    id: int
    physical_card_id: int
    card_id: int | None = None
    person_id: str
    person_role: str
    state: str
    assigned_at: datetime
    assigned_by: str | None = None

    model_config = {"from_attributes": True}


class LifecycleAction(BaseModel):
    reason: str = Field(min_length=3, max_length=200)
    actor: str | None = None
    blacklist: bool = False
    target_state: str | None = None


class ImportRequest(BaseModel):
    uids: list[str] = Field(min_length=1, max_length=1000)
    technology: str = "MIFARE"
    batch: str | None = None
    vendor: str | None = None


class ZoneCreate(BaseModel):
    code: str = Field(min_length=2, max_length=50)
    name: str = Field(min_length=2, max_length=120)
    zone_type: str = Field(min_length=2, max_length=30)
    location: str | None = None
    enabled: bool = True


class ZoneOut(BaseModel):
    id: int
    code: str
    name: str
    zone_type: str
    location: str | None = None
    enabled: bool

    model_config = {"from_attributes": True}


class ReaderCreate(BaseModel):
    device_uid: str = Field(min_length=3, max_length=48)
    pairing_secret: str = Field(min_length=8, max_length=128)
    label: str | None = None
    zone_id: int | None = None


class ReaderOut(BaseModel):
    id: int
    device_uid: str
    label: str | None = None
    zone_id: int | None = None
    status: str
    last_seen_at: datetime | None = None

    model_config = {"from_attributes": True}


class ReaderSecretOut(BaseModel):
    """One-time response: the plaintext is never stored or returned again."""

    reader_id: int
    device_uid: str
    pairing_secret: str


class PolicyCreate(BaseModel):
    zone_id: int
    allowed_roles: list[str] | None = None
    allowed_person_ids: list[str] | None = None
    days_of_week: list[int] | None = None
    allowed_from: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    allowed_until: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    require_active_card: bool = True
    priority: int = 0
    enabled: bool = True
    effective_from: datetime | None = None
    effective_until: datetime | None = None

    @field_validator("allowed_roles")
    @classmethod
    def _validate_roles(cls, value: list[str] | None) -> list[str] | None:
        invalid = unsupported_roles(value)
        if invalid:
            raise ValueError(f"Unsupported RFID roles: {', '.join(sorted(invalid))}")
        return value


class PolicyOut(BaseModel):
    id: int
    zone_id: int
    version: int
    allowed_roles: list[str] | None = None
    allowed_person_ids: list[str] | None = None
    days_of_week: list[int] | None = None
    allowed_from: str | None = None
    allowed_until: str | None = None
    require_active_card: bool
    priority: int
    enabled: bool

    model_config = {"from_attributes": True}


class ReaderScanIn(BaseModel):
    uid: str = Field(min_length=4, max_length=32)


class TapRequest(BaseModel):
    reader_device_uid: str = Field(min_length=3, max_length=48)
    uid: str = Field(min_length=4, max_length=32)
    dedupe_key: str | None = Field(default=None, max_length=120)
    context: dict[str, Any] | None = None
    occurred_at: datetime | None = None


class RfidEventOut(BaseModel):
    id: int
    action: str
    person_id: str | None = None
    physical_card_id: int | None = None
    assignment_id: int | None = None
    before_state: str | None = None
    after_state: str | None = None
    reason: str | None = None
    actor: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class TapEventOut(BaseModel):
    id: int
    reader_id: int | None = None
    zone_id: int | None = None
    uid: str
    person_id: str | None = None
    decision: str
    reason: str
    source: str = "DEVICE"
    received_at: datetime

    model_config = {"from_attributes": True}


class SimulateRequest(BaseModel):
    zone_id: int
    reader_id: int | None = None
    uid: str = Field(min_length=4, max_length=32)
    dedupe_key: str | None = Field(default=None, max_length=120)
    context: dict[str, Any] | None = None
    occurred_at: datetime | None = None
    at: datetime | None = None


class DecisionOut(BaseModel):
    decision: str
    reason: str
    person_id: str | None = None
    card_id: int | None = None
    zone_id: int | None = None
    zone_type: str | None = None
    reader_id: int | None = None
    reader_label: str | None = None
    reader_device_uid: str | None = None
    context: dict[str, Any] | None = None
    evaluated_at: datetime
    source: str = "DEVICE"
