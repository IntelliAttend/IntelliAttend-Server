"""Contract tests for board host-security posture ingestion (contract v1)."""

from __future__ import annotations

from datetime import UTC, datetime

from app.api.v1.board_security import DEFAULT_POLICY, _event_timestamp, format_event_location
from app.models.board_security_event import BoardSecurityEvent
from app.schemas.board_security_schema import (
    AvProductSchema,
    SecurityEventSchema,
    SecurityEventsRequest,
    SecurityPostureSchema,
)


def test_security_events_request_parses_contract_payload():
    payload = {
        "events": [
            {
                "event_id": "evt-1",
                "event_type": "av_disabled",
                "risk_level": "critical",
                "detected_at_ms": 1760000000000,
                "evidence": {"name": "antivirus"},
            }
        ],
        "posture": {
            "os": "windows",
            "supported": True,
            "checked_at_ms": 1760000000000,
            "risk_level": "critical",
            "av_products": [
                {"name": "Windows Defender", "enabled": False, "up_to_date": True, "real_time": False}
            ],
            "firewall_enabled": True,
            "secure_boot": True,
            "disk_encryption": True,
            "untrusted_processes": ["anydesk"],
            "tampered_files": [],
        },
    }
    body = SecurityEventsRequest.model_validate(payload)
    assert body.events[0].event_id == "evt-1"
    assert body.events[0].evidence["name"] == "antivirus"
    assert body.posture is not None
    assert body.posture.av_products == [
        AvProductSchema(
            name="Windows Defender", enabled=False, up_to_date=True, real_time=False
        )
    ]
    assert body.posture.untrusted_processes == ["anydesk"]


def test_event_timestamp_uses_board_ms_and_falls_back_to_received():
    received = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
    assert _event_timestamp(1760000000000, received) == datetime.fromtimestamp(
        1760000000000 / 1000, tz=UTC
    )
    assert _event_timestamp(None, received) == received
    assert _event_timestamp(-1, received) == received
    assert _event_timestamp(999999999999999999, received) == received


def test_default_policy_matches_contract():
    dumped = DEFAULT_POLICY.model_dump()
    assert dumped["version"] == 1
    assert dumped["block_exam_on_critical"] is True
    assert dumped["check_interval_seconds"] == 900
    assert dumped["min_risk_for_alert"] == "warn"


def test_security_event_model_defaults():
    row = BoardSecurityEvent(
        institution_id="INST01",
        board_profile_id=1,
        board_id="IASB-TEST",
        event_id="evt-2",
        event_type="firewall_off",
        risk_level="warn",
        evidence={"name": "firewall"},
    )
    assert row.resolved_at is None
    assert BoardSecurityEvent.__table__.c.source.default is not None
    assert BoardSecurityEvent.__table__.c.received_at.default is not None
    assert BoardSecurityEvent.__table__.c.detected_at.default is not None
    assert row.evidence == {"name": "firewall"}


def test_format_event_location_combines_server_room_and_usb_path():
    class Room:
        building = "Block A"
        floor = "Floor 1"
        room_number = "101"

    label = format_event_location(
        Room(),
        {"mount_path": "E:\\", "relative_path": "folder/setup.exe"},
    )
    assert label == "Block A / Floor 1 / 101 · E:\\folder/setup.exe"
    assert format_event_location(None, {"mount_path": "E:\\", "relative_path": "autorun.inf"}) == (
        "E:\\autorun.inf"
    )
    assert format_event_location(None, {}) is None
