"""Application-number allocation regressions (staging incident 2026-12-11).

Staging logs showed a wizard draft-save failing with
``duplicate key (institution_id, application_no)=(fresh-test-tenant,
APP000001)``: the tenant numbers per campus by default, the wizard's
free-text Campus ID held the junk value ``"choice"``, so a fresh
``campus:choice`` counter re-issued ``APP000001`` against the
institution-wide unique index — and the unhandled IntegrityError bypassed
CORS, so the browser reported a connection failure instead of the 500.

Covered here:
* unknown campus ids are rejected readably (AdmissionError -> HTTP 400),
  never reaching the composite campus FK as a raw IntegrityError;
* a campus-scoped counter that would re-issue an existing institution
  number skips ahead to a free one;
* IntegrityError has a registered JSON handler (409) that runs inside the
  CORS middleware, so browsers can read constraint failures.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.base import Base
from tests.workflow.test_admission_spine import TENANT_ID, _seed_flow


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


@pytest.mark.asyncio
async def test_create_rejects_unknown_campus(session):
    from app.models.admission import Admission
    from app.modules.admissions.service import AdmissionError, AdmissionService

    await _seed_flow(session)
    with pytest.raises(AdmissionError, match="Unknown campus"):
        await AdmissionService.create_enquiry(
            {"student_name": "Bala", "campus_id": "choice"},
            created_by="u-1", session=session,
        )
    rows = (await session.execute(select(Admission))).scalars().all()
    assert rows == []


@pytest.mark.asyncio
async def test_campus_scoped_number_skips_existing_institution_number(session):
    from app.models.admission import Admission
    from app.models.campus import Campus
    from app.modules.admissions.service import AdmissionService

    await _seed_flow(session)
    first = await AdmissionService.create_enquiry(
        {"student_name": "First"}, created_by="u-1", session=session,
    )
    assert first["application_no"] == "APP000001"

    session.add(Campus(id="campus-main", institution_id=TENANT_ID, code="MAIN", name="Main Campus"))
    await session.flush()

    # Per-campus numbering (the default) starts its own counter at 1, which
    # would collide with the institution-scoped APP000001 above.
    second = await AdmissionService.create_enquiry(
        {"student_name": "Second", "campus_id": "campus-main"},
        created_by="u-1", session=session,
    )
    assert second["application_no"] == "APP000002"
    assert second["campus_id"] == "campus-main"

    rows = (await session.execute(select(Admission))).scalars().all()
    assert {r.application_no for r in rows} == {"APP000001", "APP000002"}


def test_create_schema_accepts_composite_campus_id():
    """Campus ids are composite ("<institution>:<code>", up to 50 chars).

    Staging campuses look like ``fresh-test-tenant:AIML BLOCK`` (28 chars);
    the create schema's old 20-char cap rejected them with a 422 even
    though the column is String(50).
    """
    from app.modules.admissions.schemas import AdmissionCreate

    body = AdmissionCreate(student_name="Bala", campus_id="fresh-test-tenant:AIML BLOCK")
    assert body.campus_id == "fresh-test-tenant:AIML BLOCK"


@pytest.mark.asyncio
async def test_integrity_error_handler_returns_readable_409():
    import json

    from sqlalchemy.exc import IntegrityError
    from starlette.requests import Request

    import main as main_module

    assert IntegrityError in main_module.app.exception_handlers

    request = Request({"type": "http", "method": "POST", "path": "/api/v1/admissions"})
    exc = IntegrityError("INSERT INTO admissions ...", {}, Exception("duplicate key"))
    response = await main_module.integrity_error_handler(request, exc)
    assert response.status_code == 409
    body = json.loads(response.body.decode())
    assert body["success"] is False
    assert body["error_code"] == "CONFLICT"
