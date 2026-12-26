"""Schema guarantees for candidate groups and final-paper selections.

These tests pin the Phase 1 contract without touching a live database:
groups are unique per institution/examination/subject, a paper keeps a
nullable candidate link, selections reference one exact submitted version,
and only one active selection per group is allowed while superseded rows stay
as history.

The PostgreSQL-only triggers (submitted-version validation and archive
protection) are asserted in the migration guard test; their runtime behaviour
is exercised on a migrated PostgreSQL database in a later phase.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - register every model
from app.models.base import Base
from app.models.exam_management import (
    ExamFinalPaperSelection,
    Examination,
    ExamPaper,
    ExamPaperAssignment,
    ExamPaperGroup,
    ExamPaperSubmission,
    ExamPaperVersion,
    ExamTemplate,
    normalise_subject_key,
)
from app.models.institution import Institution
from app.models.user import User


@pytest.fixture
async def session():
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.execute(text("PRAGMA foreign_keys=ON"))
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        yield db
    await engine.dispose()


async def _seed(
    session,
    *,
    suffix: str = "a",
    institution_id: str = "inst1",
    subject_code: str | None = "CS201",
    subject_name: str = "Data Structures",
    with_selection: bool = True,
) -> dict:
    now = datetime.now(UTC)
    institution = Institution(
        id=institution_id,
        name=f"Test {suffix}",
        slug=f"test-{suffix}",
    )
    session.add(institution)
    await session.flush()

    faculty = User(
        id=f"u_fac_{suffix}",
        institution_id=institution_id,
        email=f"faculty-{suffix}@example.com",
        role="faculty",
        name=f"Faculty {suffix}",
    )
    selector = User(
        id=f"u_exam_{suffix}",
        institution_id=institution_id,
        email=f"exam-{suffix}@example.com",
        role="admin",
        name=f"Exam {suffix}",
    )
    session.add_all([faculty, selector])
    await session.flush()

    template = ExamTemplate(
        institution_id=institution_id,
        name=f"Default {suffix}",
        code=f"default-{suffix}",
        design_json={"header": {}},
    )
    examination = Examination(
        institution_id=institution_id,
        name=f"Mid Term {suffix}",
        academic_year="2026-27",
    )
    session.add_all([template, examination])
    await session.flush()

    group = ExamPaperGroup(
        institution_id=institution_id,
        examination_id=examination.id,
        subject_name=subject_name,
        subject_code=subject_code,
        subject_key=normalise_subject_key(subject_name, subject_code),
        template_id=template.id,
        created_by=selector.id,
    )
    session.add(group)
    await session.flush()

    paper = ExamPaper(
        institution_id=institution_id,
        examination_id=examination.id,
        template_id=template.id,
        group_id=group.id,
        title=subject_name,
        subject_name=subject_name,
        subject_code=subject_code,
    )
    session.add(paper)
    await session.flush()

    version = ExamPaperVersion(
        institution_id=institution_id,
        paper_id=paper.id,
        version_no=1,
        status="locked",
        is_current=True,
        submitted_at=now,
        locked_at=now,
    )
    session.add(version)
    await session.flush()

    assignment = ExamPaperAssignment(
        institution_id=institution_id,
        paper_id=paper.id,
        faculty_user_id=faculty.id,
        assigned_by=selector.id,
        status="completed",
        assignment_token_hash=hashlib.sha256(f"assignment-{suffix}".encode()).hexdigest(),
    )
    session.add(assignment)
    await session.flush()

    submission = ExamPaperSubmission(
        institution_id=institution_id,
        paper_id=paper.id,
        version_id=version.id,
        assignment_id=assignment.id,
        submitted_by=faculty.id,
        submission_status="locked",
        content_hash="b" * 64,
        content_snapshot={"sections": []},
        submitted_at=now,
    )
    session.add(submission)
    await session.flush()

    selection = None
    if with_selection:
        selection = ExamFinalPaperSelection(
            institution_id=institution_id,
            group_id=group.id,
            examination_id=examination.id,
            subject_name=subject_name,
            subject_code=subject_code,
            paper_id=paper.id,
            version_id=version.id,
            submission_id=submission.id,
            assignment_id=assignment.id,
            faculty_user_id=faculty.id,
            selected_by=selector.id,
            selected_at=now,
        )
        session.add(selection)
        await session.flush()

    await session.commit()
    return {
        "institution": institution,
        "faculty": faculty,
        "selector": selector,
        "template": template,
        "examination": examination,
        "group": group,
        "paper": paper,
        "version": version,
        "assignment": assignment,
        "submission": submission,
        "selection": selection,
    }


def test_subject_key_prefers_code_then_normalised_name() -> None:
    assert normalise_subject_key(" Data   Structures ", " CS201 ") == "cs201"
    assert normalise_subject_key(" Data   Structures ", "") == "data structures"
    assert normalise_subject_key("Data Structures", None) == "data structures"
    assert normalise_subject_key(None, "CS201") == "cs201"
    with pytest.raises(ValueError):
        normalise_subject_key("   ", None)


async def test_group_is_unique_per_institution_examination_subject(session) -> None:
    data = await _seed(session, with_selection=False)
    duplicate = ExamPaperGroup(
        institution_id=data["institution"].id,
        examination_id=data["examination"].id,
        subject_name="Another title",
        subject_code="cs201",
        subject_key="cs201",
        template_id=data["template"].id,
    )
    session.add(duplicate)
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()


async def test_same_subject_can_exist_in_another_institution(session) -> None:
    first = await _seed(session, suffix="a", institution_id="inst_a", with_selection=False)
    second = await _seed(session, suffix="b", institution_id="inst_b", with_selection=False)
    assert first["group"].subject_key == second["group"].subject_key == "cs201"
    assert first["group"].institution_id != second["group"].institution_id


async def test_paper_group_link_is_nullable_for_legacy_papers(session) -> None:
    data = await _seed(session, with_selection=False)
    legacy = ExamPaper(
        institution_id=data["institution"].id,
        examination_id=data["examination"].id,
        template_id=data["template"].id,
        title="Legacy paper",
        subject_name="Legacy",
        group_id=None,
    )
    session.add(legacy)
    await session.commit()
    assert legacy.group_id is None


async def test_selection_records_the_exact_immutable_references(session) -> None:
    data = await _seed(session)
    selection = data["selection"]
    assert selection.paper_id == data["paper"].id
    assert selection.version_id == data["version"].id
    assert selection.submission_id == data["submission"].id
    assert selection.assignment_id == data["assignment"].id
    assert selection.faculty_user_id == data["faculty"].id
    assert selection.selected_by == data["selector"].id
    assert selection.group_id == data["group"].id
    assert selection.examination_id == data["examination"].id
    assert selection.subject_name == data["paper"].subject_name
    assert selection.superseded_at is None
    assert selection.group.id == data["group"].id
    assert selection.paper.id == data["paper"].id
    assert selection.version.id == data["version"].id
    assert selection.submission.id == data["submission"].id
    assert selection.assignment.id == data["assignment"].id


async def test_only_one_active_selection_per_group(session) -> None:
    data = await _seed(session)
    duplicate = ExamFinalPaperSelection(
        institution_id=data["institution"].id,
        group_id=data["group"].id,
        examination_id=data["examination"].id,
        subject_name=data["paper"].subject_name,
        subject_code=data["paper"].subject_code,
        paper_id=data["paper"].id,
        version_id=data["version"].id,
        submission_id=data["submission"].id,
        assignment_id=data["assignment"].id,
        faculty_user_id=data["faculty"].id,
        selected_by=data["selector"].id,
        selected_at=datetime.now(UTC),
    )
    session.add(duplicate)
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()


async def test_superseded_selection_is_kept_as_history(session) -> None:
    data = await _seed(session)
    first = data["selection"]
    first.selected_at = datetime.now(UTC) - timedelta(hours=1)
    first.superseded_at = datetime.now(UTC)
    await session.flush()

    second = ExamFinalPaperSelection(
        institution_id=data["institution"].id,
        group_id=data["group"].id,
        examination_id=data["examination"].id,
        subject_name=data["paper"].subject_name,
        subject_code=data["paper"].subject_code,
        paper_id=data["paper"].id,
        version_id=data["version"].id,
        submission_id=data["submission"].id,
        assignment_id=data["assignment"].id,
        faculty_user_id=data["faculty"].id,
        selected_by=data["selector"].id,
        selected_at=datetime.now(UTC),
    )
    session.add(second)
    await session.commit()

    total = (
        await session.execute(
            select(func.count()).select_from(ExamFinalPaperSelection)
        )
    ).scalar_one()
    active = (
        await session.execute(
            select(func.count())
            .select_from(ExamFinalPaperSelection)
            .where(ExamFinalPaperSelection.superseded_at.is_(None))
        )
    ).scalar_one()
    assert total == 2
    assert active == 1


async def test_cross_paper_version_reference_is_rejected(session) -> None:
    data = await _seed(session)
    other_paper = ExamPaper(
        institution_id=data["institution"].id,
        examination_id=data["examination"].id,
        template_id=data["template"].id,
        group_id=data["group"].id,
        title="Other candidate",
        subject_name=data["paper"].subject_name,
    )
    session.add(other_paper)
    await session.flush()
    other_version = ExamPaperVersion(
        institution_id=data["institution"].id,
        paper_id=other_paper.id,
        version_no=1,
        status="locked",
        is_current=True,
    )
    session.add(other_version)
    await session.flush()

    data["selection"].version_id = other_version.id
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()


async def test_selection_rejects_group_examination_mismatch(session) -> None:
    data = await _seed(session)
    other_examination = Examination(
        institution_id=data["institution"].id,
        name="Other examination",
        academic_year="2026-27",
    )
    session.add(other_examination)
    await session.flush()

    data["selection"].examination_id = other_examination.id
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()


async def test_cross_assignment_faculty_reference_is_rejected(session) -> None:
    data = await _seed(session)
    second_faculty = User(
        id="u_fac_second",
        institution_id=data["institution"].id,
        email="faculty-second@example.com",
        role="faculty",
        name="Second Faculty",
    )
    session.add(second_faculty)
    await session.flush()
    other_assignment = ExamPaperAssignment(
        institution_id=data["institution"].id,
        paper_id=data["paper"].id,
        faculty_user_id=second_faculty.id,
        status="accepted",
        assignment_token_hash="c" * 64,
    )
    session.add(other_assignment)
    await session.flush()

    data["selection"].assignment_id = other_assignment.id
    data["selection"].faculty_user_id = second_faculty.id
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()


async def test_paper_cannot_join_group_from_another_institution(session) -> None:
    """``group_id`` is tenant-scoped: a cross-tenant group is rejected."""

    first = await _seed(session, suffix="a", institution_id="inst_a", with_selection=False)
    second = await _seed(session, suffix="b", institution_id="inst_b", with_selection=False)

    intruder = ExamPaper(
        institution_id=first["institution"].id,
        examination_id=first["examination"].id,
        template_id=first["template"].id,
        group_id=second["group"].id,
        title="Cross-tenant candidate",
        subject_name=first["paper"].subject_name,
    )
    session.add(intruder)
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()


async def test_selection_cannot_reference_group_from_another_institution(session) -> None:
    """The selection's institution must match its group's institution."""

    first = await _seed(session, suffix="a", institution_id="inst_a")
    second = await _seed(session, suffix="b", institution_id="inst_b", with_selection=False)

    first["selection"].group_id = second["group"].id
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()


async def test_selection_cannot_reference_paper_from_another_institution(session) -> None:
    first = await _seed(session, suffix="a", institution_id="inst_a")
    second = await _seed(session, suffix="b", institution_id="inst_b", with_selection=False)

    first["selection"].paper_id = second["paper"].id
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()


async def test_selection_cannot_reference_submission_from_another_paper(session) -> None:
    data = await _seed(session)
    other_paper = ExamPaper(
        institution_id=data["institution"].id,
        examination_id=data["examination"].id,
        template_id=data["template"].id,
        group_id=data["group"].id,
        title="Other candidate",
        subject_name=data["paper"].subject_name,
    )
    session.add(other_paper)
    await session.flush()
    other_version = ExamPaperVersion(
        institution_id=data["institution"].id,
        paper_id=other_paper.id,
        version_no=1,
        status="locked",
        is_current=True,
    )
    other_assignment = ExamPaperAssignment(
        institution_id=data["institution"].id,
        paper_id=other_paper.id,
        faculty_user_id=data["faculty"].id,
        status="completed",
        assignment_token_hash="e" * 64,
    )
    session.add_all([other_version, other_assignment])
    await session.flush()
    other_submission = ExamPaperSubmission(
        institution_id=data["institution"].id,
        paper_id=other_paper.id,
        version_id=other_version.id,
        assignment_id=other_assignment.id,
        submitted_by=data["faculty"].id,
        submission_status="locked",
        content_hash="f" * 64,
        content_snapshot={"sections": []},
    )
    session.add(other_submission)
    await session.flush()

    data["selection"].submission_id = other_submission.id
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()


async def test_legacy_multiple_assignments_remain_readable(session) -> None:
    """The DB must not reject the historical JAVA/DSA shape in Phase 1."""

    data = await _seed(session, with_selection=False)
    second_faculty = User(
        id="u_fac_legacy",
        institution_id=data["institution"].id,
        email="faculty-legacy@example.com",
        role="faculty",
        name="Legacy Faculty",
    )
    session.add(second_faculty)
    await session.flush()

    session.add(
        ExamPaperAssignment(
            institution_id=data["institution"].id,
            paper_id=data["paper"].id,
            faculty_user_id=second_faculty.id,
            status="accepted",
            assignment_token_hash="d" * 64,
        )
    )
    await session.commit()

    count = (
        await session.execute(
            select(func.count())
            .select_from(ExamPaperAssignment)
            .where(ExamPaperAssignment.paper_id == data["paper"].id)
        )
    ).scalar_one()
    assert count == 2
