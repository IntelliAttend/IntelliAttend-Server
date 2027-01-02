"""Fee schedule dimensions: mandatory/optional heads, class level, variant, transport zones."""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context
from app.models.base import Base
from app.models.fee import FeeAgreementLine, FeeHead, FeeStructure
from app.models.transport import TransportZone
from app.services.fee_service import FeeError, FeeService

TENANT_ID = "tenant_a"


@pytest.fixture(autouse=True)
def _tenant_context():
    set_tenant_context(TenantContext(tenant_id=TENANT_ID, user_id="u-1", role="admin"))
    yield
    clear_tenant_context()


@pytest.fixture
async def session():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with AsyncSession(engine, expire_on_commit=False) as s:
        yield s
    await engine.dispose()


async def _seed(session: AsyncSession) -> dict:
    await FeeService.create_firm(code="SCH", name="School", session=session)
    for code, mandatory in (
        ("term1", True), ("books", True), ("transport", False), ("music_dance", False)
    ):
        await FeeService.create_head(
            firm_code="SCH", code=code, name=code, is_mandatory=mandatory, session=session
        )
    heads = {h.code: h for h in (await session.execute(select(FeeHead))).scalars().all()}
    return heads


@pytest.mark.asyncio
async def test_mandatory_heads_always_apply_and_optional_are_opt_in(session):
    heads = await _seed(session)
    await FeeService.create_structure(
        code="CBSE-G1", name="CBSE Grade 1",
        class_level="Grade 1", variant="CBSE", service="DayScholar",
        academic_year="2026-27",
        lines=[
            {"head_code": "term1", "amount": 13000},
            {"head_code": "books", "amount": 7500},
            {"head_code": "transport", "amount": 6000},
            {"head_code": "music_dance", "amount": 1000},
        ],
        session=session,
    )
    out = await FeeService.apply_structure(
        student_id="stu-1", structure_code="CBSE-G1", optional_head_ids=["music_dance"],
        session=session,
    )
    lines = (await session.execute(
        select(FeeAgreementLine).where(FeeAgreementLine.agreement_id == out["id"])
    )).scalars().all()
    assert {l.head_id for l in lines} == {heads["term1"].id, heads["books"].id, heads["music_dance"].id}
    assert out["agreed_total"] == 21500

    with pytest.raises(FeeError):
        await FeeService.apply_structure(
            student_id="stu-2", structure_code="CBSE-G1", optional_head_ids=["term1"],
            session=session,
        )


@pytest.mark.asyncio
async def test_transport_zone_overrides_transport_line(session):
    await _seed(session)
    zone = TransportZone(
        id="z-kalugotlla", institution_id=TENANT_ID, code="KALUGOTLLA",
        name="Kalugotlla", amount=12000, villages="Kalugotlla",
    )
    session.add(zone)
    await session.flush()
    await FeeService.create_structure(
        code="CBSE-G1", name="CBSE Grade 1", class_level="Grade 1", variant="CBSE",
        academic_year="2026-27",
        lines=[
            {"head_code": "term1", "amount": 13000},
            {"head_code": "books", "amount": 7500},
            {"head_code": "transport", "amount": 6000},
        ],
        session=session,
    )
    out = await FeeService.apply_structure(
        student_id="stu-3", structure_code="CBSE-G1",
        optional_head_ids=["transport"], transport_zone_id=zone.id, session=session,
    )
    assert out["agreed_total"] == 32500
    # Structure template is untouched by the per-student zone override.
    lines = (await session.execute(select(FeeAgreementLine))).scalars().all()
    assert {float(l.agreed_amount) for l in lines} == {13000.0, 7500.0, 12000.0}


@pytest.mark.asyncio
async def test_resolve_structure_for_context_prefers_specific_match(session):
    await FeeService.create_firm(code="SCH", name="School", session=session)
    await FeeService.create_head(firm_code="SCH", code="term1", name="Term 1", session=session)
    await FeeService.create_structure(
        code="ALL", name="Generic", lines=[{"head_code": "term1", "amount": 1000}], session=session
    )
    specific = await FeeService.create_structure(
        code="CBSE-G1", name="CBSE Grade 1", class_level="Grade 1", variant="CBSE",
        campus_id="shantiniketan:CBSE", academic_year="2026-27", service="DayScholar",
        lines=[{"head_code": "term1", "amount": 13000}], session=session,
    )
    resolved = await FeeService.resolve_structure_for_context(
        session, programme_id=None, class_level="Grade 1",
        campus_id="shantiniketan:CBSE", academic_year="2026-27", service="DayScholar",
        variant="CBSE",
    )
    assert resolved.id == specific["id"]
    assert FeeService.structure_fits_context(
        resolved, class_level="Grade 2", variant="CBSE"
    ) is False


@pytest.mark.asyncio
async def test_revision_preserves_context_dimensions(session):
    await FeeService.create_firm(code="SCH", name="School", session=session)
    await FeeService.create_head(firm_code="SCH", code="term1", name="Term 1", session=session)
    await FeeService.create_structure(
        code="CBSE-G1", name="CBSE Grade 1", class_level="Grade 1", variant="CBSE",
        service="DayScholar", academic_year="2026-27",
        lines=[{"head_code": "term1", "amount": 13000}], session=session,
    )
    old = (await session.execute(select(FeeStructure))).scalar_one()
    await FeeService.revise_structure(
        structure_id=old.id, lines=[{"head_code": "term1", "amount": 14000}], session=session
    )
    new = (await session.execute(
        select(FeeStructure).where(FeeStructure.is_active.is_(True))
    )).scalar_one()
    assert (new.class_level, new.variant, new.service) == ("Grade 1", "CBSE", "DayScholar")
    assert new.version == 2
