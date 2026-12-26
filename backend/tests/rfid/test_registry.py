"""RFID registry tests: UID rules, assignment conflicts, lifecycle, audit."""

import pytest

from app.modules.rfid.errors import (
    ActiveCardExistsError,
    BlacklistedUidError,
    CrossTenantError,
    InvalidStateError,
    InvalidUidError,
    PersonValidationError,
    UidConflictError,
    UnknownUidError,
)
from app.modules.rfid.registry import RfidRegistryService, normalize_uid, uid_hash
from app.modules.rfid.schemas import ImportRequest, PhysicalCardCreate

TENANT = "mrcet"


def test_uid_normalisation():
    assert normalize_uid("04 a3:2b c1") == "04A32BC1"
    assert normalize_uid("abcd") == "ABCD"
    with pytest.raises(InvalidUidError):
        normalize_uid("xyz")
    with pytest.raises(InvalidUidError):
        normalize_uid("123")  # too short
    assert len(uid_hash("ABCD")) == 64


async def test_register_and_import(card_db):
    card = await RfidRegistryService.register_card(
        card_db, TENANT, PhysicalCardCreate(uid="11223344", batch="B1", vendor="Acme")
    )
    assert card.state == "IN_STOCK"
    assert card.uid == "11223344"
    assert card.uid_hash == uid_hash("11223344")
    with pytest.raises(UidConflictError):
        await RfidRegistryService.register_card(card_db, TENANT, PhysicalCardCreate(uid="11:22:33:44"))

    result = await RfidRegistryService.import_cards(
        card_db, TENANT, ImportRequest(uids=["AABBCCDD", "11223344", "bad"], batch="B2")
    )
    assert result["created"] == ["AABBCCDD"]
    assert result["conflicts"] == ["11223344"]
    assert result["invalid"] == ["bad"]


async def test_assign_conflicts_and_lookup(card_db):
    await RfidRegistryService.register_card(card_db, TENANT, PhysicalCardCreate(uid="A1B2C3D4"))
    await RfidRegistryService.register_card(card_db, TENANT, PhysicalCardCreate(uid="A1B2C3D5"))

    assignment = await RfidRegistryService.assign(
        card_db, TENANT, uid="a1:b2:c3:d4", person_id="s1", person_role="student", actor="admin"
    )
    assert assignment.state == "ACTIVE"

    # same physical card cannot be bound twice
    with pytest.raises(ActiveCardExistsError):
        await RfidRegistryService.assign(card_db, TENANT, uid="A1B2C3D4", person_id="s2", person_role="student")
    # same person cannot hold two cards
    with pytest.raises(ActiveCardExistsError):
        await RfidRegistryService.assign(card_db, TENANT, uid="A1B2C3D5", person_id="s1", person_role="student")

    lookup = await RfidRegistryService.lookup(card_db, TENANT, "A1B2C3D4")
    assert lookup["active"] is True
    assert lookup["person_id"] == "s1"
    assert lookup["assignment_id"] == assignment.id

    unknown = await RfidRegistryService.lookup(card_db, TENANT, "FFFFFFFF")
    assert unknown == {"active": False, "reason": "UNKNOWN_UID"}


async def test_loss_blacklist_and_terminal_states(card_db):
    await RfidRegistryService.register_card(card_db, TENANT, PhysicalCardCreate(uid="DEADBEEF"))
    await RfidRegistryService.assign(card_db, TENANT, uid="DEADBEEF", person_id="s1", person_role="student")

    lost = await RfidRegistryService.set_state(
        card_db, TENANT, uid="DEADBEEF", target="LOST", reason="Reported lost", actor="admin"
    )
    assert lost.state == "LOST"
    lookup = await RfidRegistryService.lookup(card_db, TENANT, "DEADBEEF")
    assert lookup == {"active": False, "reason": "BLACKLISTED"}

    with pytest.raises(BlacklistedUidError):
        await RfidRegistryService.assign(card_db, TENANT, uid="DEADBEEF", person_id="s2", person_role="student")

    blocked = await RfidRegistryService.set_state(
        card_db, TENANT, uid="DEADBEEF", target="BLOCKED", reason="Not recovered", actor="admin"
    )
    blocked_state = blocked.state
    destroyed = await RfidRegistryService.set_state(
        card_db, TENANT, uid="DEADBEEF", target="DESTROYED", reason="Disposed", actor="admin"
    )
    assert blocked_state == "BLOCKED"  # captured before the next transition
    assert destroyed.state == "DESTROYED"
    assert destroyed.deleted_at is not None
    with pytest.raises(InvalidStateError):
        await RfidRegistryService.set_state(
            card_db, TENANT, uid="DEADBEEF", target="ACTIVE", reason="Cannot revive", actor="admin"
        )


async def test_assign_validates_tenant_person_and_role(card_db):
    await RfidRegistryService.register_card(card_db, TENANT, PhysicalCardCreate(uid="VALID01"))
    await RfidRegistryService.register_card(card_db, TENANT, PhysicalCardCreate(uid="VALID02"))
    await RfidRegistryService.register_card(card_db, TENANT, PhysicalCardCreate(uid="VALID03"))

    with pytest.raises(PersonValidationError) as missing:
        await RfidRegistryService.assign(
            card_db, TENANT, uid="VALID01", person_id="missing", person_role="student"
        )
    assert missing.value.code == "PERSON_NOT_FOUND"

    with pytest.raises(PersonValidationError) as mismatch:
        await RfidRegistryService.assign(
            card_db, TENANT, uid="VALID01", person_id="s1", person_role="faculty"
        )
    assert mismatch.value.code == "PERSON_ROLE_MISMATCH"

    with pytest.raises(PersonValidationError) as unsupported:
        await RfidRegistryService.assign(
            card_db, TENANT, uid="VALID01", person_id="s1", person_role="staff"
        )
    assert unsupported.value.code == "PERSON_ROLE_INVALID"

    ok = await RfidRegistryService.assign(
        card_db, TENANT, uid="VALID01", person_id="s1", person_role="student"
    )
    assert ok.state == "ACTIVE"


async def test_retired_credential_cannot_be_reactivated(card_db):
    await RfidRegistryService.register_card(card_db, TENANT, PhysicalCardCreate(uid="RETIRE01"))
    await RfidRegistryService.assign(
        card_db, TENANT, uid="RETIRE01", person_id="s1", person_role="student"
    )
    await RfidRegistryService.set_state(
        card_db, TENANT, uid="RETIRE01", target="RETURNED", reason="Returned", actor="admin"
    )
    await RfidRegistryService.set_state(
        card_db, TENANT, uid="RETIRE01", target="RETIRED", reason="Disposed", actor="admin"
    )
    with pytest.raises(InvalidStateError):
        await RfidRegistryService.set_state(
            card_db, TENANT, uid="RETIRE01", target="ACTIVE", reason="Revive", actor="admin"
        )
    with pytest.raises(InvalidStateError):
        await RfidRegistryService.assign(
            card_db, TENANT, uid="RETIRE01", person_id="s2", person_role="student"
        )


async def test_cross_tenant_and_unknown(card_db):
    await RfidRegistryService.register_card(card_db, "other", PhysicalCardCreate(uid="CROSS0001"))
    with pytest.raises(CrossTenantError):
        await RfidRegistryService.assign(card_db, TENANT, uid="CROSS0001", person_id="s1", person_role="student")
    with pytest.raises(UnknownUidError):
        await RfidRegistryService.assign(card_db, TENANT, uid="ABCDEF01", person_id="s1", person_role="student")


async def test_audit_events_are_appended(card_db):
    await RfidRegistryService.register_card(card_db, TENANT, PhysicalCardCreate(uid="AUDIT0001"))
    await RfidRegistryService.assign(card_db, TENANT, uid="AUDIT0001", person_id="s1", person_role="student")
    await RfidRegistryService.set_state(
        card_db, TENANT, uid="AUDIT0001", target="RETURNED", reason="Left", actor="admin"
    )
    events = await RfidRegistryService.events(card_db, TENANT)
    assert [e.action for e in events] == ["RETURNED", "RELEASED", "ASSIGNED", "REGISTERED"]
