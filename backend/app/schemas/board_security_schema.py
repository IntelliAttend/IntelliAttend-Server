"""Pydantic contract for board host-security posture (contract v1).

Mirrors `docs/HOST_SECURITY_CONTRACT.md` shared with SmartBoard/AdminPanel.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class AvProductSchema(BaseModel):
    name: str = ""
    enabled: bool = False
    up_to_date: bool = False
    real_time: bool = False


class SecurityPostureSchema(BaseModel):
    os: str = "unknown"
    supported: bool = False
    checked_at_ms: int | None = None
    risk_level: str = "ok"
    av_products: list[AvProductSchema] = Field(default_factory=list)
    firewall_enabled: bool | None = None
    secure_boot: bool | None = None
    disk_encryption: bool | None = None
    untrusted_processes: list[str] = Field(default_factory=list)
    tampered_files: list[str] = Field(default_factory=list)


class SecurityEventSchema(BaseModel):
    event_id: str = Field(min_length=1, max_length=64)
    event_type: str = Field(min_length=1, max_length=48)
    risk_level: str = Field(default="warn", max_length=16)
    detected_at_ms: int | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)


class SecurityEventsRequest(BaseModel):
    events: list[SecurityEventSchema] = Field(default_factory=list, max_length=100)
    posture: SecurityPostureSchema | None = None


class SecurityPolicyResponse(BaseModel):
    version: int = 1
    required_av_products: list[str] = Field(default_factory=list)
    min_risk_for_alert: str = "warn"
    block_exam_on_critical: bool = True
    check_interval_seconds: int = 900


class BoardSecurityEventResponse(BaseModel):
    id: str
    board_id: str
    event_id: str
    event_type: str
    risk_level: str
    evidence: dict[str, Any] = Field(default_factory=dict)
    source: str = "host"
    location: str | None = None
    usb_drive_label: str | None = None
    detected_at: datetime
    received_at: datetime
    resolved_at: datetime | None = None
    resolved_by: str | None = None
