"""Idempotent reference seeding for the card/RFID domain."""

from sqlalchemy import func, select

from app.modules.id_cards.seed import ZONES
from app.modules.rfid.roles import filter_supported_roles, unsupported_roles
from app.models.id_card import IdCardTemplate
from app.models.rfid import RfidAccessPolicy, RfidReader, RfidZone
from app.modules.id_cards.seed import seed_reference_data

TENANT = "mrcet"


async def test_seed_is_idempotent_and_preserves_customisation(card_db):
    def _seed(conn):
        seed_reference_data(conn, TENANT)

    connection = await card_db.connection()
    await connection.run_sync(_seed)
    zone = (
        await card_db.execute(
            select(RfidZone).where(RfidZone.institution_id == TENANT, RfidZone.code == "GATE")
        )
    ).scalar_one()
    zone.name = "Admin-renamed Gate"

    await connection.run_sync(_seed)

    assert (await card_db.scalar(
        select(func.count()).select_from(IdCardTemplate).where(
            IdCardTemplate.institution_id == TENANT, IdCardTemplate.code == "HERO-01"
        )
    )) == 1
    # The isolated flower_new_one theme is seeded too, exactly once.
    assert (await card_db.scalar(
        select(func.count()).select_from(IdCardTemplate).where(
            IdCardTemplate.institution_id == TENANT, IdCardTemplate.code == "flower_new_one"
        )
    )) == 1
    assert (await card_db.scalar(
        select(func.count()).select_from(RfidZone).where(RfidZone.institution_id == TENANT)
    )) == 6
    assert (await card_db.scalar(
        select(func.count()).select_from(RfidReader).where(RfidReader.institution_id == TENANT)
    )) == 6
    assert (await card_db.scalar(
        select(func.count()).select_from(RfidAccessPolicy).where(
            RfidAccessPolicy.institution_id == TENANT
        )
    )) == 6
    await card_db.refresh(zone)
    assert zone.name == "Admin-renamed Gate"


def test_seed_contains_only_supported_roles():
    roles = [role for _code, _name, _type, _location, allowed, _from, _until in ZONES for role in allowed]
    assert unsupported_roles(roles) == []


def test_role_filter_preserves_other_roles():
    assert filter_supported_roles(["student", "staff", "faculty"]) == ["student", "faculty"]
    assert filter_supported_roles(None) is None
    assert filter_supported_roles(["staff"]) == []
