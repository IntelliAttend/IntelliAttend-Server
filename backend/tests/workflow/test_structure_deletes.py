"""Structure deletes: terms and intake batches (missing-endpoint gap).

The Structure screen could create terms/batches but never remove them.
These pin the delete guards mirroring program delete: unused rows delete,
the active term refuses, and rows still referenced by sections/admissions
refuse with a readable 409 instead of a raw FK failure.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.base import Base

TENANT_ID = "tenant_a"


@pytest.fixture(autouse=True)
def _tenant_context():
    from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context

    set_tenant_context(TenantContext(tenant_id=TENANT_ID))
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


class _Factory:
    """Router sessions land on the test session (extra commits are harmless)."""

    def __init__(self, session):
        self._s = session

    def __call__(self):
        return self

    async def __aenter__(self):
        return self._s

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def router_factory(session, monkeypatch):
    monkeypatch.setattr(
        "app.modules.academics.router.get_session_factory",
        lambda: _Factory(session),
    )


async def _term(session, term_id: str, *, status: str = "draft"):
    from app.models.academic_term import AcademicTerm

    # Not 2026-27/I-Sem: the shared workflow conftest seeds that term.
    row = AcademicTerm(
        id=term_id, institution_id=TENANT_ID, code=term_id.upper(), name=term_id,
        academic_year="2030-31", semester="I-Sem", status=status,
    )
    session.add(row)
    await session.flush()
    return row


async def _section(session, *, term_id=None, batch_id=None):
    from app.models.department import Section

    row = Section(
        id=f"sec-{term_id or batch_id}", institution_id=TENANT_ID, name="A",
        academic_year="2030-31", semester="I-Sem", term_id=term_id, batch_id=batch_id,
    )
    session.add(row)
    await session.flush()
    return row


@pytest.mark.asyncio
async def test_delete_unused_term_then_404(session, router_factory):
    from app.models.academic_term import AcademicTerm
    from app.modules.academics.router import delete_term

    await _term(session, "term-free")
    await delete_term("term-free", ctx=SimpleNamespace())
    assert (await session.execute(
        select(AcademicTerm).where(AcademicTerm.id == "term-free")
    )).scalar_one_or_none() is None

    with pytest.raises(HTTPException) as exc:
        await delete_term("term-free", ctx=SimpleNamespace())
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_delete_active_term_refused(session, router_factory):
    from app.modules.academics.router import delete_term

    await _term(session, "term-active", status="active")
    with pytest.raises(HTTPException) as exc:
        await delete_term("term-active", ctx=SimpleNamespace())
    assert exc.value.status_code == 409
    assert "active term" in str(exc.value.detail)


@pytest.mark.asyncio
async def test_delete_term_in_use_by_section_refused(session, router_factory):
    from app.modules.academics.router import delete_term

    await _term(session, "term-linked")
    await _section(session, term_id="term-linked")
    with pytest.raises(HTTPException) as exc:
        await delete_term("term-linked", ctx=SimpleNamespace())
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_delete_batch_guards(session, router_factory):
    from app.models.admission_batch import AdmissionBatch
    from app.modules.academics.router import delete_batch

    free = AdmissionBatch(code="B-FREE", name="Free", admission_year=2026, institution_id=TENANT_ID)
    used = AdmissionBatch(code="B-USED", name="Used", admission_year=2026, institution_id=TENANT_ID)
    session.add_all([free, used])
    await session.flush()
    await _section(session, batch_id=used.id)

    with pytest.raises(HTTPException) as exc:
        await delete_batch(used.id, ctx=SimpleNamespace())
    assert exc.value.status_code == 409

    await delete_batch(free.id, ctx=SimpleNamespace())
    assert (await session.execute(
        select(AdmissionBatch).where(AdmissionBatch.id == free.id)
    )).scalar_one_or_none() is None

    with pytest.raises(HTTPException) as exc:
        await delete_batch(99999, ctx=SimpleNamespace())
    assert exc.value.status_code == 404
