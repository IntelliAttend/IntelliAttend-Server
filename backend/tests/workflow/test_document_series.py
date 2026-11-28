"""DocumentSeriesService contract tests.

The guarantees a school depends on: numbers are gapless within a series,
scoped per tenant/scope/fiscal key, and auditable through the watermark.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.base import Base
from app.services.system.document_series_service import (
    DocumentSeriesService,
    SeriesNotFoundError,
    render,
)

TENANT_ID = "tenant_a"


@pytest.fixture(autouse=True)
def _tenant_context():
    """Every tenant-scoped read and write needs a context (fail closed)."""
    from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context

    set_tenant_context(
        TenantContext(tenant_id=TENANT_ID, user_id="u-1", role="admin")
    )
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


@pytest.mark.asyncio
async def test_render_pads_the_numeric_part():
    assert render("ADM", 42, 6, "") == "ADM000042"
    assert render("", 7, 3, "-X") == "007-X"


@pytest.mark.asyncio
async def test_ensure_series_is_idempotent(session):
    a = await DocumentSeriesService.ensure_series(
        series_key="admission", scope_chain="default", prefix="ADM", session=session
    )
    b = await DocumentSeriesService.ensure_series(
        series_key="admission", scope_chain="default", prefix="ADM", session=session
    )
    assert a.id == b.id


@pytest.mark.asyncio
async def test_numbers_are_sequential_and_gapless(session):
    await DocumentSeriesService.ensure_series(
        series_key="admission", prefix="ADM", padding=6, session=session
    )
    first = await DocumentSeriesService.allocate(series_key="admission", session=session)
    second = await DocumentSeriesService.allocate(series_key="admission", session=session)
    assert first["value"] == 1
    assert second["value"] == 2
    assert first["number"] == "ADM000001"
    assert second["number"] == "ADM000002"


@pytest.mark.asyncio
async def test_allocating_an_unknown_series_is_an_error(session):
    with pytest.raises(SeriesNotFoundError):
        await DocumentSeriesService.allocate(
            series_key="never_created", auto_ensure=False, session=session
        )


@pytest.mark.asyncio
async def test_scopes_do_not_share_a_counter(session):
    await DocumentSeriesService.ensure_series(
        series_key="receipt", scope_chain="campus:1", session=session
    )
    await DocumentSeriesService.ensure_series(
        series_key="receipt", scope_chain="campus:2", session=session
    )
    a = await DocumentSeriesService.allocate(series_key="receipt", scope_chain="campus:1", session=session)
    b = await DocumentSeriesService.allocate(series_key="receipt", scope_chain="campus:2", session=session)
    assert a["value"] == 1
    assert b["value"] == 1


@pytest.mark.asyncio
async def test_fiscal_key_restarts_the_series(session):
    await DocumentSeriesService.ensure_series(
        series_key="admission", fiscal_key="2025-26", session=session
    )
    await DocumentSeriesService.ensure_series(
        series_key="admission", fiscal_key="2026-27", session=session
    )
    a = await DocumentSeriesService.allocate(
        series_key="admission", fiscal_key="2025-26", session=session
    )
    b = await DocumentSeriesService.allocate(
        series_key="admission", fiscal_key="2026-27", session=session
    )
    assert a["value"] == 1
    assert b["value"] == 1


@pytest.mark.asyncio
async def test_watermark_records_the_last_issued_value(session):
    await DocumentSeriesService.ensure_series(series_key="tc", session=session)
    await DocumentSeriesService.allocate(series_key="tc", session=session)
    await DocumentSeriesService.allocate(series_key="tc", session=session)
    state = await DocumentSeriesService.current_state(session, "tc")
    assert state is not None
    assert state["last_issued_value"] == 2
    assert state["next_value"] == 3
    assert state["last_issued_at"] is not None
