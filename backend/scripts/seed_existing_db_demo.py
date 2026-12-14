"""Seed the ID-card module into the EXISTING local database using real people.

Run from backend/ with DATABASE_URL pointing at the local dev Postgres. It
creates the three template families, then books + issues + binds one physical
RFID card for a real student, a real faculty member and a real HOD/principal.
Safe to re-run: existing templates/cards for a person are skipped.

    <venv>/python.exe scripts/seed_existing_db_demo.py
"""

import asyncio
import secrets
from datetime import UTC, datetime

from sqlalchemy import select

from app.core.database import get_session_factory
from app.models.id_card import IdCardDomain, IdCardTemplate
from app.models.user import User
from app.modules.id_cards.config import IdCardConfig
from app.modules.id_cards.engine import IdentityCardEngine
from app.modules.id_cards.schemas import OrderCreate, TemplateCreate
from app.modules.id_cards.service import get_config
from app.modules.rfid.registry import RfidRegistryService
from app.modules.rfid.schemas import PhysicalCardCreate

TENANT = "mrcet"
TEMPLATES = (
    ("FLOWER-01", "Modern Flower Student ID", "student_floral", "#0F766E"),
    ("CARS-01", "Cars & Bikes Student ID", "student_vehicles", "#1D4ED8"),
    ("PRO-01", "Professional Staff ID", "professional", "#1F2937"),
)


async def main() -> None:
    factory = get_session_factory()
    async with factory() as session:
        config = await get_config(session, TENANT)
        templates: dict[str, IdCardTemplate] = {}
        for code, name, audience, accent in TEMPLATES:
            existing = (
                await session.execute(
                    select(IdCardTemplate).where(
                        IdCardTemplate.institution_id == TENANT,
                        IdCardTemplate.code == code,
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                existing = await IdentityCardEngine.create_template(
                    session,
                    TENANT,
                    TemplateCreate(
                        code=code,
                        name=name,
                        audience=audience,
                        palette={"accent": accent},
                        field_layout=["name", "role", "department", "roll_number", "photo"],
                        animation_preset="soft-fade",
                    ),
                    config,
                )
                await session.flush()
            templates[audience] = existing
        print("templates:", {k: v.code for k, v in templates.items()})

        # Pick real people from the existing database by role.
        subjects = []
        for role, audience, limit in (
            ("student", "student_floral", 2),
            ("faculty", "professional", 1),
            ("hod", "professional", 1),
            ("principal", "professional", 1),
        ):
            rows = (
                await session.execute(
                    select(User).where(
                        User.institution_id == TENANT,
                        User.role == role,
                        User.is_active.is_(True),
                    ).order_by(User.id).limit(limit)
                )
            ).scalars().all()
            subjects.extend((u, audience) for u in rows)

        issued = []
        for user, audience in subjects:
            active = (
                await session.execute(
                    select(IdCardDomain).where(
                        IdCardDomain.institution_id == TENANT,
                        IdCardDomain.person_id == user.id,
                        IdCardDomain.status.notin_(["REPLACED", "REVOKED"]),
                        IdCardDomain.deleted_at.is_(None),
                    )
                )
            ).scalar_one_or_none()
            if active is not None:
                print("skip (already has card):", user.id, active.card_number)
                continue

            order = await IdentityCardEngine.book_order(
                session,
                TENANT,
                OrderCreate(
                    template_id=templates[audience].id,
                    person_id=user.id,
                    person_role=user.role,
                    customisation={"style": audience, "issued_from": "existing_db_seed"},
                    source="BULK",
                    created_by="seed_script",
                ),
                config,
            )
            card = await IdentityCardEngine.issue(
                session, TENANT, order.id, config=config
            )
            uid = secrets.token_hex(4).upper()
            await RfidRegistryService.register_card(
                session,
                TENANT,
                PhysicalCardCreate(
                    uid=uid, printed_serial=f"SER-{uid}", batch="EXISTING-DB-DEMO",
                    vendor="Demo", acquired_at=datetime.now(UTC),
                ),
            )
            assignment = await RfidRegistryService.assign(
                session,
                TENANT,
                uid=uid,
                person_id=user.id,
                person_role=user.role,
                card_id=card.id,
                actor="seed_script",
            )
            issued.append((user.name, user.role, card.card_number, uid, assignment.state))
            await session.flush()

        await session.commit()
        print("\nISSUED + ASSIGNED (from existing DB):")
        for row in issued:
            print(" ", row)


if __name__ == "__main__":
    asyncio.run(main())
