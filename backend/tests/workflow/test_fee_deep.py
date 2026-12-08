"""Deep-fee contract tests: catalogue lifecycle, status derivation, group apply."""

from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.base import Base
from app.services.fee_service import FeeService, FeeStateError

TENANT_ID = "tenant_a"


@pytest.fixture(autouse=True)
def _tenant_context():
    from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context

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


async def _catalogue(session: AsyncSession) -> None:
    await FeeService.create_firm(code="TUI", name="Tuition", session=session)
    await FeeService.create_head(firm_code="TUI", code="term1", name="Term 1", session=session)
    await FeeService.create_structure(
        code="STD-1", name="Standard", lines=[{"head_code": "term1", "amount": 1000.0}],
        academic_year="2026-27", session=session,
    )


@pytest.mark.asyncio
async def test_head_in_use_cannot_be_deactivated(session):
    await _catalogue(session)
    with pytest.raises(FeeStateError, match="referenced by a fee structure"):
        await FeeService.deactivate_head(code="term1", session=session)


@pytest.mark.asyncio
async def test_unused_head_deactivates_and_hides_from_default_catalogue(session):
    await FeeService.create_firm(code="LIB", name="Library", session=session)
    await FeeService.create_head(firm_code="LIB", code="book", name="Book fee", session=session)
    out = await FeeService.deactivate_head(code="book", session=session)
    assert out["is_active"] is False
    active = await FeeService.list_catalogue(session)
    assert all(h["code"] != "book" for f in active["firms"] for h in f["heads"])
    full = await FeeService.list_catalogue(session, include_inactive=True)
    assert any(h["code"] == "book" for f in full["firms"] for h in f["heads"])


@pytest.mark.asyncio
async def test_firm_with_active_heads_cannot_be_deactivated(session):
    await FeeService.create_firm(code="T2", name="Firm Two", session=session)
    await FeeService.create_head(firm_code="T2", code="h2", name="Head Two", session=session)
    with pytest.raises(FeeStateError, match="active heads"):
        await FeeService.deactivate_firm(code="T2", session=session)


@pytest.mark.asyncio
async def test_empty_firm_deactivates_and_can_be_renamed(session):
    await FeeService.create_firm(code="T3", name="Firm Three", session=session)
    renamed = await FeeService.update_firm(
        code="T3", name="Renamed Firm", description="updated", session=session
    )
    assert renamed["name"] == "Renamed Firm"
    out = await FeeService.deactivate_firm(code="T3", session=session)
    assert out["is_active"] is False


@pytest.mark.asyncio
async def test_structure_serializer_exposes_version_metadata_and_currency(session):
    await _catalogue(session)
    items = await FeeService.list_structures(session)
    row = next(i for i in items if i["code"] == "STD-1")
    for key in ("version", "effective_from", "effective_to", "superseded_by_id", "currency_code"):
        assert key in row
    assert row["currency_code"] == "INR"


def test_adjustment_status_derivation():
    assert FeeService._adjustment_status(SimpleNamespace(approved_at="x", reason=None)) == "approved"
    assert FeeService._adjustment_status(
        SimpleNamespace(approved_at=None, reason="[rejected] duplicate")
    ) == "rejected"
    assert FeeService._adjustment_status(
        SimpleNamespace(approved_at=None, reason="needs document")
    ) == "pending"


@pytest.mark.asyncio
async def test_apply_group_reports_non_null_agreement_id(session, monkeypatch):
    from app.models.student_profile import StudentProfile

    session.add(StudentProfile(
        id=1, user_id="stu-1", roll_number="R1", institution_id=TENANT_ID
    ))
    await session.flush()

    async def fake_apply(s, *, student_id, structure_code, academic_year):
        return {"id": "agr-99", "student_id": student_id}

    monkeypatch.setattr(FeeService, "apply_structure", fake_apply)
    out = await FeeService.apply_structure_to_group(
        session, structure_code="STD-1", academic_year="2026-27"
    )
    assert out["applied"] == 1
    assert out["items"][0]["agreement_id"] == "agr-99"
