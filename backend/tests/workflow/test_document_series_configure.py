"""Numbering administration: start numbers, format tokens, format sealing.

Professional series rules (SAP/Billora/TaxItEasy pattern):
* format + starting number are set before first issue (legacy continuation),
* once numbers are issued the format locks, the next number may only rise,
* {FY}/{YYYY}/{YY}/{CAMPUS} tokens expand at render time,
* school-facing numbers respect the UDISE+ 25-char [A-Za-z0-9/-] field.
"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.base import Base
from app.services.system.document_series_service import (
    DocumentSeriesError,
    DocumentSeriesService,
    SeriesLockedError,
    render,
)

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


def test_render_expands_tokens():
    assert render("{CAMPUS}-{FY}-", 42, 4, "", fiscal_key="2026-27", scope_chain="campus:MAIN") == "MAIN-2026-27-0042"
    assert render("ADM-{YYYY}-", 7, 3, "", fiscal_key="2026-27") == "ADM-2026-007"
    assert render("ADM", 42, 6, "") == "ADM000042"


@pytest.mark.asyncio
async def test_configure_start_number_then_allocate(session):
    state = await DocumentSeriesService.configure_series(
        session, series_key="admission", scope_chain="campus:MAIN", fiscal_key="2026-27",
        prefix="ADM-{FY}-", suffix="", padding=4, next_value=1001,
    )
    assert state["preview_next"] == "ADM-2026-27-1001"
    assert state["format_locked"] is False

    out = await DocumentSeriesService.allocate(
        series_key="admission", scope_chain="campus:MAIN", fiscal_key="2026-27", session=session,
    )
    assert out["number"] == "ADM-2026-27-1001"
    assert out["value"] == 1001


@pytest.mark.asyncio
async def test_configure_locks_format_after_first_issue(session):
    await DocumentSeriesService.configure_series(
        session, series_key="admission", scope_chain="campus:MAIN", fiscal_key="2026-27",
        prefix="ADM-{FY}-", padding=4, next_value=1001,
    )
    await DocumentSeriesService.allocate(
        series_key="admission", scope_chain="campus:MAIN", fiscal_key="2026-27", session=session,
    )

    with pytest.raises(SeriesLockedError):
        await DocumentSeriesService.configure_series(
            session, series_key="admission", scope_chain="campus:MAIN", fiscal_key="2026-27",
            prefix="NEW-",
        )
    with pytest.raises(DocumentSeriesError, match="never reused"):
        await DocumentSeriesService.configure_series(
            session, series_key="admission", scope_chain="campus:MAIN", fiscal_key="2026-27",
            next_value=1001,
        )

    raised = await DocumentSeriesService.configure_series(
        session, series_key="admission", scope_chain="campus:MAIN", fiscal_key="2026-27",
        next_value=2000,
    )
    assert raised["preview_next"] == "ADM-2026-27-2000"
    assert raised["format_locked"] is True


@pytest.mark.asyncio
async def test_configure_rejects_udise_violations(session):
    with pytest.raises(DocumentSeriesError, match="25 characters"):
        await DocumentSeriesService.configure_series(
            session, series_key="admission", scope_chain="campus:LONG", fiscal_key="2026-27",
            prefix="VERYLONGPREFIX-{FY}-", padding=12, next_value=1,
        )
    with pytest.raises(DocumentSeriesError, match="only letters, digits"):
        await DocumentSeriesService.configure_series(
            session, series_key="application", scope_chain="campus:BAD", fiscal_key="2026-27",
            prefix="ADM!", padding=6, next_value=1,
        )
    with pytest.raises(DocumentSeriesError, match="Unknown numbering token"):
        await DocumentSeriesService.configure_series(
            session, series_key="receipt", scope_chain="default", fiscal_key="2026-27",
            prefix="RCPT-{BOGUS}-", padding=6, next_value=1,
        )
