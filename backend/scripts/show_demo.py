"""Print the seeded demo data and render the issued card to a PNG.

Run from backend/ with the same env as run_demo_local.py (the script sets it).
"""

import os

os.environ.update(
    {
        "JWT_SECRET": "demo_secret_key_for_local_showcase_12345",
        "QR_SECRET_KEY": "demo_qr_secret_for_local_showcase_12345",
        "FIREBASE_PROJECT_ID": "intelliattend-a2564",
        "DATABASE_URL": f"sqlite+aiosqlite:///{os.path.join(os.path.dirname(os.path.dirname(__file__)), 'idcards_demo.db')}",
        "REDIS_ENABLED": "false",
    }
)

import asyncio  # noqa: E402

from sqlalchemy import select  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.models.id_card import IdCardDomain, IdCardOrder, IdCardTemplate  # noqa: E402
from app.models.rfid import RfidAssignment, RfidCardEvent, RfidPhysicalCard  # noqa: E402
from app.modules.id_cards.artifact import render_card_png  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.dirname(__file__)), "demo_card.png")


async def main() -> None:
    factory = get_session_factory()
    async with factory() as session:
        templates = (await session.execute(select(IdCardTemplate)))  # audit-exempt: local demo script, no request context.scalars().all()
        orders = (await session.execute(select(IdCardOrder)))  # audit-exempt: local demo script, no request context.scalars().all()
        cards = (await session.execute(select(IdCardDomain)))  # audit-exempt: local demo script, no request context.scalars().all()
        physical = (await session.execute(select(RfidPhysicalCard)))  # audit-exempt: local demo script, no request context.scalars().all()
        assignments = (await session.execute(select(RfidAssignment)))  # audit-exempt: local demo script, no request context.scalars().all()
        events = (await session.execute(select(RfidCardEvent)))  # audit-exempt: local demo script, no request context.scalars().all()

        print("TEMPLATES:", [(t.code, t.audience) for t in templates])
        print("ORDERS:", [(o.id_code, o.person_id, o.source, o.status) for o in orders])
        print("CARDS:", [(c.card_number, c.status, c.version) for c in cards])
        print("PHYSICAL:", [(p.uid, p.state) for p in physical])
        print("ASSIGNMENTS:", [(a.person_id, a.physical_card_id, a.state) for a in assignments])
        print("AUDIT:", [e.action for e in events])

        if cards:
            with open(OUT, "wb") as fh:
                fh.write(render_card_png(cards[0], branding_name="MRCET"))
            print("PNG:", OUT)


if __name__ == "__main__":
    asyncio.run(main())
