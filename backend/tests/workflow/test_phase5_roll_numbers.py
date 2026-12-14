"""Phase 5 roll numbers — section-scoped proposals, human-in-the-loop, tenant-safe."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context
from app.core.tenancy.errors import TenantContextMissingError
from app.models.base import Base
from app.models.department import Department, Program, Section
from app.models.student_profile import StudentProfile
from app.services.roll_number_service import (
    RollSectionNotFoundError,
    scope_chain_for,
    consume,
    suggest,
)
from app.services.system.document_series_service import DocumentSeriesService

TENANT_A = "phase5_tenant_a"
TENANT_B = "phase5_tenant_b"
YEAR = "2026-27"


@pytest.fixture(autouse=True)
def _tenant_context():
    set_tenant_context(TenantContext(tenant_id=TENANT_A, user_id="u-1", role="admin"))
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


async def _seed_section(session: AsyncSession, section_id: str, tenant: str) -> Section:
    session.add(Department(id=f"d-{tenant}", institution_id=tenant, name="Dept", code="D"))
    session.add(
        Program(
            id=f"p-{tenant}", institution_id=tenant, department_id=f"d-{tenant}",
            name="Programme", code="P",
        )
    )
    section = Section(
        id=section_id, institution_id=tenant, program_id=f"p-{tenant}",
        name=section_id, academic_year=YEAR, semester="I",
    )
    session.add(section)
    await session.flush()
    return section


async def _configure(session: AsyncSession, section_id: str, prefix: str) -> None:
    await DocumentSeriesService.configure_series(
        session,
        series_key="roll",
        scope_chain=scope_chain_for(section_id),
        fiscal_key=YEAR,
        prefix=prefix,
        suffix="",
        padding=3,
        next_value=1,
    )
    await session.flush()


async def test_suggest_is_tenant_scoped(session: AsyncSession) -> None:
    await _seed_section(session, "s-a", TENANT_A)
    await _configure(session, "s-a", "CSEA-")

    a = await suggest(session, "s-a")
    assert a["configured"] is True
    assert a["suggested_roll_number"] == "CSEA-001"
    assert a["section_name"] == "s-a"

    # Another tenant's identically-keyed series is a different row.
    set_tenant_context(TenantContext(tenant_id=TENANT_B, user_id="u-2", role="admin"))
    await _seed_section(session, "s-b", TENANT_B)
    await _configure(session, "s-b", "OTHER-")
    b = await suggest(session, "s-b")
    assert b["suggested_roll_number"] == "OTHER-001"

    # A section owned by tenant A is invisible — not merely empty — to B.
    with pytest.raises(RollSectionNotFoundError):
        await suggest(session, "s-a")

    set_tenant_context(TenantContext(tenant_id=TENANT_A, user_id="u-1", role="admin"))


async def test_consume_advances_proposal_and_flags_collision(session: AsyncSession) -> None:
    await _seed_section(session, "s-a", TENANT_A)
    await _configure(session, "s-a", "CSEA-")

    assert (await suggest(session, "s-a"))["suggested_roll_number"] == "CSEA-001"
    assert await consume(session, "s-a") == "CSEA-001"
    nxt = await suggest(session, "s-a")
    assert nxt["suggested_roll_number"] == "CSEA-002"
    assert nxt["collision"] is False

    session.add(
        StudentProfile(
            user_id="u-existing", institution_id=TENANT_A,
            roll_number="CSEA-002", section_id="s-a",
        )
    )
    await session.flush()
    collided = await suggest(session, "s-a")
    assert collided["suggested_roll_number"] == "CSEA-002"
    assert collided["collision"] is True
    assert "already used" in collided["message"]


async def test_missing_series_is_advisory_noop(session: AsyncSession) -> None:
    await _seed_section(session, "s-a", TENANT_A)
    state = await suggest(session, "s-a")
    assert state["configured"] is False
    assert state["suggested_roll_number"] is None
    assert await consume(session, "s-a") is None


async def test_no_tenant_context_fails_closed(session: AsyncSession) -> None:
    clear_tenant_context()
    with pytest.raises(TenantContextMissingError):
        await suggest(session, "s-a")
