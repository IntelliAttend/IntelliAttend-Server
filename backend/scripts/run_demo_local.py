"""Local demo server for the ID-card / RFID feature.

Starts the real FastAPI app from this checkout on port 8001 with a throwaway
SQLite database seeded with a tenant, templates and one fully issued+assigned
card. Never use this for production — it creates the DB file on every run.

Run (from backend/):
    <venv>/python.exe scripts/run_demo_local.py
"""

import asyncio
import os

DB_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "idcards_demo.db")
if os.path.exists(DB_FILE):
    os.remove(DB_FILE)

os.environ.update(
    {
        "JWT_SECRET": "demo_secret_key_for_local_showcase_12345",
        "QR_SECRET_KEY": "demo_qr_secret_for_local_showcase_12345",
        "FIREBASE_PROJECT_ID": "intelliattend-a2564",
        "DATABASE_URL": f"sqlite+aiosqlite:///{DB_FILE}",
        "REDIS_ENABLED": "false",
        # Local dev clock drifts a few seconds from Google's; tolerate it so
        # Firebase ID tokens are not rejected as "used too early".
        "FIREBASE_CLOCK_SKEW_SECONDS": "60",
        "GOOGLE_APPLICATION_CREDENTIALS": "serviceAccountKey.json",
        "CORS_ORIGINS": '["http://localhost:5173","http://localhost:5174","http://localhost:8001"]',
    }
)

import uvicorn  # noqa: E402

from app.core.database import get_engine, get_session_factory  # noqa: E402
from app.models.id_card import IdCardTemplate  # noqa: E402
from app.models.institution import Institution  # noqa: E402
from app.models.institution_module import InstitutionModule  # noqa: E402
from app.models.rfid import RfidPhysicalCard  # noqa: E402
from app.models.user import User  # noqa: E402
from app.modules.id_cards.config import IdCardConfig  # noqa: E402
from app.modules.id_cards.engine import IdentityCardEngine  # noqa: E402
from app.modules.id_cards.schemas import OrderCreate, TemplateCreate  # noqa: E402
from app.modules.rfid.registry import RfidRegistryService  # noqa: E402
from app.modules.rfid.schemas import PhysicalCardCreate  # noqa: E402

TENANT = "mrcet"


async def bootstrap() -> None:
    import app.models  # noqa: F401 — register all models

    from app.models.base import Base

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = get_session_factory()
    async with factory() as session:
        session.add(
            Institution(
                id=TENANT,
                name="MR College of Engineering",
                code=TENANT,
                slug="mrcet",
                timezone="Asia/Kolkata",
                status="active",
                isolation_mode="pool",
            )
        )
        for code in ("attendance_core", "admin_console", "id_cards", "rfid_access"):
            session.add(
                InstitutionModule(
                    institution_id=TENANT, module_code=code, enabled=True, config={}
                )
            )
        for uid, name, role in (
            ("s1@mrcet.ac.in", "Demo Student", "student"),
            ("f1@mrcet.ac.in", "Demo Faculty", "faculty"),
            ("w1@mrcet.ac.in", "Demo Watchman", "watchman"),
            ("admin@mrcet.intelliattend.com", "System Admin", "admin"),
        ):
            session.add(
                User(
                    id=uid,
                    institution_id=TENANT,
                    email=uid,
                    role=role,
                    name=name,
                    auth_status="active",
                    is_active=True,
                )
            )
        await session.flush()

        templates = {}
        for code, audience in (
            ("FLOWER-01", "student_floral"),
            ("CARS-01", "student_vehicles"),
            ("PRO-01", "professional"),
        ):
            templates[audience] = await IdentityCardEngine.create_template(
                session,
                TENANT,
                TemplateCreate(
                    code=code,
                    name=f"{audience.replace('_', ' ').title()} Template",
                    audience=audience,
                    preview_url=None,
                    palette={"accent": "#0F766E"},
                    animation_preset="soft-fade",
                ),
                IdCardConfig(),
            )

        # Fully worked example: student card issued and bound to a chip UID.
        order = await IdentityCardEngine.book_order(
            session,
            TENANT,
            OrderCreate(
                template_id=templates["student_floral"].id,
                person_id="s1@mrcet.ac.in",
                person_role="student",
                customisation={"style": "modern-flower"},
                animation_id="bloom",
                source="ADMISSION",
            ),
            IdCardConfig(),
        )
        card = await IdentityCardEngine.issue(
            session, TENANT, order.id, config=IdCardConfig()
        )
        await RfidRegistryService.register_card(
            session, TENANT, PhysicalCardCreate(uid="AABBCCDD", printed_serial="SER-0001", batch="DEMO-1")
        )
        await RfidRegistryService.assign(
            session,
            TENANT,
            uid="AABBCCDD",
            person_id="s1@mrcet.ac.in",
            person_role="student",
            card_id=card.id,
            actor="demo",
        )
        await RfidRegistryService.register_card(
            session, TENANT, PhysicalCardCreate(uid="11223344", printed_serial="SER-0002", batch="DEMO-1")
        )
        await session.commit()
        print(
            f"[demo] seeded tenant={TENANT}, templates=3, "
            f"card={card.card_number}, uid=AABBCCDD -> student",
            flush=True,
        )


if __name__ == "__main__":
    asyncio.run(bootstrap())
    uvicorn.run("main:app", host="127.0.0.1", port=8001, log_level="info")
