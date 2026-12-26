"""Admission flow: a successful student creation books and issues a card."""

from sqlalchemy import select

from app.models.id_card import IdCardDomain, IdCardOrder
from app.models.institution_module import InstitutionModule
from app.modules.id_cards.config import IdCardConfig
from app.modules.id_cards.engine import IdentityCardEngine
from app.modules.id_cards.schemas import TemplateCreate
from app.models.user import User
from app.modules.students.service import StudentService

TENANT = "mrcet"


async def test_admission_auto_creates_and_issues_card(card_db):
    """The hook called after a successful admission books + issues one card.

    The full StudentService.create_student path is not exercised here because
    StudentProfile's BigInteger PK is not SQLite-autoincrementable; the hook
    itself is the unit under test.
    """
    card_db.add(InstitutionModule(institution_id=TENANT, module_code="id_cards", enabled=True, config={}))
    user = User(
        id="24a41a0101@mrcet.ac.in",
        institution_id=TENANT,
        email="new.student@example.com",
        role="student",
        name="New Student",
        auth_status="pending",
        is_active=True,
    )
    card_db.add(user)
    await card_db.flush()
    template = await IdentityCardEngine.create_template(
        card_db, TENANT,
        TemplateCreate(code="STU-FLORAL", name="Floral", audience="student_floral"),
        IdCardConfig(),
    )
    await card_db.flush()

    await StudentService._issue_card_after_admission(card_db, user)

    orders = (
        await card_db.execute(
            select(IdCardOrder).where(IdCardOrder.source == "ADMISSION")
        )
    ).scalars().all()
    cards = (await card_db.execute(select(IdCardDomain))).scalars().all()
    assert len(orders) == 1 and orders[0].person_id == user.id
    assert len(cards) == 1 and cards[0].status == "ISSUED"
    assert template.id == orders[0].template_id
