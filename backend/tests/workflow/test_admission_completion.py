"""Admissions completion: document checklist gate, seats, merit, guardian notice."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.base import Base
from app.models.user import User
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


async def _seed_verified_documents(session, admission_id):
    from app.models.document import StudentDocument
    from app.services.admission_service import REQUIRED_DOCUMENTS

    for _key, label in REQUIRED_DOCUMENTS:
        session.add(StudentDocument(
            admission_id=admission_id, institution_id=TENANT_ID,
            document_title=label, doc_type=label,
            verified_at=datetime.now(UTC), verified_by="u-1",
        ))
    await session.flush()


async def _walk_to_fee_agreed(session, name: str) -> str:
    from app.modules.admissions.service import AdmissionService

    enquiry = await AdmissionService.create_enquiry(
        {"student_name": name, "guardian_email": "guardian@example.com"},
        created_by="u-1", session=session,
    )
    await AdmissionService.act(enquiry["id"], "submit", actor_id="u-1",
                               actor_capabilities=CAPS, session=session)
    await AdmissionService.act(
        enquiry["id"], "agree_fee", actor_id="u-1", actor_capabilities=CAPS,
        fee_structure_id="fs1", session=session,
    )
    return enquiry["id"]


@pytest.mark.asyncio
async def test_approve_blocked_until_documents_verified(session):
    from app.modules.admissions.service import AdmissionService, AdmissionStateError

    await _seed_flow(session)
    admission_id = await _walk_to_fee_agreed(session, "Doc Test")

    with pytest.raises(AdmissionStateError, match="Mandatory documents incomplete"):
        await AdmissionService.act(
            admission_id, "approve", actor_id="u-2", actor_capabilities=CAPS, session=session,
        )

    # Seed documents but leave them unverified: still blocked.
    from app.models.document import StudentDocument
    from app.services.admission_service import REQUIRED_DOCUMENTS

    for _key, label in REQUIRED_DOCUMENTS:
        session.add(StudentDocument(
            admission_id=admission_id, institution_id=TENANT_ID,
            document_title=label, doc_type=label,
        ))
    await session.flush()
    with pytest.raises(AdmissionStateError, match="incomplete or unverified"):
        await AdmissionService.act(
            admission_id, "approve", actor_id="u-2", actor_capabilities=CAPS, session=session,
        )

    # Verify each document through the service: approval now passes.
    docs = (await session.execute(
        select(StudentDocument).where(StudentDocument.admission_id == admission_id)
    )).scalars().all()
    for doc in docs:
        await AdmissionService.verify_document(
            session, admission_id, doc.id, verified=True, actor_id="u-2",
        )
    checklist = await AdmissionService.checklist(session, admission_id)
    assert checklist["complete"] is True

    approved = await AdmissionService.act(
        admission_id, "approve", actor_id="u-2", actor_capabilities=CAPS, session=session,
    )
    assert approved["state"] == "approved"


@pytest.mark.asyncio
async def test_guardian_notification_recorded_on_approve(session):
    from app.models.notification import StoredNotification
    from app.modules.admissions.service import AdmissionService

    await _seed_flow(session)
    session.add(User(
        id="guardian-user-1", institution_id=TENANT_ID, name="Guardian",
        email="guardian@example.com", role="faculty", auth_status="active",
        is_active=True, firebase_uid="guardian-user-1",
    ))
    await session.flush()

    admission_id = await _walk_to_fee_agreed(session, "Notify Test")
    await _seed_verified_documents(session, admission_id)
    approved = await AdmissionService.act(
        admission_id, "approve", actor_id="u-2", actor_capabilities=CAPS, session=session,
    )
    assert approved["guardian_notification"]["recorded"] is True
    rows = (await session.execute(
        select(StoredNotification).where(StoredNotification.user_id == "guardian-user-1")
    )).scalars().all()
    # submit + agree_fee + approve each record one decision notification.
    assert len(rows) == 3
    assert all(r.type == "admission_decision" for r in rows)
    assert {r.data["action"] for r in rows} == {"submit", "agree_fee", "approve"}


@pytest.mark.asyncio
async def test_seat_capacity_enforced_at_enrol(session):
    from app.models.academic_term import AcademicTerm
    from app.models.department import Department, Program, Section
    from app.modules.admissions.service import AdmissionService, AdmissionStateError

    await _seed_flow(session)
    session.add(Department(id="dept-1", institution_id=TENANT_ID, name="General"))
    session.add(Program(id="prog-1", institution_id=TENANT_ID, department_id="dept-1", name="General Program"))
    session.add(Section(
        id="sec-1", institution_id=TENANT_ID, program_id="prog-1", name="Section A",
        academic_year="2026-27", semester="Semester 1", capacity=1,
    ))
    session.add(AcademicTerm(
        id="term-1", institution_id=TENANT_ID, code="2026-27-s1", name="Term 1",
        academic_year="2026-27", semester="Semester 1", status="active",
        starts_on=date(2026, 6, 1), ends_on=date(2027, 5, 31),
    ))
    await session.flush()

    async def _approved(name: str, roll: str) -> str:
        enquiry = await AdmissionService.create_enquiry(
            {"student_name": name, "section_id": "sec-1", "academic_year": "2026-27"},
            created_by="u-1", session=session,
        )
        for action in ("submit", "agree_fee"):
            await AdmissionService.act(
                enquiry["id"], action, actor_id="u-1", actor_capabilities=CAPS,
                fee_structure_id="fs1" if action == "agree_fee" else None, session=session,
            )
        await _seed_verified_documents(session, enquiry["id"])
        await AdmissionService.act(
            enquiry["id"], "approve", actor_id="u-2", actor_capabilities=CAPS, session=session,
        )
        return enquiry["id"]

    first = await _approved("First", "26-001")
    await AdmissionService.enrol(
        first, roll_number="26-001", academic_year="2026-27",
        actor_id="u-1", actor_capabilities=CAPS, session=session,
    )

    second = await _approved("Second", "26-002")

    # Matrix before the blocked enrolment: seat taken + one approved waiting.
    matrix = await AdmissionService.seat_matrix(session, academic_year="2026-27")
    row = next(r for r in matrix if r["section_id"] == "sec-1")
    assert row["capacity"] == 1 and row["enrolled"] == 1 and row["approved"] == 1
    assert row["available"] == -1

    # The workflow engine commits internally, so no savepoint games here:
    # the capacity refusal itself is the assertion.
    with pytest.raises(AdmissionStateError, match="full"):
        await AdmissionService.enrol(
            second, roll_number="26-002", academic_year="2026-27",
            actor_id="u-1", actor_capabilities=CAPS, session=session,
        )


@pytest.mark.asyncio
async def test_merit_list_orders_by_percentage(session):
    from app.modules.admissions.service import AdmissionService

    await _seed_flow(session)
    for name, pct, app_no in (("Low", 55.0, None), ("Topper", 97.5, None), ("Mid", 80.0, None)):
        await AdmissionService.create_enquiry(
            {"student_name": name, "previous_percentage": pct},
            created_by="u-1", session=session,
        )
    await AdmissionService.create_enquiry(
        {"student_name": "NoScore"}, created_by="u-1", session=session,
    )

    merit = await AdmissionService.merit_list(session)
    assert [m["student_name"] for m in merit] == ["Topper", "Mid", "Low", "NoScore"]
    assert [m["rank"] for m in merit] == [1, 2, 3, 4]
