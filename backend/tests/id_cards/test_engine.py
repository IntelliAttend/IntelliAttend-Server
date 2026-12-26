"""Identity-card engine tests: config, orders, issue, reissue, isolation."""

from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.models.id_card import IdCardDomain, IdCardOrder
from app.models.institution_module import InstitutionModule
from app.models.user import User
from app.modules.id_cards.config import IdCardConfig
from app.modules.id_cards.engine import IdentityCardEngine
from app.modules.id_cards.errors import (
    AudienceNotAllowedError,
    CardStateError,
    CrossTenantError,
    SubjectNotFoundError,
    TemplateDisabledError,
)
from app.modules.id_cards.resolvers import resolve_subject
from app.modules.id_cards.schemas import BulkIssueRequest, OrderCreate, TemplateCreate

TENANT = "mrcet"


@pytest.fixture
async def seeded(card_db):
    card_db.add(User(id="s1@mrcet.ac.in", institution_id=TENANT, email="s1@mrcet.ac.in",
                     role="student", name="Student One", auth_status="active", is_active=True))
    card_db.add(User(id="f1@mrcet.ac.in", institution_id=TENANT, email="f1@mrcet.ac.in",
                     role="faculty", name="Faculty One", auth_status="active", is_active=True))
    card_db.add(User(id="w1@mrcet.ac.in", institution_id=TENANT, email="w1@mrcet.ac.in",
                     role="watchman", name="Watch One", auth_status="active", is_active=True))
    card_db.add(InstitutionModule(institution_id=TENANT, module_code="id_cards", enabled=True, config={}))
    await card_db.flush()
    return card_db


async def _template(session, audience="professional"):
    return await IdentityCardEngine.create_template(
        session,
        TENANT,
        TemplateCreate(code=f"T-{audience}", name="Template", audience=audience),
        IdCardConfig(),
    )


def test_config_validation_and_defaults():
    config = IdCardConfig()
    assert config.id_code_prefix == "IC"
    assert "student_hero" in config.enabled_audiences
    assert not hasattr(config, "validity_days")  # no expiry feature
    # Legacy stored validity_days is ignored, not treated as an unknown key.
    assert IdCardConfig.from_overrides({"validity_days": 30}).id_code_prefix == "IC"
    with pytest.raises(ValueError):
        IdCardConfig.from_overrides({"not_a_key": 1})


async def test_create_template_book_order_and_issue(seeded):
    template = await _template(seeded)
    order = await IdentityCardEngine.book_order(
        seeded,
        TENANT,
        OrderCreate(template_id=template.id, person_id="s1@mrcet.ac.in", person_role="student",
                    customisation={"color": "floral"}, animation_id="bloom", source="ADMISSION"),
        IdCardConfig(),
    )
    assert order.status == "PENDING"
    assert order.id_code.startswith("IC-")

    approved = await IdentityCardEngine.approve(seeded, TENANT, order.id)
    assert approved.status == "APPROVED"
    with pytest.raises(CardStateError):
        await IdentityCardEngine.approve(seeded, TENANT, order.id)

    generated = await IdentityCardEngine.generate(
        seeded, TENANT, order.id, config=IdCardConfig()
    )
    assert generated.status == "GENERATED"
    with pytest.raises(CardStateError):
        await IdentityCardEngine.generate(seeded, TENANT, order.id, config=IdCardConfig())

    card = await IdentityCardEngine.issue_order(
        seeded, TENANT, order.id, config=IdCardConfig()
    )
    assert card.card_number == order.id_code
    assert card.status == "ISSUED"
    assert card.data_snapshot["subject"]["name"] == "Student One"
    assert card.data_snapshot["customisation"] == {"color": "floral"}
    assert card.valid_until is None  # cards never expire
    assert order.status == "ISSUED"

    # issuing twice is rejected — one active card per person
    with pytest.raises(CardStateError):
        await IdentityCardEngine.issue_order(seeded, TENANT, order.id, config=IdCardConfig())


async def test_reissue_supersedes_old_card(seeded):
    template = await _template(seeded)
    order = await IdentityCardEngine.book_order(
        seeded, TENANT,
        OrderCreate(template_id=template.id, person_id="f1@mrcet.ac.in", person_role="faculty",
                    source="ONBOARDING"),
        IdCardConfig(),
    )
    card = await IdentityCardEngine.issue(seeded, TENANT, order.id, config=IdCardConfig())
    new_card = await IdentityCardEngine.reissue(
        seeded, TENANT, card.id, config=IdCardConfig(), reason="LOST"
    )
    assert new_card.version == card.version + 1
    assert card.status == "REPLACED"
    assert new_card.note == "LOST"


async def test_bulk_issue_is_idempotent(seeded):
    template = await _template(seeded)
    request = BulkIssueRequest(person_ids=["s1@mrcet.ac.in", "w1@mrcet.ac.in", "s1@mrcet.ac.in"],
                               person_role="student", source="BULK",
                               audience="professional")
    # Force the chosen audience to match the created template.
    request.audience = "professional"
    first = await IdentityCardEngine.bulk_issue(seeded, TENANT, request, IdCardConfig())
    assert len(first) == 2
    second = await IdentityCardEngine.bulk_issue(seeded, TENANT, request, IdCardConfig())
    assert second == []


async def test_bulk_issue_uses_a_different_template_per_person(seeded):
    floral = await IdentityCardEngine.create_template(
        seeded, TENANT,
        TemplateCreate(code="A-FLORAL", name="Floral", audience="student_floral"),
        IdCardConfig(),
    )
    hero = await IdentityCardEngine.create_template(
        seeded, TENANT,
        TemplateCreate(code="B-HERO", name="Hero", audience="student_hero"),
        IdCardConfig(),
    )
    request = BulkIssueRequest(
        person_ids=["s1@mrcet.ac.in", "w1@mrcet.ac.in", "f1@mrcet.ac.in"],
        person_role="student",
        template_assignments={
            "s1@mrcet.ac.in": floral.id,
            "w1@mrcet.ac.in": hero.id,
        },
        audience="student_floral",
    )
    cards = await IdentityCardEngine.bulk_issue(seeded, TENANT, request, IdCardConfig())
    assert {card.person_id for card in cards} == {
        "s1@mrcet.ac.in", "w1@mrcet.ac.in", "f1@mrcet.ac.in"
    }
    orders = (
        await seeded.execute(
            select(IdCardOrder).where(IdCardOrder.institution_id == TENANT)
        )
    ).scalars().all()
    template_by_person = {order.person_id: order.template_id for order in orders}
    assert template_by_person["s1@mrcet.ac.in"] == floral.id
    assert template_by_person["w1@mrcet.ac.in"] == hero.id
    # No assignment -> first template for the audience.
    assert template_by_person["f1@mrcet.ac.in"] == floral.id


async def test_bulk_issue_rejects_bad_template_overrides_before_creating(seeded):
    student = await IdentityCardEngine.create_template(
        seeded, TENANT,
        TemplateCreate(code="A-STUDENT", name="Student", audience="student_floral"),
        IdCardConfig(),
    )
    professional = await _template(seeded)  # audience="professional"
    request = BulkIssueRequest(
        person_ids=["s1@mrcet.ac.in", "w1@mrcet.ac.in"],
        person_role="student",
        template_assignments={"s1@mrcet.ac.in": student.id, "w1@mrcet.ac.in": professional.id},
        audience="student_floral",
    )
    with pytest.raises(AudienceNotAllowedError):
        await IdentityCardEngine.bulk_issue(seeded, TENANT, request, IdCardConfig())
    cards = (await seeded.execute(select(IdCardDomain))).scalars().all()
    assert cards == []


async def test_bulk_issue_skips_people_with_a_live_order(seeded):
    template = await IdentityCardEngine.create_template(
        seeded, TENANT,
        TemplateCreate(code="A-STUDENT", name="Student", audience="student_floral"),
        IdCardConfig(),
    )
    await IdentityCardEngine.book_order(
        seeded, TENANT,
        OrderCreate(
            template_id=template.id, person_id="s1@mrcet.ac.in", person_role="student",
        ),
        IdCardConfig(),
    )
    request = BulkIssueRequest(
        person_ids=["s1@mrcet.ac.in", "w1@mrcet.ac.in"],
        person_role="student",
        audience="student_floral",
    )
    cards = await IdentityCardEngine.bulk_issue(seeded, TENANT, request, IdCardConfig())
    assert [card.person_id for card in cards] == ["w1@mrcet.ac.in"]


async def test_disabled_template_and_audience_are_rejected(seeded):
    template = await _template(seeded, audience="student_vehicles")
    config = IdCardConfig(enabled_audiences=("professional",))
    with pytest.raises(AudienceNotAllowedError):
        await IdentityCardEngine.book_order(
            seeded, TENANT,
            OrderCreate(template_id=template.id, person_id="s1@mrcet.ac.in", person_role="student"),
            config,
        )
    template.enabled = False
    await seeded.flush()
    with pytest.raises(TemplateDisabledError):
        await IdentityCardEngine.book_order(
            seeded, TENANT,
            OrderCreate(template_id=template.id, person_id="s1@mrcet.ac.in", person_role="student"),
            IdCardConfig(),
        )


async def test_cross_tenant_card_is_invisible(seeded):
    card = IdCardDomain(institution_id="other", order_id=1, person_id="x", person_role="student",
                        card_number="IC-OTHER", status="ISSUED", version=1)
    seeded.add(card)
    await seeded.flush()
    with pytest.raises(CrossTenantError):
        await IdentityCardEngine._get_card(seeded, TENANT, card.id)


async def test_subject_resolvers(seeded):
    student = await resolve_subject(seeded, institution_id=TENANT, person_id="s1@mrcet.ac.in", role="student")
    assert student["role"] == "student"
    assert student["name"] == "Student One"
    watchman = await resolve_subject(seeded, institution_id=TENANT, person_id="w1@mrcet.ac.in", role="watchman")
    assert watchman["designation"] == "Watchman"
    with pytest.raises(SubjectNotFoundError):
        await resolve_subject(seeded, institution_id=TENANT, person_id="missing", role="student")


async def test_printable_artifact_uses_issue_snapshot(seeded):
    from app.modules.id_cards.artifact import render_card_png

    template = await _template(seeded)
    order = await IdentityCardEngine.book_order(
        seeded, TENANT,
        OrderCreate(template_id=template.id, person_id="s1@mrcet.ac.in", person_role="student"),
        IdCardConfig(),
    )
    card = await IdentityCardEngine.issue(seeded, TENANT, order.id, config=IdCardConfig())
    png = render_card_png(card, branding_name="MRCET")
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(png) > 1000


async def test_lifecycle_transitions_are_enforced(seeded):
    template = await _template(seeded)
    order = await IdentityCardEngine.book_order(
        seeded, TENANT,
        OrderCreate(template_id=template.id, person_id="s1@mrcet.ac.in",
                    person_role="student", source="MANUAL"),
        IdCardConfig(),
    )
    with pytest.raises(CardStateError):
        await IdentityCardEngine.generate(seeded, TENANT, order.id, config=IdCardConfig())
    with pytest.raises(CardStateError):
        await IdentityCardEngine.issue_order(seeded, TENANT, order.id, config=IdCardConfig())

    await IdentityCardEngine.approve(seeded, TENANT, order.id)
    with pytest.raises(CardStateError):
        await IdentityCardEngine.approve(seeded, TENANT, order.id)

    await IdentityCardEngine.generate(seeded, TENANT, order.id, config=IdCardConfig())
    with pytest.raises(CardStateError):
        await IdentityCardEngine.generate(seeded, TENANT, order.id, config=IdCardConfig())

    await IdentityCardEngine.issue_order(seeded, TENANT, order.id, config=IdCardConfig())
    with pytest.raises(CardStateError):
        await IdentityCardEngine.issue_order(seeded, TENANT, order.id, config=IdCardConfig())

    from app.modules.rfid.registry import RfidRegistryService
    events = await RfidRegistryService.events(seeded, TENANT)
    assert {"CARD_APPROVED", "CARD_GENERATED", "CARD_ISSUED"} <= {e.action for e in events}


async def test_duplicate_booking_is_rejected(seeded):
    template = await _template(seeded)
    order = await IdentityCardEngine.book_order(
        seeded, TENANT,
        OrderCreate(template_id=template.id, person_id="s1@mrcet.ac.in", person_role="student"),
        IdCardConfig(),
    )
    await IdentityCardEngine.issue(seeded, TENANT, order.id, config=IdCardConfig())
    with pytest.raises(CardStateError):
        await IdentityCardEngine.book_order(
            seeded, TENANT,
            OrderCreate(template_id=template.id, person_id="s1@mrcet.ac.in",
                        person_role="student"),
            IdCardConfig(),
        )


async def test_revoke_blocks_bound_rfid_credential(seeded):
    template = await _template(seeded)
    order = await IdentityCardEngine.book_order(
        seeded, TENANT,
        OrderCreate(template_id=template.id, person_id="s1@mrcet.ac.in", person_role="student"),
        IdCardConfig(),
    )
    card = await IdentityCardEngine.issue(seeded, TENANT, order.id, config=IdCardConfig())

    from app.modules.rfid.registry import RfidRegistryService
    from app.modules.rfid.schemas import PhysicalCardCreate

    await RfidRegistryService.register_card(
        seeded, TENANT, PhysicalCardCreate(uid="LOST0001")
    )
    await RfidRegistryService.assign(
        seeded, TENANT, uid="LOST0001", person_id="s1@mrcet.ac.in",
        person_role="student", card_id=card.id,
    )
    assert (await RfidRegistryService.lookup(seeded, TENANT, "LOST0001"))["active"] is True

    await IdentityCardEngine.revoke(seeded, TENANT, card.id, reason="Reported lost")
    lookup = await RfidRegistryService.lookup(seeded, TENANT, "LOST0001")
    assert lookup["active"] is False
    assert lookup["reason"] == "BLACKLISTED"


def test_default_audience_for_role():
    assert IdCardConfig.default_audience_for_role("student") == "student_floral"
    assert IdCardConfig.default_audience_for_role("principal") == "professional"
