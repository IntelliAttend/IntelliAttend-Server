"""Blacklist rows are tenant-owned: a foreign block must not deny our cards."""

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models.rfid import RfidUidBlacklist
from app.modules.rfid.errors import BlacklistedUidError
from app.modules.rfid.registry import RfidRegistryService
from app.modules.rfid.schemas import PhysicalCardCreate

TENANT = "mrcet"
OTHER = "other-college"


async def test_foreign_blacklist_does_not_block_local_card(card_db):
    await RfidRegistryService.register_card(card_db, OTHER, PhysicalCardCreate(uid="DEADFEED"))
    await RfidRegistryService._blacklist(
        card_db, institution_id=OTHER, uid="DEADFEED", reason="Lost elsewhere", actor="w1"
    )
    await card_db.flush()
    foreign = await RfidRegistryService.lookup(card_db, OTHER, "DEADFEED")
    assert foreign == {"active": False, "reason": "BLACKLISTED"}

    await RfidRegistryService.register_card(card_db, TENANT, PhysicalCardCreate(uid="ABCD1234"))
    local = await RfidRegistryService.lookup(card_db, TENANT, "ABCD1234")
    assert local["reason"] == "IN_STOCK"  # not BLACKLISTED by the foreign row

    assignment = await RfidRegistryService.assign(
        card_db, TENANT, uid="ABCD1234", person_id="s1", person_role="student"
    )
    assert assignment.state == "ACTIVE"

    # A blacklist entry in our own tenant still works.
    await RfidRegistryService.set_state(
        card_db, TENANT, uid="ABCD1234", target="BLOCKED", reason="Stolen", actor="admin"
    )
    with pytest.raises(BlacklistedUidError):
        await RfidRegistryService.assign(
            card_db, TENANT, uid="ABCD1234", person_id="s2", person_role="student"
        )


async def test_blacklist_is_unique_per_tenant(card_db):
    await RfidRegistryService._blacklist(
        card_db, institution_id=TENANT, uid="DUP00001", reason="first", actor=None
    )
    await RfidRegistryService._blacklist(
        card_db, institution_id=TENANT, uid="DUP00001", reason="second", actor=None
    )
    rows = (
        await card_db.execute(
            select(RfidUidBlacklist).where(
                RfidUidBlacklist.institution_id == TENANT,
                RfidUidBlacklist.uid == "DUP00001",
            )
        )
    ).scalars().all()
    assert len(rows) == 1

    card_db.add(
        RfidUidBlacklist(
            institution_id=TENANT,
            uid="DUP00001",
            uid_hash="0" * 64,
            reason="duplicate",
        )
    )
    with pytest.raises(IntegrityError):
        await card_db.flush()
    await card_db.rollback()


async def test_blacklist_rows_can_coexist_across_tenants(card_db):
    for tenant in (TENANT, OTHER):
        await RfidRegistryService._blacklist(
            card_db, institution_id=tenant, uid="SHARED01", reason="blocked", actor=None
        )
    await card_db.flush()
    rows = (
        await card_db.execute(
            select(RfidUidBlacklist).where(RfidUidBlacklist.uid == "SHARED01")
        )
    ).scalars().all()
    assert {str(row.institution_id) for row in rows} == {TENANT, OTHER}
