"""Progression - promotion, transfer and alumni, end to end.

What these tests pin:

  * a promotion is proposed, approved, then applied - the student really moves;
  * the move is applied by a subscriber reacting to one event, so every path
    (the office screen, a bulk year-end run) takes the same code;
  * the old enrolments close and a new one opens;
  * a transfer moves the student sideways the same way;
  * exiting writes the alumni record;
  * a student cannot have two open promotions.
"""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.outbox import Outbox
from app.models.base import Base

TENANT_ID = "tenant_a"
STUDENT_ID = "student@tenant_a.edu"

CAPS = ["promotion:approve"]


@pytest.fixture(autouse=True)
def _tenant_context():
    from app.core.tenancy.context import (
        TenantContext,
        clear_tenant_context,
        set_tenant_context,
    )

    set_tenant_context(TenantContext(tenant_id=TENANT_ID))
    yield
    clear_tenant_context()


@pytest.fixture(autouse=True)
def _clean_registry():
    from app.core import outbox as outbox_module
    from app.modules.progression import subscribers as progression_subscribers

    outbox_module._HANDLERS.clear()
    progression_subscribers.register()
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


async def _school(session: AsyncSession) -> None:
    """A student in section A, with an active enrolment."""
    from app.core.tenancy.repository import stamp_instance
    from app.models.department import Department, Program, Section
    from app.models.enrollment import Enrollment
    from app.models.student_profile import StudentProfile
    from app.models.user import User

    department = Department(id="d1", name="Junior", code="J")
    program = Program(id="p1", name="Class 8", code="C8", department_id="d1")
    section_a = Section(
        id="sec-a", program_id="p1", name="8A", academic_year="2026-27", semester="1"
    )
    section_b = Section(
        id="sec-b", program_id="p1", name="8B", academic_year="2027-28", semester="1"
    )
    for row in (department, program, section_a, section_b):
        stamp_instance(row)
        session.add(row)

    user = User(
        id=STUDENT_ID,
        institution_id=TENANT_ID,
        email=STUDENT_ID,
        role="student",
        name="Asha Rao",
        is_active=True,
    )
    stamp_instance(user)
    session.add(user)

    profile = StudentProfile(
        user_id=STUDENT_ID,
        roll_number="26-001",
        section_id="sec-a",
        program_id="p1",
        enrollment_year=2026,
    )
    stamp_instance(profile)
    session.add(profile)

    enrolment = Enrollment(
        student_id=STUDENT_ID,
        course_code="p1",
        section_id="sec-a",
        academic_year="2026-27",
        semester="1",
        status="active",
    )
    stamp_instance(enrolment)
    session.add(enrolment)
    await session.commit()


async def _seed_flows(session: AsyncSession) -> None:
    from app.models.workflow import WorkflowDefinition, WorkflowTransition

    for code, entity, initial in (
        ("student.promotion", "student_promotion", "proposed"),
        ("student.transfer", "student_transfer", "requested"),
    ):
        session.add(
            WorkflowDefinition(
                id=code,
                module_code="attendance_core",
                entity=entity,
                name=code,
                initial_state=initial,
                version=1,
                is_active=True,
            )
        )
        session.add_all(
            [
                WorkflowTransition(
                    workflow_code=code,
                    from_state=initial,
                    action="approve",
                    to_state="approved",
                    label="Approve",
                    required_capability="promotion:approve",
                    order=0,
                ),
                WorkflowTransition(
                    workflow_code=code,
                    from_state="approved",
                    action="apply",
                    to_state=(
                        "promoted" if code == "student.promotion" else "transferred"
                    ),
                    label="Apply",
                    required_capability="promotion:approve",
                    is_terminal=True,
                    order=1,
                ),
            ]
        )
    await session.commit()


@pytest.mark.asyncio
async def test_a_promotion_moves_the_student(session):
    from app.models.enrollment import Enrollment
    from app.models.student_profile import StudentProfile
    from app.services.progression_service import ProgressionService

    await _school(session)
    await _seed_flows(session)

    promotion = await ProgressionService.request_promotion(
        student_id=STUDENT_ID,
        to_section_id="sec-b",
        to_academic_year="2027-28",
        new_roll_number="27-001",
        reason="passed",
        session=session,
    )
    assert promotion["status"] == "proposed"
    assert promotion["from_section_id"] == "sec-a"

    await ProgressionService.act(
        "promotion", promotion["id"], "approve", actor_id="u-1",
        actor_capabilities=CAPS, session=session,
    )
    result = await ProgressionService.act(
        "promotion", promotion["id"], "apply", actor_id="u-1",
        actor_capabilities=CAPS, session=session,
    )
    assert result["status"] == "promoted"

    # The student really moved.
    profile = (
        await session.execute(
            select(StudentProfile).where(StudentProfile.user_id == STUDENT_ID)
        )
    ).scalar_one()
    assert profile.section_id == "sec-b"
    assert profile.roll_number == "27-001"

    # The old enrolment closed, a new one opened.
    enrolments = list(
        (
            await session.execute(
                select(Enrollment).where(Enrollment.student_id == STUDENT_ID)
            )
        )
        .scalars()
        .all()
    )
    active = [e for e in enrolments if e.status == "active"]
    assert len(active) == 1
    assert active[0].section_id == "sec-b"


@pytest.mark.asyncio
async def test_the_move_is_applied_by_a_subscriber_not_the_caller(session):
    """The request path publishes an event; the subscriber does the work."""
    from app.services.progression_service import ProgressionService

    await _school(session)
    await _seed_flows(session)

    promotion = await ProgressionService.request_promotion(
        student_id=STUDENT_ID, to_section_id="sec-b", session=session
    )
    await ProgressionService.act(
        "promotion", promotion["id"], "approve", actor_id="u-1",
        actor_capabilities=CAPS, session=session,
    )
    await ProgressionService.act(
        "promotion", promotion["id"], "apply", actor_id="u-1",
        actor_capabilities=CAPS, session=session,
    )

    # The event was published...
    from app.models.domain_event import DomainEventRecord

    events = (await session.execute(select(DomainEventRecord))).scalars().all()
    promoted = [e for e in events if e.event_type == "student.promoted"]
    assert len(promoted) == 1
    assert promoted[0].payload["to_section_id"] == "sec-b"


@pytest.mark.asyncio
async def test_applying_a_promotion_twice_is_harmless(session):
    from app.services.progression_service import ProgressionService

    await _school(session)
    await _seed_flows(session)

    promotion = await ProgressionService.request_promotion(
        student_id=STUDENT_ID, to_section_id="sec-b", session=session
    )
    await ProgressionService.act(
        "promotion", promotion["id"], "approve", actor_id="u-1",
        actor_capabilities=CAPS, session=session,
    )
    await ProgressionService.act(
        "promotion", promotion["id"], "apply", actor_id="u-1",
        actor_capabilities=CAPS, session=session,
    )
    again = await ProgressionService.apply_promotion(
        promotion["id"], session=session
    )
    assert again["already_applied"] is True


@pytest.mark.asyncio
async def test_a_transfer_moves_the_student_sideways(session):
    from app.models.enrollment import Enrollment
    from app.models.student_profile import StudentProfile
    from app.services.progression_service import ProgressionService

    await _school(session)
    await _seed_flows(session)

    transfer = await ProgressionService.request_transfer(
        student_id=STUDENT_ID, kind="section", to_section_id="sec-b", session=session
    )
    assert transfer["status"] == "requested"

    await ProgressionService.act(
        "transfer", transfer["id"], "approve", actor_id="u-1",
        actor_capabilities=CAPS, session=session,
    )
    result = await ProgressionService.act(
        "transfer", transfer["id"], "apply", actor_id="u-1",
        actor_capabilities=CAPS, session=session,
    )
    assert result["status"] == "transferred"

    profile = (
        await session.execute(
            select(StudentProfile).where(StudentProfile.user_id == STUDENT_ID)
        )
    ).scalar_one()
    assert profile.section_id == "sec-b"


@pytest.mark.asyncio
async def test_a_student_cannot_have_two_open_promotions(session):
    from app.services.progression_service import ProgressionService, ProgressionStateError

    await _school(session)
    await _seed_flows(session)

    await ProgressionService.request_promotion(
        student_id=STUDENT_ID, to_section_id="sec-b", session=session
    )
    with pytest.raises(ProgressionStateError):
        await ProgressionService.request_promotion(
            student_id=STUDENT_ID, to_section_id="sec-b", session=session
        )


@pytest.mark.asyncio
async def test_exiting_writes_the_alumni_record(session):
    """The exit stage is the last one that knows everything about a student."""
    from app.services.progression_service import ProgressionService

    await _school(session)

    record = await ProgressionService.record_alumnus(
        student_id=STUDENT_ID, left_on=None, session=session
    )
    assert record["full_name"] == "Asha Rao"

    alumni = await ProgressionService.list_alumni(session)
    assert len(alumni) == 1
    assert alumni[0]["student_id"] == STUDENT_ID
    assert alumni[0]["roll_number"] == "26-001"


@pytest.mark.asyncio
async def test_the_alumni_record_is_written_once(session):
    from app.services.progression_service import ProgressionService

    await _school(session)
    first = await ProgressionService.record_alumnus(
        student_id=STUDENT_ID, session=session
    )
    second = await ProgressionService.record_alumnus(
        student_id=STUDENT_ID, session=session
    )
    assert second["already_recorded"] is True
    assert first["id"] == second["id"]
