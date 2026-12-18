"""Adaptive access tests: zone policies, denials, tap ledger, dedupe."""

from datetime import datetime, timezone

import pytest

from app.models.id_card import IdCardDomain, IdCardOrder
from app.modules.id_cards.config import IdCardConfig
from app.modules.id_cards.engine import IdentityCardEngine
from app.modules.id_cards.schemas import TemplateCreate
from app.modules.rfid.access import RfidAccessResolver
from app.modules.rfid.errors import (
    ActiveCardExistsError,
    CrossTenantError,
    LogicalCardMismatchError,
    InvalidStateError,
    ReaderAuthError,
    ReaderZoneMismatchError,
    SimulationReaderError,
    ZoneDisabledError,
)
from app.modules.rfid.registry import RfidRegistryService
from app.modules.rfid.schemas import (
    PhysicalCardCreate,
    PolicyCreate,
    ReaderCreate,
    ZoneCreate,
)

TENANT = "mrcet"
AT = datetime(2026, 11, 24, 10, 0, tzinfo=timezone.utc)  # Tuesday


async def _zone_reader_policy(card_db, **overrides):
    zone = await RfidAccessResolver.create_zone(
        card_db, TENANT, ZoneCreate(code="LAB-4A", name="Lab 4A", zone_type="LAB", location="4A")
    )
    reader = await RfidAccessResolver.create_reader(
        card_db, TENANT, ReaderCreate(device_uid="lab-4a-reader", pairing_secret="secret-123", zone_id=zone.id)
    )
    fields = {
        "zone_id": zone.id,
        "allowed_roles": ["faculty"],
        "days_of_week": [AT.weekday()],
        "allowed_from": "08:00",
        "allowed_until": "18:00",
    }
    fields.update(overrides)
    payload = PolicyCreate(**fields)
    policy = await RfidAccessResolver.create_policy(card_db, TENANT, payload)
    return zone, reader, policy


async def _bound_card(card_db, uid, person_id, role, *, card_status="ACTIVE"):
    """Register a chip, create its issued logical card, then bind all three."""
    await RfidRegistryService.register_card(card_db, TENANT, PhysicalCardCreate(uid=uid))
    template = await IdentityCardEngine.create_template(
        card_db, TENANT,
        TemplateCreate(code=f"T-{role}-{uid}", name="Test template", audience="professional"),
        IdCardConfig(),
    )
    order = IdCardOrder(
        institution_id=TENANT, template_id=template.id, person_id=person_id,
        person_role=role, id_code=f"OC-{uid}", status="ISSUED", source="TEST",
    )
    card_db.add(order)
    await card_db.flush()
    card = IdCardDomain(
        institution_id=TENANT, order_id=order.id, person_id=person_id,
        person_role=role, card_number=f"IC-{uid}", status=card_status, version=1,
    )
    card_db.add(card)
    await card_db.flush()
    return await RfidRegistryService.assign(
        card_db, TENANT, uid=uid, person_id=person_id, person_role=role, card_id=card.id
    )


async def _logical_card(card_db, person_id, role, *, status="ISSUED", tag="X"):
    template = await IdentityCardEngine.create_template(
        card_db, TENANT,
        TemplateCreate(code=f"T-{tag}", name="Test template", audience="professional"),
        IdCardConfig(),
    )
    order = IdCardOrder(
        institution_id=TENANT, template_id=template.id, person_id=person_id,
        person_role=role, id_code=f"OC-{tag}", status="ISSUED", source="TEST",
    )
    card_db.add(order)
    await card_db.flush()
    card = IdCardDomain(
        institution_id=TENANT, order_id=order.id, person_id=person_id,
        person_role=role, card_number=f"IC-{tag}", status=status, version=1,
    )
    card_db.add(card)
    await card_db.flush()
    return card


async def test_policy_allows_allowed_role(card_db):
    zone, reader, policy = await _zone_reader_policy(card_db)
    await _bound_card(card_db, "A1110001", "f1", "faculty")
    decision = await RfidAccessResolver.resolve(
        card_db, TENANT, reader_device_uid=reader.device_uid, uid="A1110001", at=AT
    )
    assert decision["decision"] == "ALLOW"
    assert decision["reason"] == "ACTIVE"
    assert decision["zone_type"] == "LAB"
    assert decision["person_id"] == "f1"


async def test_policy_denies_other_role_and_unknown_uid(card_db):
    _zone, reader, _policy = await _zone_reader_policy(card_db)
    await _bound_card(card_db, "A1110002", "s1", "student")
    denied = await RfidAccessResolver.resolve(
        card_db, TENANT, reader_device_uid=reader.device_uid, uid="A1110002", at=AT
    )
    assert denied["decision"] == "DENY" and denied["reason"] == "ROLE_NOT_ALLOWED"
    unknown = await RfidAccessResolver.resolve(
        card_db, TENANT, reader_device_uid=reader.device_uid, uid="FFFFFFFF", at=AT
    )
    assert unknown["decision"] == "DENY" and unknown["reason"] == "UNKNOWN_UID"


async def test_time_window_and_dedupe(card_db):
    zone, reader, _policy = await _zone_reader_policy(card_db, allowed_until="09:00")
    await _bound_card(card_db, "A1110003", "f1", "faculty")
    late = await RfidAccessResolver.resolve(
        card_db, TENANT, reader_device_uid=reader.device_uid, uid="A1110003", at=AT
    )
    assert late["reason"] == "OUTSIDE_TIME_WINDOW"

    # dedupe key replays the first decision without appending a second event
    first = await RfidAccessResolver.resolve(
        card_db, TENANT, reader_device_uid=reader.device_uid, uid="A1110003",
        dedupe_key="tap-1", at=AT
    )
    replay = await RfidAccessResolver.resolve(
        card_db, TENANT, reader_device_uid=reader.device_uid, uid="A1110003",
        dedupe_key="tap-1", at=AT
    )
    assert first["reason"] == replay["reason"]
    events = await RfidAccessResolver.tap_events(card_db, TENANT)
    assert sum(1 for event in events if event.dedupe_key == "tap-1") == 1


async def test_disabled_zone_and_wrong_tenant(card_db):
    zone, reader, _policy = await _zone_reader_policy(card_db)
    zone.enabled = False
    await card_db.flush()
    with pytest.raises(ZoneDisabledError):
        await RfidAccessResolver.resolve(
            card_db, TENANT, reader_device_uid=reader.device_uid, uid="A1110004", at=AT
        )
    with pytest.raises(ReaderAuthError):
        await RfidAccessResolver.resolve(
            card_db, "other", reader_device_uid=reader.device_uid, uid="A1110004", at=AT
        )


async def test_overnight_time_window(card_db):
    zone, reader, _policy = await _zone_reader_policy(
        card_db, allowed_from="22:00", allowed_until="06:00"
    )
    await _bound_card(card_db, "A1110010", "f1", "faculty")
    late = await RfidAccessResolver.resolve(
        card_db, TENANT, reader_device_uid=reader.device_uid, uid="A1110010",
        at=datetime(2026, 11, 24, 23, 30, tzinfo=timezone.utc),
    )
    early = await RfidAccessResolver.resolve(
        card_db, TENANT, reader_device_uid=reader.device_uid, uid="A1110010",
        at=datetime(2026, 11, 24, 5, 30, tzinfo=timezone.utc),
    )
    assert late["decision"] == early["decision"] == "ALLOW"
    noon = await RfidAccessResolver.resolve(
        card_db, TENANT, reader_device_uid=reader.device_uid, uid="A1110010",
        at=datetime(2026, 11, 24, 12, 0, tzinfo=timezone.utc),
    )
    assert noon["decision"] == "DENY" and noon["reason"] == "OUTSIDE_TIME_WINDOW"


async def test_lost_card_cannot_authorise(card_db):
    zone, reader, _policy = await _zone_reader_policy(card_db)
    assignment = await _bound_card(card_db, "A1110011", "f1", "faculty")
    await IdentityCardEngine.revoke(
        card_db, TENANT, assignment.card_id, reason="Reported lost"
    )
    decision = await RfidAccessResolver.resolve(
        card_db, TENANT, reader_device_uid=reader.device_uid, uid="A1110011", at=AT
    )
    assert decision["decision"] == "DENY"
    assert decision["reason"] == "BLACKLISTED"


async def test_admin_simulation_uses_same_engine_and_is_tagged(card_db):
    zone, _reader, _policy = await _zone_reader_policy(card_db)
    await _bound_card(card_db, "A1110020", "f1", "faculty")
    decision = await RfidAccessResolver.simulate(
        card_db, TENANT, zone_id=zone.id, uid="A1110020", at=AT
    )
    assert decision["decision"] == "ALLOW"
    assert decision["source"] == "SIMULATED"
    assert decision["context"]["simulated"] is True

    events = await RfidAccessResolver.tap_events(card_db, TENANT)
    assert any(event.source == "SIMULATED" for event in events)


async def test_reader_status_creates_events_and_blocks_scans(card_db):
    zone, reader, _policy = await _zone_reader_policy(card_db)
    await RfidAccessResolver.set_reader_status(
        card_db, TENANT, reader.id, "DISABLED", actor="admin"
    )
    with pytest.raises(ReaderAuthError):
        await RfidAccessResolver.resolve(
            card_db, TENANT, reader_device_uid=reader.device_uid, uid="FFFFFFFF", at=AT
        )
    await RfidAccessResolver.set_reader_status(
        card_db, TENANT, reader.id, "ACTIVE", actor="admin"
    )
    events = await RfidRegistryService.events(card_db, TENANT)
    assert [e.action for e in events][:2] == ["READER_ENABLED", "READER_DISABLED"]


async def test_policies_are_versioned(card_db):
    zone, _reader, first = await _zone_reader_policy(card_db)
    second = await RfidAccessResolver.create_policy(
        card_db, TENANT, PolicyCreate(zone_id=zone.id, allowed_roles=["student"])
    )
    assert second.version == first.version + 1
    policies = await RfidAccessResolver.list_policies(card_db, TENANT, zone.id)
    assert [p.version for p in policies] == [2, 1]


async def test_simulate_explicit_disabled_reader_logs_denial(card_db):
    zone, reader, _policy = await _zone_reader_policy(card_db)
    await _bound_card(card_db, "A1110030", "f1", "faculty")
    await RfidAccessResolver.set_reader_status(card_db, TENANT, reader.id, "DISABLED")
    decision = await RfidAccessResolver.simulate(
        card_db, TENANT, zone_id=zone.id, reader_id=reader.id, uid="A1110030", at=AT
    )
    assert decision["decision"] == "DENY"
    assert decision["reason"] == "READER_DISABLED"
    assert decision["reader_id"] == reader.id
    assert decision["source"] == "SIMULATED"
    events = await RfidAccessResolver.tap_events(card_db, TENANT)
    assert any(
        e.reason == "READER_DISABLED" and e.source == "SIMULATED" for e in events
    )


async def test_simulate_explicit_reader_tenant_and_zone_checks(card_db):
    zone, _reader, _policy = await _zone_reader_policy(card_db)
    other = await RfidAccessResolver.create_zone(
        card_db, "other", ZoneCreate(code="OTHER-Z", name="Other zone", zone_type="GATE")
    )
    other_reader = await RfidAccessResolver.create_reader(
        card_db, "other", ReaderCreate(device_uid="other-reader", pairing_secret="secret-1", zone_id=other.id)
    )
    with pytest.raises(CrossTenantError):
        await RfidAccessResolver.simulate(
            card_db, TENANT, zone_id=zone.id, reader_id=other_reader.id, uid="A1110031"
        )

    second_zone = await RfidAccessResolver.create_zone(
        card_db, TENANT, ZoneCreate(code="SECOND", name="Second zone", zone_type="GATE")
    )
    second_reader = await RfidAccessResolver.create_reader(
        card_db, TENANT, ReaderCreate(device_uid="second-reader", pairing_secret="secret-2", zone_id=second_zone.id)
    )
    with pytest.raises(ReaderZoneMismatchError):
        await RfidAccessResolver.simulate(
            card_db, TENANT, zone_id=zone.id, reader_id=second_reader.id, uid="A1110031"
        )


async def test_simulate_without_reader_needs_an_active_reader(card_db):
    zone, reader, _policy = await _zone_reader_policy(card_db)
    await RfidAccessResolver.set_reader_status(card_db, TENANT, reader.id, "DISABLED")
    with pytest.raises(SimulationReaderError):
        await RfidAccessResolver.simulate(card_db, TENANT, zone_id=zone.id, uid="FFFFFFFF")


def test_policy_schema_rejects_staff():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        PolicyCreate(zone_id=1, allowed_roles=["staff"])


async def test_policy_creation_rejects_unsupported_roles(card_db):
    zone, _reader, _policy = await _zone_reader_policy(card_db)
    # model_construct bypasses Pydantic to prove the service-layer guard also holds.
    payload = PolicyCreate.model_construct(zone_id=zone.id, allowed_roles=["staff"])
    with pytest.raises(InvalidStateError):
        await RfidAccessResolver.create_policy(card_db, TENANT, payload)


async def test_empty_allowed_roles_denies_everyone(card_db):
    zone, _reader, _policy = await _zone_reader_policy(card_db, allowed_roles=[])
    await _bound_card(card_db, "A1110032", "f1", "faculty")
    decision = await RfidAccessResolver.resolve(
        card_db, TENANT, reader_device_uid="lab-4a-reader", uid="A1110032", at=AT
    )
    assert decision["decision"] == "DENY"
    assert decision["reason"] == "ROLE_NOT_ALLOWED"


async def test_assign_rejects_card_owned_by_another_person(card_db):
    card = await _logical_card(card_db, "f1", "faculty", tag="OWN")
    await RfidRegistryService.register_card(card_db, TENANT, PhysicalCardCreate(uid="CARD001"))
    with pytest.raises(LogicalCardMismatchError):
        await RfidRegistryService.assign(
            card_db, TENANT, uid="CARD001", person_id="s1", person_role="student", card_id=card.id
        )


async def test_assign_rejects_card_that_is_not_issued(card_db):
    card = await _logical_card(card_db, "f1", "faculty", status="GENERATED", tag="GEN")
    await RfidRegistryService.register_card(card_db, TENANT, PhysicalCardCreate(uid="CARD002"))
    with pytest.raises(InvalidStateError):
        await RfidRegistryService.assign(
            card_db, TENANT, uid="CARD002", person_id="f1", person_role="faculty", card_id=card.id
        )


async def test_assign_rejects_second_binding_for_same_person(card_db):
    card = await _logical_card(card_db, "f1", "faculty", tag="DBL")
    await RfidRegistryService.register_card(card_db, TENANT, PhysicalCardCreate(uid="CARD003"))
    await RfidRegistryService.register_card(card_db, TENANT, PhysicalCardCreate(uid="CARD004"))
    await RfidRegistryService.assign(
        card_db, TENANT, uid="CARD003", person_id="f1", person_role="faculty", card_id=card.id
    )
    with pytest.raises(ActiveCardExistsError):
        await RfidRegistryService.assign(
            card_db, TENANT, uid="CARD004", person_id="f1", person_role="faculty", card_id=card.id
        )
