"""Missing tenant checks: reader zones, release target, board tap UID tenant."""

import hashlib

import pytest

from app.api.v1 import unified_ws
from app.core.database import get_session_factory as real_get_session_factory
from app.models.attendance_session import AttendanceSession
from app.models.rfid import RfidAssignment, RfidPhysicalCard
from app.modules.rfid.access import RfidAccessResolver
from app.modules.rfid.errors import CrossTenantError
from app.modules.rfid.registry import RfidRegistryService
from app.modules.rfid.schemas import ReaderCreate, ZoneCreate

TENANT = "mrcet"
OTHER = "other-college"


async def test_bind_session_tenant_sets_context_without_postgres(card_db):
    from app.core.database import bind_session_tenant

    await bind_session_tenant(card_db, TENANT)
    assert card_db.info["tenant_id"] == TENANT
    # Missing tenant is a no-op (fail-closed for RLS, no exception at bind time).
    await bind_session_tenant(card_db, None)
    assert card_db.info["tenant_id"] == TENANT


async def test_create_reader_rejects_foreign_zone(card_db):
    foreign_zone = await RfidAccessResolver.create_zone(
        card_db, OTHER, ZoneCreate(code="OTHER-ZONE", name="Other Zone", zone_type="LAB")
    )
    with pytest.raises(CrossTenantError):
        await RfidAccessResolver.create_reader(
            card_db,
            TENANT,
            ReaderCreate(
                device_uid="foreign-zone-reader",
                pairing_secret="secret-123",
                zone_id=foreign_zone.id,
            ),
        )


async def test_release_rejects_foreign_physical_card(card_db):
    foreign_card = RfidPhysicalCard(
        institution_id=OTHER,
        uid="FOREIGNC1",
        uid_hash=hashlib.sha256(b"FOREIGNC1").hexdigest(),
        state="ACTIVE",
    )
    card_db.add(foreign_card)
    await card_db.flush()
    assignment = RfidAssignment(
        institution_id=TENANT,
        physical_card_id=foreign_card.id,
        person_id="s1",
        person_role="student",
        state="ACTIVE",
    )
    card_db.add(assignment)
    await card_db.flush()

    with pytest.raises(CrossTenantError):
        await RfidRegistryService.release(
            card_db, TENANT, assignment_id=assignment.id, reason="Return", actor="admin"
        )


class _SessionContext:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *_args):
        return False


class _Factory:
    def __init__(self, session):
        self.session = session

    def __call__(self):
        return _SessionContext(self.session)


class _FakeWebSocket:
    def __init__(self):
        self.query_params = {}
        self.sent = []

    async def send_json(self, payload):
        self.sent.append(payload)


async def test_board_tap_rejects_foreign_card(card_db, monkeypatch):
    session_row = AttendanceSession(
        id="tap-session-1",
        institution_id=TENANT,
        course_code="CSE101",
        section_id="SEC1",
        faculty_id="f1",
        status="ACTIVE",
    )
    card_db.add(session_row)
    await card_db.commit()

    async def _foreign_lookup(_session, _uid):
        return {
            "active": True,
            "reason": "ACTIVE",
            "person_id": "s1",
            "institution_id": OTHER,
        }

    monkeypatch.setattr(RfidRegistryService, "lookup_any", _foreign_lookup)
    monkeypatch.setattr(
        "app.core.database.get_session_factory", lambda: _Factory(card_db)
    )

    websocket = _FakeWebSocket()
    await unified_ws._handle_attendance_tap(
        websocket, {"card_uid": "ABCD1234", "session_id": "tap-session-1"}
    )
    assert any(msg.get("error") == "CARD_WRONG_TENANT" for msg in websocket.sent)
    assert real_get_session_factory is not None  # original remains importable
