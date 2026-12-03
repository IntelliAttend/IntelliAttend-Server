"""Academics, bulk promotion, webhook retries and the onboarding gate.

What these pin:

  * a report card totals the subjects, applies the tenant's grade scale, and
    says whether the student passed;
  * a transcript is every mark the student ever earned;
  * a bulk promotion gives every student their *own* promotion, so the office
    can still stop one of them;
  * a failed webhook is retried with a backoff;
  * the onboarding gate is the exit check a second campus must pass.
"""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.models.base import Base

TENANT_ID = "tenant_a"
STUDENT_ID = "student@tenant_a.edu"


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


async def _exam(session: AsyncSession, marks: dict[str, float]) -> str:
    """An exam cycle with two subjects and the given marks per subject."""
    from app.core.tenancy.repository import stamp_instance
    from app.models.exam import (
        ExamCycle,
        ExamMark,
        ExamRegistration,
        ExamSubject,
        ExamType,
    )
    from app.models.student_profile import StudentProfile
    from app.models.user import User

    exam_type = ExamType(code="final", name="Final", weight=1.0, is_active=True)
    stamp_instance(exam_type)
    session.add(exam_type)
    await session.flush()

    cycle = ExamCycle(
        exam_type_id=exam_type.id,
        name="Final 2026-27",
        section_id="sec-a",
        programme_id="p1",
        academic_year="2026-27",
        status="conducted",
        passing_percentage=None,
    )
    stamp_instance(cycle)
    session.add(cycle)
    await session.flush()

    maths = ExamSubject(
        exam_cycle_id=cycle.id, subject_code="MATH", name="Mathematics", max_marks=100
    )
    english = ExamSubject(
        exam_cycle_id=cycle.id, subject_code="ENG", name="English", max_marks=100
    )
    for subject in (maths, english):
        stamp_instance(subject)
        session.add(subject)
    await session.flush()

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
        user_id=STUDENT_ID, roll_number="26-001", section_id="sec-a", enrollment_year=2026
    )
    stamp_instance(profile)
    session.add(profile)

    registration = ExamRegistration(
        exam_cycle_id=cycle.id, student_id=STUDENT_ID, roll_number="26-001", is_absent=False
    )
    stamp_instance(registration)
    session.add(registration)
    await session.flush()

    for subject, obtained in ((maths, marks["MATH"]), (english, marks["ENG"])):
        mark = ExamMark(
            exam_cycle_id=cycle.id,
            registration_id=registration.id,
            exam_subject_id=subject.id,
            marks_obtained=obtained,
        )
        stamp_instance(mark)
        session.add(mark)
    await session.commit()
    return cycle.id


# ── grade scales ──────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_a_grade_scale_carries_its_bands(session):
    from app.services.academics_service import GradeScaleService

    await GradeScaleService.create_scale(
        code="class8",
        name="Class 8",
        bands=[
            {"code": "A", "name": "Distinction", "min_percentage": 75, "max_percentage": 100},
            {"code": "B", "name": "Pass", "min_percentage": 40, "max_percentage": 74.99},
            {"code": "F", "name": "Fail", "min_percentage": 0, "max_percentage": 39.99},
        ],
        passing_percentage=40.0,
        session=session,
    )
    scales = await GradeScaleService.list_scales(session)
    assert len(scales) == 1
    assert len(scales[0]["bands"]) == 3
    assert scales[0]["passing_percentage"] == 40.0


@pytest.mark.asyncio
async def test_a_band_with_min_above_max_is_refused(session):
    from app.services.academics_service import AcademicsError, GradeScaleService

    with pytest.raises(AcademicsError):
        await GradeScaleService.create_scale(
            code="broken",
            name="Broken",
            bands=[{"code": "X", "name": "X", "min_percentage": 80, "max_percentage": 20}],
            session=session,
        )


# ── report cards ──────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_a_report_card_totals_and_grades(session):
    from app.services.academics_service import GradeScaleService, ReportCardService

    await GradeScaleService.create_scale(
        code="class8",
        name="Class 8",
        bands=[
            {"code": "A", "name": "Distinction", "min_percentage": 75, "max_percentage": 100},
            {"code": "B", "name": "Pass", "min_percentage": 40, "max_percentage": 74.99},
            {"code": "F", "name": "Fail", "min_percentage": 0, "max_percentage": 39.99},
        ],
        passing_percentage=40.0,
        session=session,
    )
    cycle_id = await _exam(session, {"MATH": 80.0, "ENG": 50.0})

    card = await ReportCardService.build(
        student_id=STUDENT_ID, exam_cycle_id=cycle_id, session=session
    )
    assert card["total_obtained"] == 130.0
    assert card["total_maximum"] == 200.0
    assert card["percentage"] == 65.0
    assert card["grade"] == "B"
    assert card["is_pass"] is True
    assert len(card["subjects"]) == 2
    maths = [s for s in card["subjects"] if s["subject_code"] == "MATH"][0]
    assert maths["percentage"] == 80.0
    assert maths["grade"] == "A"


@pytest.mark.asyncio
async def test_the_pass_mark_comes_from_the_scale_not_the_code(session):
    """One school passes at 40%, another at 75% - same marks, different verdict."""
    from app.services.academics_service import GradeScaleService, ReportCardService

    await GradeScaleService.create_scale(
        code="strict",
        name="Strict",
        bands=[
            {"code": "A", "name": "Distinction", "min_percentage": 75, "max_percentage": 100},
            {"code": "F", "name": "Fail", "min_percentage": 0, "max_percentage": 74.99},
        ],
        passing_percentage=75.0,
        session=session,
    )
    cycle_id = await _exam(session, {"MATH": 60.0, "ENG": 60.0})
    card = await ReportCardService.build(
        student_id=STUDENT_ID, exam_cycle_id=cycle_id, session=session
    )
    assert card["percentage"] == 60.0
    assert card["is_pass"] is False


@pytest.mark.asyncio
async def test_a_section_gets_a_card_for_every_candidate(session):
    from app.services.academics_service import ReportCardService

    cycle_id = await _exam(session, {"MATH": 70.0, "ENG": 70.0})
    result = await ReportCardService.build_for_section(
        exam_cycle_id=cycle_id, session=session
    )
    assert result["count"] == 1
    assert result["cards"][0]["percentage"] == 70.0


# ── transcripts ───────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_a_transcript_lists_every_mark(session):
    from app.services.academics_service import TranscriptService

    await _exam(session, {"MATH": 80.0, "ENG": 50.0})
    transcript = await TranscriptService.build(student_id=STUDENT_ID, session=session)
    assert transcript["count"] == 2
    assert transcript["total_obtained"] == 130.0
    assert transcript["percentage"] == 65.0
    subjects = {e["subject_code"] for e in transcript["entries"]}
    assert subjects == {"MATH", "ENG"}


# ── bulk promotion ────────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_a_bulk_promotion_gives_each_student_their_own_promotion(session):
    from app.core.tenancy.repository import stamp_instance
    from app.models.enrollment import Enrollment
    from app.models.student_profile import StudentProfile
    from app.models.user import User
    from app.models.workflow import WorkflowDefinition, WorkflowTransition
    from app.services.progression_service import ProgressionService

    for index in (1, 2):
        sid = f"s{index}@{TENANT_ID}.edu"
        user = User(
            id=sid, institution_id=TENANT_ID, email=sid, role="student",
            name=f"Student {index}", is_active=True,
        )
        stamp_instance(user)
        session.add(user)
        profile = StudentProfile(
            user_id=sid, roll_number=f"26-00{index}", section_id="sec-a", enrollment_year=2026
        )
        stamp_instance(profile)
        session.add(profile)
        enrolment = Enrollment(
            student_id=sid, course_code="p1", section_id="sec-a",
            academic_year="2026-27", semester="1", status="active",
        )
        stamp_instance(enrolment)
        session.add(enrolment)

    session.add(
        WorkflowDefinition(
            id="student.promotion", module_code="attendance_core",
            entity="student_promotion", name="Promotion",
            initial_state="proposed", version=1, is_active=True,
        )
    )
    session.add(
        WorkflowTransition(
            workflow_code="student.promotion", from_state="proposed", action="approve",
            to_state="approved", label="Approve",
            required_capability="promotion:approve", order=0,
        )
    )
    await session.commit()

    result = await ProgressionService.bulk_promote_section(
        from_section_id="sec-a", to_section_id="sec-b", session=session
    )
    assert result["students"] == 2
    assert len(result["proposed"]) == 2
    # Each student has their own promotion, so one can still be rejected.
    ids = {p["id"] for p in result["proposed"]}
    assert len(ids) == 2


# ── webhook retries ───────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_a_failed_webhook_is_retried_with_a_backoff(session):
    from app.core.outbox_dispatcher import webhook_next_attempt_at
    from app.core.time import utc_now

    assert webhook_next_attempt_at(1) > utc_now()
    # The backoff grows, so a failing endpoint is not hammered.
    assert webhook_next_attempt_at(3) > webhook_next_attempt_at(1)


# ── the onboarding gate ───────────────────────────────────────────────
@pytest.mark.asyncio
async def test_the_onboarding_gate_runs_and_reports(session):
    """The gate must always produce a verdict, even on a bare database."""
    from scripts.onboarding_gate import OnboardingGate

    result = await OnboardingGate.run()
    assert "passed" in result
    assert "verdict" in result
    assert result["checks"]
    names = {c["name"] for c in result["checks"]}
    assert "route_manifest_coverage" in names
    assert "module_grants" in names
