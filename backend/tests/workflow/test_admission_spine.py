"""End-to-end test of the student spine, Stage 0 to Stage 3.

This is the test that matters most: it walks a student from enquiry to
enrolment exactly as the school does, and checks that the platform services
(the workflow engine, the document series, the event bus, the checklist
module) do their jobs.

    enquiry -> submit -> agree fee -> approve -> enrol
            -> application number, admission number, student record,
               onboarding checklists opened by a subscriber
"""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.base import Base
from app.models.user import User

TENANT_ID = "tenant_a"

CAPS = [
    "admission:submit",
    "admission:fee",
    "admission:approve",
    "admission:enrol",
]


@pytest.fixture(autouse=True)
def _tenant_context():
    from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context

    set_tenant_context(TenantContext(tenant_id=TENANT_ID, user_id="u-1", role="admin"))
    yield
    clear_tenant_context()


@pytest.fixture(autouse=True)
def _clean_registry():
    from app.core import outbox as outbox_module
    from app.modules.admissions import subscribers as admission_subscribers

    outbox_module._HANDLERS.clear()
    admission_subscribers.register()
    yield
    outbox_module._HANDLERS.clear()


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


async def _seed_flow(session: AsyncSession) -> None:
    """The seeded admission.approval flow, as scripts/seed_workflows.py writes it."""
    from app.models.workflow import WorkflowDefinition, WorkflowTransition

    session.add(
        WorkflowDefinition(
            id="admission.approval",
            module_code="attendance_core",
            entity="admission",
            name="Admission approval",
            initial_state="draft",
            version=1,
            is_active=True,
        )
    )
    session.add_all(
        [
            WorkflowTransition(
                workflow_code="admission.approval",
                from_state="draft",
                action="submit",
                to_state="registered",
                label="Submit enquiry",
                required_capability="admission:submit",
                order=0,
            ),
            WorkflowTransition(
                workflow_code="admission.approval",
                from_state="registered",
                action="agree_fee",
                to_state="fee_selected",
                label="Agree fee structure",
                required_capability="admission:fee",
                order=1,
            ),
            WorkflowTransition(
                workflow_code="admission.approval",
                from_state="fee_selected",
                action="approve",
                to_state="approved",
                label="Approve admission",
                required_capability="admission:approve",
                is_terminal=False,
                order=2,
            ),
            WorkflowTransition(
                workflow_code="admission.approval",
                from_state="approved",
                action="enrol",
                to_state="student",
                label="Create student record",
                required_capability="admission:enrol",
                is_terminal=True,
                order=3,
            ),
        ]
    )
    await session.commit()


async def _seed_verified_documents(session, admission_id):
    """Mandatory-document gate: seed + verify every required document."""
    from datetime import UTC, datetime

    from app.models.document import StudentDocument
    from app.services.admission_service import REQUIRED_DOCUMENTS

    for _key, label in REQUIRED_DOCUMENTS:
        session.add(StudentDocument(
            admission_id=admission_id, institution_id=TENANT_ID,
            document_title=label, doc_type=label,
            verified_at=datetime.now(UTC), verified_by="u-1",
        ))
    await session.flush()


@pytest.mark.asyncio
async def test_a_student_walks_from_enquiry_to_enrolment(session):
    # The subscriber is registered by importing the module, exactly as the
    # application does at startup.
    import app.modules.admissions.subscribers  # noqa: F401
    from app.core.outbox import Outbox
    from app.modules.admissions.service import AdmissionService

    await _seed_flow(session)

    # ── Stage 0: enquiry ────────────────────────────────────────────
    enquiry = await AdmissionService.create_enquiry(
        {
            "student_name": "Asha Rao",
            "dob": "2012-04-18",
            "gender": "F",
            "guardian_name": "Meera Rao",
            "guardian_relation": "mother",
            "guardian_phone": "9876543210",
            "guardian_email": "meera@example.com",
            "previous_school": "Sunrise Primary",
            "previous_class": "5",
            "previous_percentage": 88.5,
            "source": "walk_in",
        },
        created_by="u-1",
        session=session,
    )
    assert enquiry["state"] == "draft"
    assert enquiry["application_no"].startswith("APP")
    assert enquiry["application_no"].endswith("000001")

    # ── Stage 1: submit ─────────────────────────────────────────────
    submitted = await AdmissionService.act(
        enquiry["id"],
        "submit",
        actor_id="u-1",
        actor_capabilities=CAPS,
        session=session,
    )
    assert submitted["state"] == "registered"

    # ── Stage 2: fee agreement ──────────────────────────────────────
    agreed = await AdmissionService.act(
        enquiry["id"],
        "agree_fee",
        actor_id="u-1",
        actor_capabilities=CAPS,
        fee_structure_id="fee_structure_1",
        session=session,
    )
    assert agreed["state"] == "fee_selected"
    assert agreed["fee_structure_id"] == "fee_structure_1"

    # ── Stage 2: approval ───────────────────────────────────────────
    await _seed_verified_documents(session, enquiry["id"])
    approved = await AdmissionService.act(
        enquiry["id"],
        "approve",
        actor_id="u-2",
        actor_capabilities=CAPS,
        comment="verified",
        session=session,
    )
    assert approved["state"] == "approved"

    # ── Stage 3: enrolment ──────────────────────────────────────────
    # A denied enrol capability must abort BEFORE any side effect: no user,
    # no student, no event, and the workflow stays in "approved".
    from app.core.workflow import CapabilityDeniedError

    await _seed_verified_documents(session, enquiry["id"])
    with pytest.raises(CapabilityDeniedError):
        await AdmissionService.enrol(
            enquiry["id"],
            roll_number="26-001",
            academic_year="2026-27",
            actor_id="u-1",
            actor_capabilities=[],
            session=session,
        )
    assert await session.get(User, "26-001@test-school.edu") is None

    enrolled = await AdmissionService.enrol(
        enquiry["id"],
        roll_number="26-001",
        academic_year="2026-27",
        actor_id="u-1",
        actor_capabilities=CAPS,
        session=session,
    )
    assert enrolled["admission_no"].startswith("ADM")
    assert enrolled["roll_number"] == "26-001"
    # The student id is derived from the institution's own domain, so two
    # schools can both have a "26-001".
    assert enrolled["student_id"] == "26-001@test-school.edu"

    # The student account exists and belongs to this tenant.
    student = await session.get(User, "26-001@test-school.edu")
    assert student is not None
    assert student.name == "Asha Rao"
    assert student.role == "student"
    assert student.institution_id == TENANT_ID

    # The onboarding checklists were opened by the subscriber, not by the
    # enrolment code.
    from app.services.checklist_service import ChecklistService

    instances = await ChecklistService.list_for_subject(
        session, subject_type="admission", subject_id=enquiry["id"]
    )
    assert len(instances) == 2
    families = {i["family"] for i in instances}
    assert families == {"issue", "collect"}


@pytest.mark.asyncio
async def test_the_admission_event_is_recorded_and_deduplicated(session):
    from sqlalchemy import select

    import app.modules.admissions.subscribers  # noqa: F401
    from app.core.outbox import Outbox
    from app.models.domain_event import DomainEventRecord
    from app.modules.admissions.service import AdmissionService

    await _seed_flow(session)
    enquiry = await AdmissionService.create_enquiry(
        {"student_name": "Bala"}, created_by="u-1", session=session
    )
    await _seed_verified_documents(session, enquiry["id"])
    for action, caps in (
        ("submit", CAPS),
        ("agree_fee", CAPS),
        ("approve", CAPS),
    ):
        await AdmissionService.act(
            enquiry["id"],
            action,
            actor_id="u-1",
            actor_capabilities=caps,
            fee_structure_id="fs1" if action == "agree_fee" else None,
            session=session,
        )
    await AdmissionService.enrol(
        enquiry["id"], roll_number="26-002", academic_year="2026-27", actor_capabilities=CAPS, session=session
    )

    events = (await session.execute(select(DomainEventRecord))).scalars().all()
    committed = [e for e in events if e.event_type == "admission.committed"]
    assert len(committed) == 1
    assert committed[0].payload["student_name"] == "Bala"
    assert committed[0].dedupe_key == f"admission.committed:{enquiry['id']}"


@pytest.mark.asyncio
async def test_an_unapproved_admission_cannot_be_enrolled(session):
    from app.modules.admissions.service import AdmissionService, AdmissionStateError

    await _seed_flow(session)
    enquiry = await AdmissionService.create_enquiry(
        {"student_name": "Chan"}, created_by="u-1", session=session
    )
    with pytest.raises(AdmissionStateError):
        await AdmissionService.enrol(
            enquiry["id"], roll_number="26-003", academic_year="2026-27", actor_capabilities=CAPS, session=session
        )


@pytest.mark.asyncio
async def test_agreeing_a_fee_needs_a_fee_structure(session):
    from app.modules.admissions.service import AdmissionError, AdmissionService

    await _seed_flow(session)
    enquiry = await AdmissionService.create_enquiry(
        {"student_name": "Deepa"}, created_by="u-1", session=session
    )
    await AdmissionService.act(
        enquiry["id"], "submit", actor_id="u-1", actor_capabilities=CAPS, session=session
    )
    with pytest.raises(AdmissionError):
        await AdmissionService.act(
            enquiry["id"],
            "agree_fee",
            actor_id="u-1",
            actor_capabilities=CAPS,
            session=session,
        )


@pytest.mark.asyncio
async def test_enrolment_refuses_an_unconfigured_academic_year(session):
    """A5: academic_year is not caller-controlled truth.

    The institution has only 2026-27 in its terms. A different year must be
    refused before any student or enrolment row is created.
    """
    from app.modules.admissions.service import AdmissionError, AdmissionService

    await _seed_flow(session)
    enquiry = await AdmissionService.create_enquiry(
        {"student_name": "Farah"}, created_by="u-1", session=session
    )
    await _seed_verified_documents(session, enquiry["id"])
    for action in ("submit", "agree_fee", "approve"):
        await AdmissionService.act(
            enquiry["id"],
            action,
            actor_id="u-1",
            actor_capabilities=CAPS,
            fee_structure_id="fs1" if action == "agree_fee" else None,
            session=session,
        )
    with pytest.raises(AdmissionError, match="not configured"):
        await AdmissionService.enrol(
            enquiry["id"], roll_number="26-004", academic_year="2030-31", actor_capabilities=CAPS, session=session
        )


@pytest.mark.asyncio
async def test_enrolment_refuses_a_malformed_academic_year(session):
    from app.modules.admissions.service import AdmissionError, AdmissionService

    await _seed_flow(session)
    enquiry = await AdmissionService.create_enquiry(
        {"student_name": "Gita"}, created_by="u-1", session=session
    )
    await _seed_verified_documents(session, enquiry["id"])
    for action in ("submit", "agree_fee", "approve"):
        await AdmissionService.act(
            enquiry["id"],
            action,
            actor_id="u-1",
            actor_capabilities=CAPS,
            fee_structure_id="fs1" if action == "agree_fee" else None,
            session=session,
        )
    with pytest.raises(AdmissionError, match="YYYY-YY"):
        await AdmissionService.enrol(
            enquiry["id"], roll_number="26-005", academic_year="2026", actor_capabilities=CAPS, session=session
        )


@pytest.mark.asyncio
async def test_an_actor_without_the_capability_cannot_approve(session):
    from app.core.workflow import CapabilityDeniedError
    from app.modules.admissions.service import AdmissionService

    await _seed_flow(session)
    enquiry = await AdmissionService.create_enquiry(
        {"student_name": "Eshan"}, created_by="u-1", session=session
    )
    await AdmissionService.act(
        enquiry["id"], "submit", actor_id="u-1", actor_capabilities=CAPS, session=session
    )
    await AdmissionService.act(
        enquiry["id"],
        "agree_fee",
        actor_id="u-1",
        actor_capabilities=CAPS,
        fee_structure_id="fs1",
        session=session,
    )
    await _seed_verified_documents(session, enquiry["id"])
    with pytest.raises(CapabilityDeniedError):
        await AdmissionService.act(
            enquiry["id"],
            "approve",
            actor_id="intern",
            actor_capabilities=["admission:submit"],
            session=session,
        )
