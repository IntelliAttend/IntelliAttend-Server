"""Phase 1 admissions lifecycle: resume, delete tombstone, year filter,
onboarding progress + attestations, admission-services setting."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.base import Base
from tests.workflow.test_admission_spine import CAPS, TENANT_ID, _seed_flow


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


async def _seed_flow_with_cancel_resume(session):
    from app.models.workflow import WorkflowTransition

    await _seed_flow(session)
    session.add_all([
        WorkflowTransition(
            workflow_code="admission.approval", from_state="draft", action="cancel",
            to_state="cancelled", label="Cancel", required_capability="admission:submit",
            is_terminal=True, order=9,
        ),
        WorkflowTransition(
            workflow_code="admission.approval", from_state="cancelled", action="resume",
            to_state="draft", label="Resume admission", required_capability="admission:submit",
            order=10,
        ),
    ])
    await session.commit()


@pytest.mark.asyncio
async def test_cancel_then_resume_returns_to_draft(session):
    from app.modules.admissions.service import AdmissionService

    await _seed_flow_with_cancel_resume(session)
    enquiry = await AdmissionService.create_enquiry(
        {"student_name": "Resume Test"}, created_by="u-1", session=session,
    )
    cancelled = await AdmissionService.act(
        enquiry["id"], "cancel", actor_id="u-1", actor_capabilities=CAPS, session=session,
    )
    assert cancelled["state"] == "cancelled"

    resumed = await AdmissionService.act(
        enquiry["id"], "resume", actor_id="u-1", actor_capabilities=CAPS, session=session,
    )
    assert resumed["state"] == "draft"


@pytest.mark.asyncio
async def test_delete_tombstone_blocks_mutations_but_stays_displayable(session):
    from app.modules.admissions.service import (
        AdmissionService,
        AdmissionStateError,
    )

    await _seed_flow_with_cancel_resume(session)
    enquiry = await AdmissionService.create_enquiry(
        {"student_name": "Delete Test"}, created_by="u-1", session=session,
    )
    deleted = await AdmissionService.delete_admission(
        enquiry["id"], actor_id="u-admin", session=session,
    )
    assert deleted["deleted_at"] is not None

    with pytest.raises(AdmissionStateError, match="deleted"):
        await AdmissionService.update_enquiry(
            enquiry["id"], {"student_name": "New Name"}, actor_id="u-1", session=session,
        )
    with pytest.raises(AdmissionStateError, match="deleted"):
        await AdmissionService.act(
            enquiry["id"], "submit", actor_id="u-1", actor_capabilities=CAPS, session=session,
        )
    with pytest.raises(AdmissionStateError, match="already deleted"):
        await AdmissionService.delete_admission(
            enquiry["id"], actor_id="u-admin", session=session,
        )

    detail = await AdmissionService.get(session, enquiry["id"])
    assert detail is not None
    assert detail["deleted_at"] is not None
    assert detail["student_name"] == "Delete Test"


@pytest.mark.asyncio
async def test_delete_enrolled_student_refused(session):
    from app.models.admission import Admission
    from app.modules.admissions.service import AdmissionService, AdmissionStateError

    await _seed_flow(session)
    enquiry = await AdmissionService.create_enquiry(
        {"student_name": "Enrolled Test"}, created_by="u-1", session=session,
    )
    row = (await session.execute(
        select(Admission).where(Admission.id == enquiry["id"])
    )).scalar_one()
    row.state = "student"
    row.student_id = "student-1"
    await session.flush()

    with pytest.raises(AdmissionStateError, match="Enrolled"):
        await AdmissionService.delete_admission(
            enquiry["id"], actor_id="u-admin", session=session,
        )


@pytest.mark.asyncio
async def test_list_year_filter_and_deleted_views(session):
    from app.modules.admissions.service import AdmissionService

    await _seed_flow(session)
    a = await AdmissionService.create_enquiry(
        {"student_name": "Year A", "academic_year": "2026-27"}, created_by="u-1", session=session,
    )
    b = await AdmissionService.create_enquiry(
        {"student_name": "Year B"}, created_by="u-1", session=session,
    )

    items, total = await AdmissionService.list_admissions(session, academic_year="2026-27")
    assert [i["id"] for i in items] == [a["id"]]
    assert total == 1

    await AdmissionService.delete_admission(b["id"], actor_id="u-admin", session=session)

    items, _ = await AdmissionService.list_admissions(session)
    assert [i["id"] for i in items] == [a["id"]]

    items, _ = await AdmissionService.list_admissions(session, deleted=True)
    assert [i["id"] for i in items] == [b["id"]]


@pytest.mark.asyncio
async def test_progress_and_attestations(session):
    from app.models.admission import Admission
    from app.modules.admissions.service import AdmissionError, AdmissionService
    from tests.workflow.test_admission_completion import _seed_verified_documents

    await _seed_flow(session)
    enquiry = await AdmissionService.create_enquiry(
        {"student_name": "Progress Test"}, created_by="u-1", session=session,
    )
    aid = enquiry["id"]

    detail = await AdmissionService.get(session, aid)
    assert detail["onboarding_tabs"]["admission_info"] is True
    assert detail["onboarding_tabs"]["medical"] is False
    assert detail["onboarding_progress"] == 10

    stamped = await AdmissionService.attest(session, aid, "medical", actor_id="u-1")
    assert stamped["onboarding_tabs"]["medical"] is True
    assert stamped["attestations"]["medical"]["by"] == "u-1"

    with pytest.raises(AdmissionError, match="cannot be attested"):
        await AdmissionService.attest(session, aid, "documents", actor_id="u-1")

    await AdmissionService.attest(session, aid, "siblings", actor_id="u-1")
    await AdmissionService.attest(session, aid, "notes", actor_id="u-1")
    await AdmissionService.attest(session, aid, "family_photos", actor_id="u-1")
    await _seed_verified_documents(session, aid)
    row = (await session.execute(select(Admission).where(Admission.id == aid))).scalar_one()
    row.fee_structure_id = "fs-1"
    await session.flush()

    detail = await AdmissionService.get(session, aid)
    tabs = detail["onboarding_tabs"]
    assert tabs["documents"] is True
    assert tabs["fee_record"] is True
    assert tabs["sibling"] is True and tabs["notes"] is True and tabs["family_photos"] is True
    # admission_info + medical + siblings + notes + photos + documents + fee = 7/10
    assert detail["onboarding_progress"] == 70


@pytest.mark.asyncio
async def test_attest_on_deleted_refused(session):
    from app.modules.admissions.service import AdmissionService, AdmissionStateError

    await _seed_flow(session)
    enquiry = await AdmissionService.create_enquiry(
        {"student_name": "Attest Deleted"}, created_by="u-1", session=session,
    )
    await AdmissionService.delete_admission(
        enquiry["id"], actor_id="u-admin", session=session,
    )
    with pytest.raises(AdmissionStateError, match="deleted"):
        await AdmissionService.attest(session, enquiry["id"], "medical", actor_id="u-1")


@pytest.mark.asyncio
async def test_create_with_fee_preference_and_year(session):
    from app.modules.admissions.service import AdmissionService

    await _seed_flow(session)
    enquiry = await AdmissionService.create_enquiry(
        {
            "student_name": "Fee Pref",
            "academic_year": "2026-27",
            "fee_structure_id": "fs-42",
        },
        created_by="u-1", session=session,
    )
    detail = await AdmissionService.get(session, enquiry["id"])
    assert detail["fee_structure_id"] == "fs-42"
    assert detail["academic_year"] == "2026-27"
    assert detail["onboarding_tabs"]["fee_record"] is True


def test_admission_services_setting_default_and_validation():
    from app.core.settings import InvalidSettingValueError, _coerce, spec_for

    spec = spec_for("admission_services")
    assert spec.default == ["DayScholar", "Residential", "Semi-Residential", "Transport"]
    assert _coerce(spec, ["DayScholar", "Transport"]) == ["DayScholar", "Transport"]
    with pytest.raises(InvalidSettingValueError):
        _coerce(spec, [])
    with pytest.raises(InvalidSettingValueError):
        _coerce(spec, ["X" * 21])
