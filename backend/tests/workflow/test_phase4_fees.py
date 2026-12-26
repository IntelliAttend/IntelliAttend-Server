"""Phase 4 fee regressions: service-bound structures and money integrity."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.academic_term import AcademicTerm
from app.models.base import Base
from app.models.fee import FeeReceipt
from app.services import fee_service
from app.services.fee_service import FeeError, FeeService

TENANT_ID = "phase4_tenant"
YEAR = "2026-27"


@pytest.fixture(autouse=True)
def _tenant_context():
    from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context

    set_tenant_context(TenantContext(tenant_id=TENANT_ID, user_id="u-1", role="admin"))
    yield
    clear_tenant_context()


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    values = {
        "admission_services": ["DayScholar", "Residential"],
        "numbering_scope": "campus",
        "receipt_number_prefix": "RCPT",
    }

    async def fake_get(key, **kwargs):
        return values.get(key)

    monkeypatch.setattr(fee_service, "get_setting", fake_get)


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


async def _seed(session: AsyncSession) -> None:
    session.add(
        AcademicTerm(
            id="term1", institution_id=TENANT_ID, code="T1", name="Term 1",
            academic_year=YEAR, semester="I", term_scheme="semester", status="active",
        )
    )
    await FeeService.create_firm(session=session, code="TUITION", name="Tuition")
    await FeeService.create_head(
        session=session, firm_code="TUITION", code="TUITION", name="Tuition"
    )
    await FeeService.create_head(
        session=session, firm_code="TUITION", code="DISC", name="Concession",
        is_mandatory=False,
    )
    await session.flush()


async def test_discount_is_snapshotted_per_service(session: AsyncSession) -> None:
    await _seed(session)
    await FeeService.create_structure(
        session=session, code="DAY", name="Day Scholar", service="DayScholar",
        academic_year=YEAR, lines=[{"head_code": "TUITION", "amount": 3000}],
    )
    await FeeService.create_structure(
        session=session, code="RES", name="Residential", service="Residential",
        academic_year=YEAR,
        lines=[
            {"head_code": "TUITION", "amount": 3000},
            {"head_code": "DISC", "amount": -500},
        ],
    )
    day = await FeeService.apply_structure(
        session=session, student_id="s1", structure_code="DAY", academic_year=YEAR
    )
    res = await FeeService.apply_structure(
        session=session, student_id="s2", structure_code="RES", academic_year=YEAR
    )
    assert day["agreed_total"] == 3000
    assert res["agreed_total"] == 2500

    # The agreement snapshot owns the amount, not the mutable template.
    day_ledger = await FeeService.ledger(session, "s1", academic_year=YEAR)
    res_ledger = await FeeService.ledger(session, "s2", academic_year=YEAR)
    assert day_ledger["totals"]["agreed"] == 3000
    assert res_ledger["totals"]["agreed"] == 2500
    assert any(line["head_code"] == "DISC" and line["agreed"] == -500 for line in res_ledger["lines"])


async def test_structure_service_must_be_enabled(session: AsyncSession) -> None:
    await _seed(session)
    with pytest.raises(FeeError, match="not enabled"):
        await FeeService.create_structure(
            session=session, code="BAD", name="Bad service", service="NRI",
            academic_year=YEAR, lines=[{"head_code": "TUITION", "amount": 100}],
        )


async def test_receipt_number_skips_used_value(session: AsyncSession) -> None:
    await _seed(session)
    session.add(
        FeeReceipt(
            institution_id=TENANT_ID, student_id="old", number="RCPT000001",
            amount=100, currency_code="INR", mode="cash",
        )
    )
    await session.flush()
    receipt = await FeeService.collect(
        session=session, student_id="s1", amount=500, campus_id="campus-a",
        academic_year=YEAR,
    )
    assert receipt["number"] == "RCPT000002"
