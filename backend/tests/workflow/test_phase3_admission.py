"""Phase 3 admission regressions: quota, term, readiness and numbering.

Each test uses an in-memory tenant-scoped database and real service code;
settings are stubbed at the service boundary so the validators are exercised
without a full tenant seed.
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.academic_term import AcademicTerm
from app.models.admission import Admission
from app.models.base import Base
from app.services import admission_service
from app.services.admission_service import AdmissionError, AdmissionService

TENANT_ID = "phase3_tenant"
TERM_ID = "phase3-term"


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


@pytest.fixture(autouse=True)
def _settings(monkeypatch):
    values = {
        "admission_types": ["Regular", "Lateral Entry"],
        "admission_quotas": ["General", "OBC", "SC", "ST", "EWS"],
        "fiscal_year_start_month": 4,
        "admission_number_prefix": "ADM",
    }

    async def fake_get(key, **kwargs):
        return values.get(key)

    monkeypatch.setattr(admission_service, "get_setting", fake_get)


async def _seed_term(session: AsyncSession) -> None:
    session.add(
        AcademicTerm(
            id=TERM_ID,
            institution_id=TENANT_ID,
            code="T1",
            name="Term 1",
            academic_year="2026-27",
            semester="I",
            term_scheme="semester",
            status="active",
        )
    )
    await session.flush()


async def test_quota_must_be_configured(session: AsyncSession) -> None:
    await _seed_term(session)
    with pytest.raises(AdmissionError, match="not configured"):
        await AdmissionService._validate_placement(
            session,
            {"quota": "Imaginary Quota", "academic_year": "2026-27", "term_id": TERM_ID},
        )
    await AdmissionService._validate_placement(
        session,
        {"quota": "OBC", "academic_year": "2026-27", "term_id": TERM_ID},
    )


async def test_term_must_match_academic_year(session: AsyncSession) -> None:
    await _seed_term(session)
    with pytest.raises(AdmissionError, match="belongs to 2026-27"):
        await AdmissionService._validate_placement(
            session,
            {"academic_year": "2027-28", "term_id": TERM_ID},
        )


async def test_readiness_reports_blocking_items(session: AsyncSession) -> None:
    await _seed_term(session)
    admission = Admission(
        id="a1",
        institution_id=TENANT_ID,
        application_no="APP000001",
        student_name="Test Student",
        first_name="Test",
        last_name="Student",
        guardian_name="Guardian",
        guardian_phone="9000000000",
        state="draft",
        academic_year="2026-27",
        term_id=TERM_ID,
    )
    session.add(admission)
    await session.flush()
    result = await AdmissionService.enrolment_readiness(session, "a1")
    assert result["can_enrol"] is False
    assert "Approved" in result["blocking"]
    assert "Mandatory documents verified" in result["blocking"]
    assert "Fee structure agreed" in result["blocking"]
    phone = next(c for c in result["checks"] if c["key"] == "phone_verified")
    assert phone["required"] is False


async def test_admission_number_skips_used_value(session: AsyncSession, monkeypatch) -> None:
    session.add(
        Admission(
            id="used",
            institution_id=TENANT_ID,
            application_no="APP000001",
            admission_no="ADM000001",
            student_name="Existing",
            state="student",
        )
    )
    await session.flush()
    issued = iter(["ADM000001", "ADM000002"])

    async def fake_next(**kwargs):
        return next(issued)

    monkeypatch.setattr(
        admission_service.DocumentSeriesService, "next_number", fake_next
    )
    number = await AdmissionService._allocate_admission_no(
        session, scope="campus-a", fiscal_key="2026-27", prefix="ADM"
    )
    assert number == "ADM000002"
