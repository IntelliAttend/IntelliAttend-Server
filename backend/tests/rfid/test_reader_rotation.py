"""One-time reader secret rotation and removal of derivable demo defaults."""

import hashlib

import pytest
from sqlalchemy import func, select

from app.models.rfid import RfidReader, RfidZone
from app.modules.id_cards.seed import seed_reference_data
from app.modules.rfid.access import RfidAccessResolver
from app.modules.rfid.errors import CrossTenantError
from app.modules.rfid.registry import RfidRegistryService
from app.modules.rfid.schemas import ReaderCreate, ZoneCreate

TENANT = "mrcet"
OTHER = "other-college"


async def test_rotate_reader_secret_invalidates_old_secret(card_db):
    zone = await RfidAccessResolver.create_zone(
        card_db, TENANT, ZoneCreate(code="ROT-Z", name="Rotation Zone", zone_type="LAB")
    )
    reader = await RfidAccessResolver.create_reader(
        card_db,
        TENANT,
        ReaderCreate(device_uid="rot-reader", pairing_secret="original-secret", zone_id=zone.id),
    )
    old_hash = reader.pairing_secret_hash

    new_secret = await RfidAccessResolver.rotate_reader_secret(
        card_db, TENANT, reader.id, actor="admin"
    )
    await card_db.flush()
    assert len(new_secret) >= 32
    assert reader.pairing_secret_hash != old_hash
    assert reader.pairing_secret_hash == hashlib.sha256(new_secret.encode()).hexdigest()

    events = await RfidRegistryService.events(card_db, TENANT)
    assert events[0].action == "READER_SECRET_ROTATED"
    assert events[0].actor == "admin"


async def test_rotate_reader_secret_rejects_foreign_reader(card_db):
    zone = await RfidAccessResolver.create_zone(
        card_db, OTHER, ZoneCreate(code="ROT-OTHER", name="Other", zone_type="LAB")
    )
    reader = await RfidAccessResolver.create_reader(
        card_db,
        OTHER,
        ReaderCreate(device_uid="other-reader", pairing_secret="secret-123", zone_id=zone.id),
    )
    with pytest.raises(CrossTenantError):
        await RfidAccessResolver.rotate_reader_secret(
            card_db, TENANT, reader.id, actor="admin"
        )


async def test_seeded_reader_secrets_are_not_derivable(card_db):
    connection = await card_db.connection()
    await connection.run_sync(lambda conn: seed_reference_data(conn, TENANT))
    readers = (
        await card_db.execute(
            select(RfidReader).where(RfidReader.institution_id == TENANT)
        )
    ).scalars().all()
    assert len(readers) == 6
    for reader in readers:
        derivable = hashlib.sha256(f"demo:{reader.device_uid}".encode()).hexdigest()
        assert reader.pairing_secret_hash != derivable
    assert await card_db.scalar(
        select(func.count()).select_from(RfidZone).where(RfidZone.institution_id == TENANT)
    ) == 6
