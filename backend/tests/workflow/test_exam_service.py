"""Exams - the assessment stage, end to end.

What these tests pin:

  * candidates come from the roster, not a typed list;
  * seating respects room capacity and never double-books a seat;
  * the seat map is what the exam hall's board displays;
  * marks above the subject maximum are refused;
  * grades come from the tenant's scale - the pass mark is configuration;
  * the exam walks schedule -> approve -> conduct -> evaluate -> publish.
"""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.base import Base
from app.models.department import Department, Program, Room, Section
from app.models.enrollment import Enrollment
from app.models.student_profile import StudentProfile
from app.models.user import User
from app.services.exam_service import (
    ExamError,
    ExamNotFoundError,
    ExamService,
    ExamStateError,
)

TENANT_ID = "tenant_a"

CAPS = [
    "exam:view",
    "exam:manage",
    "exam:schedule",
    "exam:approve",
    "exam:conduct",
    "exam:evaluate",
    "exam:publish",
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


async def _seed_flow(session: AsyncSession) -> None:
    from app.models.workflow import WorkflowDefinition, WorkflowTransition

    session.add(
        WorkflowDefinition(
            id="exam.publication",
            module_code="examinations",
            entity="exam_cycle",
            name="Examination publication",
            initial_state="draft",
            version=1,
            is_active=True,
        )
    )
    transitions = [
        ("draft", "schedule", "scheduled", "exam:schedule", False),
        ("scheduled", "approve", "approved", "exam:approve", False),
        ("approved", "conduct", "conducted", "exam:conduct", False),
        ("conducted", "evaluate", "evaluated", "exam:evaluate", False),
        ("evaluated", "publish", "published", "exam:publish", True),
    ]
    for order, (from_state, action, to_state, capability, terminal) in enumerate(transitions):
        session.add(
            WorkflowTransition(
                workflow_code="exam.publication",
                from_state=from_state,
                action=action,
                to_state=to_state,
                label=action,
                required_capability=capability,
                is_terminal=terminal,
                order=order,
            )
        )
    await session.commit()


async def _school(session: AsyncSession) -> tuple[str, str]:
    """A programme, a section, a room and three enrolled students."""
    from app.core.tenancy.repository import stamp_instance

    department = Department(id="d1", name="Junior School", code="JS")
    program = Program(id="p1", name="Class 8", code="C8", department_id="d1")
    section = Section(
        id="s1",
        program_id="p1",
        name="8A",
        academic_year="2026-27",
        semester="1",
    )
    room = Room(id="r1", room_number="101", capacity=3, status="active")
    for row in (department, program, section, room):
        stamp_instance(row)
        session.add(row)
    await session.flush()

    for i in range(1, 4):
        student_id = f"stu{i}@test-school.edu"
        user = User(
            id=student_id,
            institution_id=TENANT_ID,
            email=student_id,
            role="student",
            name=f"Student {i}",
            is_active=True,
        )
        stamp_instance(user)
        session.add(user)
        profile = StudentProfile(
            user_id=student_id,
            roll_number=f"26-00{i}",
            section_id="s1",
            program_id="p1",
        )
        stamp_instance(profile)
        session.add(profile)
        enrollment = Enrollment(
            student_id=student_id,
            course_code="p1",
            section_id="s1",
            academic_year="2026-27",
            semester="1",
            status="active",
        )
        stamp_instance(enrollment)
        session.add(enrollment)
    await session.commit()
    return "s1", "r1"


async def _exam(session: AsyncSession) -> tuple[str, str]:
    """A cycle with one subject and a grade scale."""
    await ExamService.create_exam_type(code="final", name="Final exam", session=session)
    await ExamService.create_grade_scale(
        code="default",
        name="Default scale",
        bands=[
            {"code": "A", "name": "Distinction", "min_percentage": 75, "max_percentage": 100},
            {"code": "B", "name": "Pass", "min_percentage": 40, "max_percentage": 74.99},
            {"code": "F", "name": "Fail", "min_percentage": 0, "max_percentage": 39.99},
        ],
        passing_percentage=40.0,
        session=session,
    )
    cycle = await ExamService.create_cycle(
        exam_type_code="final",
        name="Final 2026-27",
        section_id="s1",
        programme_id="p1",
        academic_year="2026-27",
        session=session,
    )
    subject = await ExamService.add_subject(
        exam_cycle_id=cycle["id"],
        subject_code="MATH",
        name="Mathematics",
        max_marks=100,
        session=session,
    )
    return cycle["id"], subject["id"]


@pytest.mark.asyncio
async def test_candidates_come_from_the_roster(session):
    await _seed_flow(session)
    await _school(session)
    cycle_id, _ = await _exam(session)

    result = await ExamService.register_from_roster(exam_cycle_id=cycle_id, session=session)
    assert result["registered"] == 3

    detail = await ExamService.get_cycle(session, cycle_id)
    assert detail["candidates"] == 3


@pytest.mark.asyncio
async def test_registering_twice_does_not_duplicate(session):
    await _seed_flow(session)
    await _school(session)
    cycle_id, _ = await _exam(session)

    await ExamService.register_from_roster(exam_cycle_id=cycle_id, session=session)
    again = await ExamService.register_from_roster(exam_cycle_id=cycle_id, session=session)
    assert again["registered"] == 0


@pytest.mark.asyncio
async def test_seating_respects_room_capacity(session):
    await _seed_flow(session)
    await _school(session)
    cycle_id, _ = await _exam(session)
    await ExamService.register_from_roster(exam_cycle_id=cycle_id, session=session)

    # A small room that cannot hold the whole section.
    from app.core.tenancy.repository import stamp_instance
    from app.models.department import Room as _Room

    small = _Room(id="r-small", room_number="999", capacity=1, status="active")
    stamp_instance(small)
    session.add(small)
    await session.flush()

    with pytest.raises(ExamError) as exc:
        await ExamService.allocate_seating(
            exam_cycle_id=cycle_id, room_ids=["r-small"], session=session
        )
    assert "seat" in str(exc.value)


@pytest.mark.asyncio
async def test_seating_allocates_seats_and_publishes_the_seat_map(session):
    await _seed_flow(session)
    await _school(session)
    cycle_id, _ = await _exam(session)
    await ExamService.register_from_roster(exam_cycle_id=cycle_id, session=session)

    result = await ExamService.allocate_seating(
        exam_cycle_id=cycle_id, room_ids=["r1"], session=session
    )
    assert result["seated"] == 3

    seat_map = await ExamService.seat_map(session, cycle_id, "r1")
    assert len(seat_map["seats"]) == 3
    seat_numbers = [s["seat_number"] for s in seat_map["seats"]]
    assert seat_numbers == ["001", "002", "003"]
    assert all(s["student_id"] for s in seat_map["seats"])


@pytest.mark.asyncio
async def test_the_seat_map_event_is_published(session):
    from sqlalchemy import select

    from app.models.domain_event import DomainEventRecord

    await _seed_flow(session)
    await _school(session)
    cycle_id, _ = await _exam(session)
    await ExamService.register_from_roster(exam_cycle_id=cycle_id, session=session)
    await ExamService.allocate_seating(
        exam_cycle_id=cycle_id, room_ids=["r1"], session=session
    )

    events = (await session.execute(select(DomainEventRecord))).scalars().all()
    seating = [e for e in events if e.event_type == "exam.seating_allocated"]
    assert len(seating) == 1
    assert len(seating[0].payload["allocations"]) == 3


@pytest.mark.asyncio
async def test_marks_above_the_maximum_are_refused(session):
    await _seed_flow(session)
    await _school(session)
    cycle_id, subject_id = await _exam(session)
    await ExamService.register_from_roster(exam_cycle_id=cycle_id, session=session)

    registrations = await ExamService.get_cycle(session, cycle_id)
    assert registrations["candidates"] == 3

    from app.core.tenancy.repository import scope_select
    from app.models.exam import ExamRegistration

    reg = (
        await session.execute(
            scope_select(
                select(ExamRegistration).where(
                    ExamRegistration.exam_cycle_id == cycle_id
                ),
                ExamRegistration,
            )
        )
    ).scalars().first()

    with pytest.raises(ExamError):
        await ExamService.enter_marks(
            exam_cycle_id=cycle_id,
            marks=[
                {
                    "registration_id": reg.id,
                    "exam_subject_id": subject_id,
                    "marks_obtained": 120,
                }
            ],
            session=session,
        )


@pytest.mark.asyncio
async def test_negative_marks_are_refused(session):
    """API-013: a negative mark must never be persisted."""
    from app.core.tenancy.repository import scope_select
    from app.models.exam import ExamRegistration

    await _seed_flow(session)
    await _school(session)
    cycle_id, subject_id = await _exam(session)
    await ExamService.register_from_roster(exam_cycle_id=cycle_id, session=session)
    reg = (
        await session.execute(
            scope_select(
                select(ExamRegistration).where(
                    ExamRegistration.exam_cycle_id == cycle_id
                ),
                ExamRegistration,
            )
        )
    ).scalars().first()

    with pytest.raises(ExamError, match="negative"):
        await ExamService.enter_marks(
            exam_cycle_id=cycle_id,
            marks=[
                {
                    "registration_id": reg.id,
                    "exam_subject_id": subject_id,
                    "marks_obtained": -5,
                }
            ],
            session=session,
        )


@pytest.mark.asyncio
async def test_registration_from_another_cycle_is_refused(session):
    """API-013: a fabricated registration cannot create an orphan mark."""
    await _seed_flow(session)
    await _school(session)
    cycle_id, subject_id = await _exam(session)
    await ExamService.register_from_roster(exam_cycle_id=cycle_id, session=session)

    with pytest.raises(ExamNotFoundError, match="not in this cycle"):
        await ExamService.enter_marks(
            exam_cycle_id=cycle_id,
            marks=[
                {
                    "registration_id": "fabricated-registration",
                    "exam_subject_id": subject_id,
                    "marks_obtained": 10,
                }
            ],
            session=session,
        )


@pytest.mark.asyncio
async def test_grading_uses_the_tenants_scale(session):
    await _seed_flow(session)
    await _school(session)
    cycle_id, subject_id = await _exam(session)
    await ExamService.register_from_roster(exam_cycle_id=cycle_id, session=session)

    from app.core.tenancy.repository import scope_select
    from app.models.exam import ExamRegistration

    regs = list(
        (
            await session.execute(
                scope_select(
                    select(ExamRegistration).where(
                        ExamRegistration.exam_cycle_id == cycle_id
                    ),
                    ExamRegistration,
                )
            )
        )
        .scalars()
        .all()
    )

    # One candidate scores 80 (distinction), one 50 (pass), one 20 (fail).
    scores = {"26-001": 80.0, "26-002": 50.0, "26-003": 20.0}
    await ExamService.enter_marks(
        exam_cycle_id=cycle_id,
        marks=[
            {
                "registration_id": r.id,
                "exam_subject_id": subject_id,
                "marks_obtained": scores[r.roll_number],
            }
            for r in regs
        ],
        session=session,
    )

    result = await ExamService.evaluate(exam_cycle_id=cycle_id, session=session)
    assert result["passing_percentage"] == 40.0
    assert result["passed"] == 2
    assert result["failed"] == 1

    by_roll = {r["roll_number"]: r for r in result["results"]}
    assert by_roll["26-001"]["grade"] == "A"
    assert by_roll["26-001"]["is_pass"] is True
    assert by_roll["26-002"]["grade"] == "B"
    assert by_roll["26-003"]["grade"] == "F"
    assert by_roll["26-003"]["is_pass"] is False


@pytest.mark.asyncio
async def test_the_pass_mark_is_the_tenants_not_a_constant(session):
    """A school that passes at 50% gets different results from one at 40%."""
    await _seed_flow(session)
    await _school(session)
    cycle_id, subject_id = await _exam(session)
    await ExamService.register_from_roster(exam_cycle_id=cycle_id, session=session)

    from app.core.tenancy.repository import scope_select
    from app.models.exam import ExamRegistration

    regs = list(
        (
            await session.execute(
                scope_select(
                    select(ExamRegistration).where(
                        ExamRegistration.exam_cycle_id == cycle_id
                    ),
                    ExamRegistration,
                )
            )
        )
        .scalars()
        .all()
    )
    await ExamService.enter_marks(
        exam_cycle_id=cycle_id,
        marks=[
            {
                "registration_id": r.id,
                "exam_subject_id": subject_id,
                "marks_obtained": 45.0,
            }
            for r in regs
        ],
        session=session,
    )

    # Override the scale's pass mark on this cycle.
    result = await ExamService.evaluate(exam_cycle_id=cycle_id, session=session)
    assert result["passed"] == 3  # 45% passes at 40

    from app.core.tenancy.repository import scope_select as _scope
    from app.models.exam import ExamCycle

    cycle = (
        await session.execute(
            _scope(select(ExamCycle).where(ExamCycle.id == cycle_id), ExamCycle)
        )
    ).scalar_one_or_none()
    cycle.passing_percentage = 50.0
    await session.flush()

    result = await ExamService.evaluate(exam_cycle_id=cycle_id, session=session)
    assert result["passed"] == 0  # 45% fails at 50
    assert result["passing_percentage"] == 50.0


@pytest.mark.asyncio
async def test_the_exam_walks_the_workflow(session):
    await _seed_flow(session)
    await _school(session)
    cycle_id, _ = await _exam(session)

    for action, expected in (
        ("schedule", "scheduled"),
        ("approve", "approved"),
        ("conduct", "conducted"),
        ("evaluate", "evaluated"),
        ("publish", "published"),
    ):
        step = await ExamService.act(
            cycle_id, action, actor_id="u-1", actor_capabilities=CAPS, session=session
        )
        assert step["state"] == expected


@pytest.mark.asyncio
async def test_publishing_publishes_an_event(session):
    from sqlalchemy import select

    from app.models.domain_event import DomainEventRecord

    await _seed_flow(session)
    await _school(session)
    cycle_id, _ = await _exam(session)
    for action in ("schedule", "approve", "conduct", "evaluate", "publish"):
        await ExamService.act(
            cycle_id, action, actor_id="u-1", actor_capabilities=CAPS, session=session
        )

    events = (await session.execute(select(DomainEventRecord))).scalars().all()
    published = [e for e in events if e.event_type == "exam.results_published"]
    assert len(published) == 1


@pytest.mark.asyncio
async def test_a_cycle_without_a_grade_scale_cannot_be_graded(session):
    await _seed_flow(session)
    await _school(session)
    await ExamService.create_exam_type(code="final", name="Final", session=session)
    cycle = await ExamService.create_cycle(
        exam_type_code="final", name="Final 2026-27", section_id="s1", session=session
    )
    with pytest.raises(ExamStateError):
        await ExamService.evaluate(exam_cycle_id=cycle["id"], session=session)
