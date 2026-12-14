"""The admission -> fee cascade, end to end.

This is the test that proves the spine works as one system rather than a
collection of modules.

SKOOL4U applies the fee template to a new student from three separate
completion handlers inside the admission page - one per save button - so a
fourth way of admitting a student would silently skip the fee.

Here the enrolment publishes exactly one event, and a subscriber applies the
fee structure. So every path into enrolment produces the same fee
agreement, and the enrolment code itself never mentions fees.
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
    "fee:manage",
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

    outbox_module._HANDLERS.clear()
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


async def _seed(session: AsyncSession) -> None:
    """The seeded admission flow plus a fee catalogue and structure."""
    from app.models.workflow import WorkflowDefinition, WorkflowTransition
    from app.services.fee_service import FeeService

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

    await FeeService.create_firm(code="TUI", name="Tuition", session=session)
    await FeeService.create_head(
        firm_code="TUI", code="term1", name="Term 1 tuition", session=session
    )
    await FeeService.create_structure(
        code="2026-27-standard",
        name="Standard 2026-27",
        lines=[{"head_code": "term1", "amount": 30000.0}],
        academic_year="2026-27",
        session=session,
    )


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


async def _admit_and_enrol(session: AsyncSession, name: str, roll: str) -> str:
    """Walk one student all the way to an enrolled student."""
    from app.modules.admissions.service import AdmissionService

    enquiry = await AdmissionService.create_enquiry(
        {"student_name": name, "guardian_phone": "9876543210"},
        created_by="u-1",
        session=session,
    )
    await AdmissionService.act(
        enquiry["id"], "submit", actor_id="u-1", actor_capabilities=CAPS, session=session
    )
    await AdmissionService.act(
        enquiry["id"],
        "agree_fee",
        actor_id="u-1",
        actor_capabilities=CAPS,
        fee_structure_id="2026-27-standard",
        session=session,
    )
    await _seed_verified_documents(session, enquiry["id"])
    await AdmissionService.act(
        enquiry["id"], "approve", actor_id="u-2", actor_capabilities=CAPS, session=session
    )
    await AdmissionService.enrol(
        enquiry["id"],
        roll_number=roll,
        academic_year="2026-27",
        actor_id="u-1",
        actor_capabilities=CAPS,
        session=session,
    )
    return enquiry["id"]


@pytest.mark.asyncio
async def test_enrolling_a_student_creates_the_fee_agreement(session):
    """The cascade: enrolment -> event -> subscriber -> fee agreement."""
    from app.modules.admissions import subscribers as admission_subscribers
    from app.modules.fees import subscribers as fee_subscribers
    from app.services.fee_service import FeeService

    admission_subscribers.register()
    fee_subscribers.register()
    await _seed(session)

    await _admit_and_enrol(session, "Asha Rao", "26-001")

    student_id = "26-001@test-school.edu"
    ledger = await FeeService.ledger(session, student_id)
    assert ledger["totals"]["agreed"] == 30000.0
    assert ledger["totals"]["due"] == 30000.0
    assert ledger["agreements"], "the student should have a fee agreement"


@pytest.mark.asyncio
async def test_the_enrolment_code_never_mentions_fees(session):
    """The separation that makes the cascade work.

    The admission service must not import the fee service. If it does, the
    coupling is back and a second admission path would have to be patched.
    """
    from pathlib import Path

    src = Path(__file__).resolve().parents[2] / "app" / "modules" / "admissions" / "service.py"
    text = src.read_text(encoding="utf-8")
    assert "fee_service" not in text, "the admission service must not call the fee service"
    assert "FeeService" not in text, "the admission service must not call the fee service"


@pytest.mark.asyncio
async def test_the_cascade_is_idempotent(session):
    """A replayed event must not create a second agreement."""
    from sqlalchemy import select

    from app.models.fee import FeeAgreement
    from app.modules.admissions import subscribers as admission_subscribers
    from app.modules.fees import subscribers as fee_subscribers
    from app.services.fee_service import FeeService

    admission_subscribers.register()
    fee_subscribers.register()
    await _seed(session)
    await _admit_and_enrol(session, "Bala", "26-002")

    student_id = "26-002@test-school.edu"

    # Deliver the same event again, as a crashed dispatcher would.
    from app.core.outbox import Outbox

    await Outbox.publish_and_dispatch(
        session,
        event_type="admission.committed",
        aggregate_type="admission",
        aggregate_id="admission-1",
        payload={
            "admission_id": "admission-1",
            "student_id": student_id,
            "student_name": "Bala",
            "fee_structure_id": "2026-27-standard",
        },
        dedupe_key="admission.committed:admission-1-replay",
    )

    agreements = (
        await session.execute(
            select(FeeAgreement).where(FeeAgreement.student_id == student_id)
        )
    ).scalars().all()
    assert len(agreements) == 1

    ledger = await FeeService.ledger(session, student_id)
    assert ledger["totals"]["agreed"] == 30000.0


@pytest.mark.asyncio
async def test_a_student_whose_structure_vanished_still_enrols(session):
    """A missing fee structure must not break the enrolment.

    The structure was agreed when the admission was approved, and has since
    been deleted. The student still enrols; they simply have no agreement.
    """
    from sqlalchemy import select

    from app.models.fee import FeeAgreement
    from app.modules.admissions import subscribers as admission_subscribers
    from app.modules.fees import subscribers as fee_subscribers
    from app.services.fee_service import FeeService

    admission_subscribers.register()
    fee_subscribers.register()
    await _seed(session)

    # Agree a fee structure that does not exist - deleted after the fact.
    from app.modules.admissions.service import AdmissionService

    enquiry = await AdmissionService.create_enquiry(
        {"student_name": "Chan"}, created_by="u-1", session=session
    )
    await AdmissionService.act(
        enquiry["id"], "submit", actor_id="u-1", actor_capabilities=CAPS, session=session
    )
    await AdmissionService.act(
        enquiry["id"],
        "agree_fee",
        actor_id="u-1",
        actor_capabilities=CAPS,
        fee_structure_id="deleted-structure",
        session=session,
    )
    await _seed_verified_documents(session, enquiry["id"])
    await AdmissionService.act(
        enquiry["id"],
        "approve",
        actor_id="u-2",
        actor_capabilities=CAPS,
        session=session,
    )
    await AdmissionService.enrol(
        enquiry["id"], roll_number="26-003", academic_year="2026-27", actor_capabilities=CAPS, session=session
    )

    agreements = (
        await session.execute(
            select(FeeAgreement).where(
                FeeAgreement.student_id == "26-003@test-school.edu"
            )
        )
    ).scalars().all()
    assert agreements == []
    ledger = await FeeService.ledger(session, "26-003@test-school.edu")
    assert ledger["totals"]["due"] == 0.0


@pytest.mark.asyncio
async def test_the_student_account_is_tenant_scoped(session):
    """The student login id is derived from the tenant, never a hard-coded domain."""
    from app.modules.admissions import subscribers as admission_subscribers
    from app.modules.fees import subscribers as fee_subscribers

    admission_subscribers.register()
    fee_subscribers.register()
    await _seed(session)
    await _admit_and_enrol(session, "Deepa", "26-004")

    student = await session.get(User, "26-004@test-school.edu")
    assert student is not None
    assert student.institution_id == TENANT_ID
    assert student.role == "student"
    # The domain comes from the tenant's own institution row, so no school
    # is baked into the identity.
    assert student.id.endswith("@test-school.edu")
    assert "mrcet" not in student.id


@pytest.mark.asyncio
async def test_subscriber_allows_same_student_new_year_agreement(session):
    from app.models.academic_term import AcademicTerm
    from app.modules.admissions import subscribers as admission_subscribers
    from app.modules.fees import subscribers as fee_subscribers
    from app.services.fee_service import FeeService

    admission_subscribers.register()
    fee_subscribers.register()
    await _seed(session)
    session.add(AcademicTerm(status="active", id="term-2027-28", institution_id=TENANT_ID, code="2027-28-I", name="2027-28 I-Sem", academic_year="2027-28", semester="I-Sem", term_scheme="semester", term_no=1, source="confirmed"))
    await FeeService.create_structure(code="2027-28-standard", name="Standard 2027-28", lines=[{"head_code": "term1", "amount": 35000.0}], academic_year="2027-28", session=session)
    await session.commit()

    await _admit_and_enrol(session, "Asha Rao", "26-001")
    # simulate next-year admission committed event for same student id context
    from app.core.outbox import Outbox
    await Outbox.publish_and_dispatch(
        session,
        event_type="admission.committed",
        aggregate_type="admission",
        aggregate_id="admission-next-year",
        payload={
            "admission_id": "admission-next-year",
            "student_id": "26-001@test-school.edu",
            "student_name": "Asha Rao",
            "fee_structure_id": "2027-28-standard",
            "institution_id": TENANT_ID,
        },
        dedupe_key="admission.committed:admission-next-year",
    )
    # publish_and_dispatch(limit=1) may drain an older pending event first; drain remaining.
    await Outbox._dispatch_in(session, limit=20)
    ledger_26 = await FeeService.ledger(session, "26-001@test-school.edu", academic_year="2026-27")
    ledger_27 = await FeeService.ledger(session, "26-001@test-school.edu", academic_year="2027-28")
    assert ledger_26["totals"]["agreed"] == 30000.0
    assert ledger_27["totals"]["agreed"] == 35000.0
