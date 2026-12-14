"""Phase 2 backfill: candidate grouping and shared-assignment splitting.

These tests drive ``scripts.backfill_exam_paper_candidates`` against the same
in-memory schema the models are declared on. They pin the behaviour the
``--apply`` run relies on:

* a dry run plans but writes nothing,
* a second dry run after an apply is a no-op (idempotence),
* one shared paper splits into one independent paper per extra active faculty
  assignment, with the earliest assignment kept on the original,
* a branch-authored draft is cloned into the candidate; a faculty-authored
  draft, a locked/submitted version, a submission or a review never are,
* DSA-style history (revoked assignment, locked v1, reopened v2 draft) is left
  alone,
* assignment metadata is preserved byte-for-byte,
* a scoped backfill never touches another tenant,
* the in-transaction integrity check refuses to commit a database where a
  pre-existing row has disappeared.

The PostgreSQL row-level-security and trigger behaviour for the two new tables
is asserted in ``tests/tenancy/test_exam_candidate_backfill_rls.py`` because it
needs a real PostgreSQL.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

import app.models  # noqa: F401 - register every model
from app.models.exam_management import (
    Examination,
    ExamPaper,
    ExamPaperAssignment,
    ExamPaperGroup,
    ExamPaperQuestion,
    ExamPaperReview,
    ExamPaperSection,
    ExamPaperSubmission,
    ExamPaperVersion,
    ExamTemplate,
)
from app.models.institution import Institution
from app.models.user import User
from scripts.backfill_exam_paper_candidates import (
    ASSIGNMENT_PRESERVED_FIELDS,
    _assignment_snapshot,
    apply_plan,
    build_plan,
    render_report,
    verify_plan,
)

#: The workflow conftest creates this institution for every test.
INST = "tenant_a"


# ── Seeding helpers ────────────────────────────────────────────────────────


async def _user(session, uid: str, *, role: str = "faculty", institution_id: str = INST) -> User:
    user = User(
        id=uid,
        institution_id=institution_id,
        email=uid,
        role=role,
        name=uid,
    )
    session.add(user)
    await session.flush()
    return user


async def _template_and_exam(
    session,
    *,
    institution_id: str = INST,
    suffix: str = "a",
    name: str = "Mid Term",
) -> tuple[ExamTemplate, Examination]:
    template = ExamTemplate(
        institution_id=institution_id,
        name=f"Template {suffix}",
        code=f"tpl-{suffix}",
        design_json={"header": {}},
    )
    exam = Examination(
        institution_id=institution_id,
        name=name,
        academic_year="2026-27",
    )
    session.add_all([template, exam])
    await session.flush()
    return template, exam


async def _add_assignment(
    session,
    paper: ExamPaper,
    faculty: User,
    *,
    status: str,
    assigned_by: str,
    idx: int = 0,
    created_at: datetime | None = None,
) -> ExamPaperAssignment:
    assignment = ExamPaperAssignment(
        institution_id=paper.institution_id,
        paper_id=paper.id,
        faculty_user_id=faculty.id,
        assigned_by=assigned_by,
        status=status,
        assignment_token_hash=hashlib.sha256(
            f"{paper.id}:{faculty.id}:{idx}".encode()
        ).hexdigest(),
        token_expires_at=datetime(2026, 12, 20, 10, 0, tzinfo=UTC) + timedelta(days=idx),
        deadline_at=datetime(2026, 12, 18, 18, 0, tzinfo=UTC) + timedelta(days=idx),
        instructions=f"instructions-{idx}",
        created_at=created_at,
    )
    session.add(assignment)
    await session.flush()
    return assignment


async def _paper(
    session,
    *,
    exam: Examination,
    template: ExamTemplate,
    author: User,
    subject_name: str,
    subject_code: str | None = None,
    paper_status: str = "assigned",
    version_status: str = "draft",
    previous_version: ExamPaperVersion | None = None,
    with_content: bool = False,
) -> tuple[ExamPaper, ExamPaperVersion]:
    paper = ExamPaper(
        institution_id=exam.institution_id,
        examination_id=exam.id,
        template_id=template.id,
        title=subject_name,
        subject_name=subject_name,
        subject_code=subject_code,
        status=paper_status,
        created_by=author.id,
    )
    session.add(paper)
    await session.flush()

    version_no = 1 if previous_version is None else previous_version.version_no + 1
    now = datetime.now(UTC)
    version = ExamPaperVersion(
        institution_id=exam.institution_id,
        paper_id=paper.id,
        previous_version_id=previous_version.id if previous_version else None,
        version_no=version_no,
        status=version_status,
        is_current=True,
        created_by=author.id,
        content_hash="c" * 64 if with_content else None,
        content_snapshot={"sections": [{"title": "A"}]} if with_content else None,
        submitted_at=now if version_status in ("submitted", "locked") else None,
        locked_at=now if version_status == "locked" else None,
    )
    session.add(version)
    await session.flush()

    if with_content:
        section = ExamPaperSection(
            institution_id=exam.institution_id,
            paper_version_id=version.id,
            section_order=0,
            title="Section A",
        )
        session.add(section)
        await session.flush()
        session.add(
            ExamPaperQuestion(
                institution_id=exam.institution_id,
                paper_version_id=version.id,
                section_id=section.id,
                question_order=0,
                prompt_text="What is 2 + 2?",
                marks=2,
            )
        )
        await session.flush()
    return paper, version


async def _count(session, model) -> int:
    return int(
        (await session.execute(select(func.count()).select_from(model))).scalar_one()
    )


async def _papers_for_subject(session, institution_id: str, subject_code: str) -> list[ExamPaper]:
    return list(
        (
            await session.execute(
                select(ExamPaper)
                .where(
                    ExamPaper.institution_id == institution_id,
                    ExamPaper.subject_code == subject_code,
                )
                .order_by(ExamPaper.created_at, ExamPaper.id)
            )
        )
        .scalars()
        .all()
    )


async def _active_assignment_count(session, paper_id: str) -> int:
    return int(
        (
            await session.execute(
                select(func.count())
                .select_from(ExamPaperAssignment)
                .where(
                    ExamPaperAssignment.paper_id == paper_id,
                    ExamPaperAssignment.status != "revoked",
                )
            )
        ).scalar_one()
    )


def _same(left, right) -> bool:
    """Compare a value from memory with one from SQLite.

    SQLite drops ``tzinfo`` on round-trip, so an aware timestamp read back
    from the database compares unequal to the aware value that was written.
    Normalise both sides to naive UTC for the assertion; PostgreSQL keeps the
    zone, so the production path does not need this.
    """

    if isinstance(left, datetime) and isinstance(right, datetime):
        left = left.astimezone(UTC).replace(tzinfo=None) if left.tzinfo else left
        right = right.astimezone(UTC).replace(tzinfo=None) if right.tzinfo else right
    return left == right


async def _schema_with_shared_draft(session) -> dict:
    """A JAVA-like paper: one branch draft, two active faculty assignments."""

    admin = await _user(session, "admin-1", role="admin")
    first = await _user(session, "faculty-first")
    second = await _user(session, "faculty-second")
    template, exam = await _template_and_exam(session)
    paper, version = await _paper(
        session,
        exam=exam,
        template=template,
        author=admin,
        subject_name="JAVA",
        subject_code="R22A6678",
        with_content=True,
    )
    base = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    keep = await _add_assignment(
        session, paper, first, status="accepted", assigned_by=admin.id, idx=0,
        created_at=base,
    )
    move = await _add_assignment(
        session, paper, second, status="pending", assigned_by=admin.id, idx=1,
        created_at=base + timedelta(hours=1),
    )
    await session.commit()
    return {
        "admin": admin,
        "first": first,
        "second": second,
        "exam": exam,
        "template": template,
        "paper": paper,
        "version": version,
        "keep": keep,
        "move": move,
    }


# ── Dry run ────────────────────────────────────────────────────────────────


async def test_dry_run_plans_without_writing(session) -> None:
    data = await _schema_with_shared_draft(session)

    plan = await build_plan(session)
    report = render_report(plan)

    assert report["summary"]["groups_to_create"] == 1
    assert report["summary"]["papers_to_link"] == 1
    assert report["summary"]["candidates_to_create"] == 1
    assert report["summary"]["draft_content_clones"] == 1
    assert report["summary"]["empty_drafts"] == 0
    split = report["splits"][0]
    assert split["source_paper_id"] == data["paper"].id
    assert split["move_assignment_id"] == data["move"].id
    assert split["keep_assignment_id"] == data["keep"].id

    # Nothing was written: no group, no link, no extra paper.
    assert await _count(session, ExamPaperGroup) == 0
    await session.refresh(data["paper"])
    assert data["paper"].group_id is None
    assert await _count(session, ExamPaper) == 1


# ── Idempotence ────────────────────────────────────────────────────────────


async def test_apply_is_idempotent(session) -> None:
    await _schema_with_shared_draft(session)

    plan = await build_plan(session)
    await apply_plan(session, plan)
    await verify_plan(session, plan)
    await session.commit()

    papers_after_first = await _count(session, ExamPaper)
    groups_after_first = await _count(session, ExamPaperGroup)
    assert papers_after_first == 2
    assert groups_after_first == 1

    second = render_report(await build_plan(session))["summary"]
    assert second["groups_to_create"] == 0
    assert second["papers_to_link"] == 0
    assert second["candidates_to_create"] == 0

    # A second apply writes nothing and still passes verification.
    plan2 = await build_plan(session)
    await apply_plan(session, plan2)
    await verify_plan(session, plan2)
    await session.commit()

    assert await _count(session, ExamPaper) == papers_after_first
    assert await _count(session, ExamPaperGroup) == groups_after_first


# ── JAVA-style split ───────────────────────────────────────────────────────


async def test_shared_draft_splits_into_independent_candidates(session) -> None:
    data = await _schema_with_shared_draft(session)
    before = _assignment_snapshot(data["move"])

    plan = await build_plan(session)
    assert len(plan.splits) == 1
    assert plan.splits[0].clone is True
    await apply_plan(session, plan)
    await verify_plan(session, plan)
    await session.commit()

    papers = await _papers_for_subject(session, INST, "R22A6678")
    assert len(papers) == 2
    original = next(p for p in papers if p.id == data["paper"].id)
    candidate = next(p for p in papers if p.id != data["paper"].id)

    # Both belong to the one subject group.
    assert original.group_id is not None
    assert candidate.group_id == original.group_id

    # The earliest assignment stays; the later one moves to its own paper.
    assert await _active_assignment_count(session, original.id) == 1
    assert await _active_assignment_count(session, candidate.id) == 1
    await session.refresh(data["move"])
    assert data["move"].paper_id == candidate.id
    after = _assignment_snapshot(data["move"])
    for field, value in before.items():
        assert _same(after[field], value), field

    # The candidate has its own current draft, cloned from the branch draft.
    candidate_version = (
        await session.execute(
            select(ExamPaperVersion).where(
                ExamPaperVersion.paper_id == candidate.id,
                ExamPaperVersion.is_current.is_(True),
            )
        )
    ).scalar_one()
    assert candidate_version.status == "draft"
    assert candidate_version.created_by == data["admin"].id
    assert candidate_version.content_hash == "c" * 64
    source_sections = await _count(session, ExamPaperSection)
    # Two versions now carry a cloned section/question pair.
    assert source_sections == 2
    cloned_section = (
        await session.execute(
            select(ExamPaperSection).where(
                ExamPaperSection.paper_version_id == candidate_version.id
            )
        )
    ).scalar_one()
    assert cloned_section.paper_version_id == candidate_version.id
    assert cloned_section.id != data["version"].id
    cloned_question = (
        await session.execute(
            select(ExamPaperQuestion).where(
                ExamPaperQuestion.paper_version_id == candidate_version.id
            )
        )
    ).scalar_one()
    assert cloned_question.prompt_text == "What is 2 + 2?"

    # No submission or review was copied.
    assert (
        await session.execute(
            select(func.count())
            .select_from(ExamPaperSubmission)
            .where(ExamPaperSubmission.version_id == candidate_version.id)
        )
    ).scalar_one() == 0
    assert (
        await session.execute(
            select(func.count())
            .select_from(ExamPaperReview)
            .where(ExamPaperReview.version_id == candidate_version.id)
        )
    ).scalar_one() == 0


async def test_assignment_metadata_is_preserved(session) -> None:
    data = await _schema_with_shared_draft(session)
    before = _assignment_snapshot(data["move"])
    assert set(before) == set(ASSIGNMENT_PRESERVED_FIELDS)

    plan = await build_plan(session)
    await apply_plan(session, plan)
    await verify_plan(session, plan)
    await session.commit()

    moved = await session.get(ExamPaperAssignment, data["move"].id)
    assert moved is not None
    after = _assignment_snapshot(moved)
    for field, value in before.items():
        assert _same(after[field], value), field


# ── Multiple faculty ───────────────────────────────────────────────────────


async def test_three_active_assignments_create_two_candidates(session) -> None:
    admin = await _user(session, "admin-multi", role="admin")
    faculty = [await _user(session, f"faculty-multi-{i}") for i in range(3)]
    template, exam = await _template_and_exam(session, suffix="multi")
    paper, _ = await _paper(
        session,
        exam=exam,
        template=template,
        author=admin,
        subject_name="PYTHON",
        subject_code="R22A6669",
    )
    base = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    for i, member in enumerate(faculty):
        await _add_assignment(
            session, paper, member, status="pending", assigned_by=admin.id,
            idx=i, created_at=base + timedelta(hours=i),
        )
    await session.commit()

    plan = await build_plan(session)
    assert len(plan.splits) == 2
    await apply_plan(session, plan)
    await verify_plan(session, plan)
    await session.commit()

    papers = await _papers_for_subject(session, INST, "R22A6669")
    assert len(papers) == 3
    for row in papers:
        assert await _active_assignment_count(session, row.id) == 1


# ── Faculty-authored draft is never copied ─────────────────────────────────


async def test_faculty_draft_is_not_copied_into_another_candidate(session) -> None:
    admin = await _user(session, "admin-fd", role="admin")
    first = await _user(session, "faculty-fd-1")
    second = await _user(session, "faculty-fd-2")
    template, exam = await _template_and_exam(session, suffix="fd")
    paper, version = await _paper(
        session,
        exam=exam,
        template=template,
        author=first,  # the draft belongs to one faculty member
        subject_name="DSA",
        subject_code="R22A6606",
        with_content=True,
    )
    base = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    await _add_assignment(
        session, paper, first, status="accepted", assigned_by=admin.id, idx=0,
        created_at=base,
    )
    await _add_assignment(
        session, paper, second, status="pending", assigned_by=admin.id, idx=1,
        created_at=base + timedelta(hours=1),
    )
    await session.commit()

    plan = await build_plan(session)
    assert len(plan.splits) == 1
    split = plan.splits[0]
    assert split.clone is False
    assert "faculty-authored" in split.clone_reason

    await apply_plan(session, plan)
    await verify_plan(session, plan)
    await session.commit()

    candidate = next(
        p for p in await _papers_for_subject(session, INST, "R22A6606")
        if p.id != paper.id
    )
    candidate_version = (
        await session.execute(
            select(ExamPaperVersion).where(
                ExamPaperVersion.paper_id == candidate.id,
                ExamPaperVersion.is_current.is_(True),
            )
        )
    ).scalar_one()
    assert candidate_version.content_hash is None
    assert candidate_version.content_snapshot is None
    assert (
        await session.execute(
            select(func.count())
            .select_from(ExamPaperSection)
            .where(ExamPaperSection.paper_version_id == candidate_version.id)
        )
    ).scalar_one() == 0
    assert (
        await session.execute(
            select(func.count())
            .select_from(ExamPaperQuestion)
            .where(ExamPaperQuestion.paper_version_id == candidate_version.id)
        )
    ).scalar_one() == 0


# ── Locked source → empty candidate ────────────────────────────────────────


async def test_locked_source_creates_an_empty_candidate(session) -> None:
    admin = await _user(session, "admin-lk", role="admin")
    first = await _user(session, "faculty-lk-1")
    second = await _user(session, "faculty-lk-2")
    template, exam = await _template_and_exam(session, suffix="lk")
    paper, locked = await _paper(
        session,
        exam=exam,
        template=template,
        author=first,
        subject_name="Data Structures",
        subject_code="CS201",
        paper_status="locked",
        version_status="locked",
        with_content=True,
    )
    base = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    await _add_assignment(
        session, paper, first, status="completed", assigned_by=admin.id, idx=0,
        created_at=base,
    )
    await _add_assignment(
        session, paper, second, status="accepted", assigned_by=admin.id, idx=1,
        created_at=base + timedelta(hours=1),
    )
    await session.commit()

    plan = await build_plan(session)
    assert len(plan.splits) == 1
    assert plan.splits[0].clone is False

    await apply_plan(session, plan)
    await verify_plan(session, plan)
    await session.commit()

    candidate = next(
        p for p in await _papers_for_subject(session, INST, "CS201")
        if p.id != paper.id
    )
    candidate_version = (
        await session.execute(
            select(ExamPaperVersion).where(
                ExamPaperVersion.paper_id == candidate.id,
                ExamPaperVersion.is_current.is_(True),
            )
        )
    ).scalar_one()
    assert candidate_version.status == "draft"
    assert (
        await session.execute(
            select(func.count())
            .select_from(ExamPaperSection)
            .where(ExamPaperSection.paper_version_id == candidate_version.id)
        )
    ).scalar_one() == 0
    assert (
        await session.execute(
            select(func.count())
            .select_from(ExamPaperSubmission)
            .where(ExamPaperSubmission.version_id == candidate_version.id)
        )
    ).scalar_one() == 0
    # The locked source keeps its content and submission untouched.
    assert locked.content_hash == "c" * 64


# ── DSA history ────────────────────────────────────────────────────────────


async def test_dsa_history_is_preserved_and_not_split(session) -> None:
    admin = await _user(session, "admin-dsa", role="admin")
    revoked_faculty = await _user(session, "faculty-dsa-revoked")
    active_faculty = await _user(session, "faculty-dsa-active")
    template, exam = await _template_and_exam(session, suffix="dsa")
    paper, locked = await _paper(
        session,
        exam=exam,
        template=template,
        author=active_faculty,
        subject_name="Data Structures",
        subject_code="CS201",
        paper_status="in_progress",
        version_status="locked",
        with_content=True,
    )
    # Reopened v2 draft.
    v2 = ExamPaperVersion(
        institution_id=INST,
        paper_id=paper.id,
        previous_version_id=locked.id,
        version_no=2,
        status="draft",
        is_current=True,
        created_by=active_faculty.id,
    )
    locked.is_current = False
    session.add(v2)
    await session.flush()

    base = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    revoked = await _add_assignment(
        session, paper, revoked_faculty, status="revoked", assigned_by=admin.id,
        idx=0, created_at=base,
    )
    revoked.revoked_at = base + timedelta(hours=2)
    active = await _add_assignment(
        session, paper, active_faculty, status="completed", assigned_by=admin.id,
        idx=1, created_at=base + timedelta(hours=1),
    )
    submission = ExamPaperSubmission(
        institution_id=INST,
        paper_id=paper.id,
        version_id=locked.id,
        assignment_id=active.id,
        submitted_by=active_faculty.id,
        submission_status="locked",
        content_hash="d" * 64,
        content_snapshot={"sections": []},
        submitted_at=base,
    )
    review = ExamPaperReview(
        institution_id=INST,
        paper_id=paper.id,
        version_id=locked.id,
        status="reviewed",
        reviewed_by=admin.id,
        reviewed_at=base,
    )
    session.add_all([submission, review])
    await session.flush()
    await session.commit()

    plan = await build_plan(session)
    assert plan.splits == []

    await apply_plan(session, plan)
    await verify_plan(session, plan)
    await session.commit()

    papers = await _papers_for_subject(session, INST, "CS201")
    assert len(papers) == 1
    await session.refresh(locked)
    assert locked.content_hash == "c" * 64
    assert await session.get(ExamPaperSubmission, submission.id) is not None
    assert await session.get(ExamPaperReview, review.id) is not None
    await session.refresh(revoked)
    assert revoked.status == "revoked"
    assert revoked.revoked_at is not None


# ── Tenant isolation ───────────────────────────────────────────────────────


async def test_scoped_backfill_does_not_touch_another_tenant(session) -> None:
    other = Institution(id="tenant_b", name="Other", slug="other")
    session.add(other)
    await session.flush()

    # Tenant A: shared paper that must split.
    admin_a = await _user(session, "admin-a", role="admin", institution_id=INST)
    fac_a1 = await _user(session, "fac-a-1", institution_id=INST)
    fac_a2 = await _user(session, "fac-a-2", institution_id=INST)
    template_a, exam_a = await _template_and_exam(session, suffix="a")
    paper_a, _ = await _paper(
        session, exam=exam_a, template=template_a, author=admin_a,
        subject_name="JAVA", subject_code="R22A6678",
    )
    base = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    await _add_assignment(
        session, paper_a, fac_a1, status="accepted", assigned_by=admin_a.id, idx=0,
        created_at=base,
    )
    await _add_assignment(
        session, paper_a, fac_a2, status="pending", assigned_by=admin_a.id, idx=1,
        created_at=base + timedelta(hours=1),
    )

    # Tenant B: a structurally identical paper that must be left alone.
    admin_b = await _user(session, "admin-b", role="admin", institution_id="tenant_b")
    fac_b1 = await _user(session, "fac-b-1", institution_id="tenant_b")
    fac_b2 = await _user(session, "fac-b-2", institution_id="tenant_b")
    template_b, exam_b = await _template_and_exam(
        session, institution_id="tenant_b", suffix="b"
    )
    paper_b, _ = await _paper(
        session, exam=exam_b, template=template_b, author=admin_b,
        subject_name="JAVA", subject_code="R22A6678",
    )
    await _add_assignment(
        session, paper_b, fac_b1, status="accepted", assigned_by=admin_b.id, idx=0,
        created_at=base,
    )
    await _add_assignment(
        session, paper_b, fac_b2, status="pending", assigned_by=admin_b.id, idx=1,
        created_at=base + timedelta(hours=1),
    )
    await session.commit()

    plan = await build_plan(session, institution_ids=[INST])
    assert plan.institutions == [INST]
    assert all(g.institution_id == INST for g in plan.groups)
    assert all(s.source.institution_id == INST for s in plan.splits)

    await apply_plan(session, plan)
    await verify_plan(session, plan)
    await session.commit()

    await session.refresh(paper_a)
    await session.refresh(paper_b)
    assert paper_a.group_id is not None
    assert paper_b.group_id is None  # untouched
    assert (
        await session.execute(
            select(func.count())
            .select_from(ExamPaperGroup)
            .where(ExamPaperGroup.institution_id == "tenant_b")
        )
    ).scalar_one() == 0
    assert (
        await session.execute(
            select(func.count())
            .select_from(ExamPaper)
            .where(ExamPaper.institution_id == "tenant_b")
        )
    ).scalar_one() == 1


# ── Grouping ───────────────────────────────────────────────────────────────


async def test_same_subject_code_shares_one_group_across_title_edits(session) -> None:
    admin = await _user(session, "admin-grp", role="admin")
    fac1 = await _user(session, "fac-grp-1")
    fac2 = await _user(session, "fac-grp-2")
    template, exam = await _template_and_exam(session, suffix="grp")
    first, _ = await _paper(
        session, exam=exam, template=template, author=admin,
        subject_name="Data Structures", subject_code="CS201",
    )
    second, _ = await _paper(
        session, exam=exam, template=template, author=admin,
        subject_name="DS and Algorithms", subject_code="cs201",
    )
    base = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    await _add_assignment(session, first, fac1, status="pending", assigned_by=admin.id, idx=0, created_at=base)
    await _add_assignment(session, second, fac2, status="pending", assigned_by=admin.id, idx=1, created_at=base)
    await session.commit()

    plan = await build_plan(session)
    assert len(plan.groups) == 1
    assert plan.groups[0].subject_key == "cs201"
    assert len(plan.groups[0].papers) == 2
    assert plan.splits == []


async def test_subject_without_code_uses_normalised_name(session) -> None:
    admin = await _user(session, "admin-name", role="admin")
    faculty = await _user(session, "fac-name-1")
    template, exam = await _template_and_exam(session, suffix="name")
    paper, _ = await _paper(
        session, exam=exam, template=template, author=admin,
        subject_name="  Quantum   Physics ", subject_code=None,
    )
    await _add_assignment(
        session, paper, faculty, status="pending", assigned_by=admin.id, idx=0
    )
    await session.commit()

    plan = await build_plan(session)
    assert len(plan.groups) == 1
    assert plan.groups[0].subject_key == "quantum physics"


# ── Integrity verification ─────────────────────────────────────────────────


async def test_integrity_check_rejects_a_missing_pre_existing_row(session) -> None:
    data = await _schema_with_shared_draft(session)
    plan = await build_plan(session)
    await apply_plan(session, plan)

    # Simulate data loss: a version that existed before the backfill vanishes.
    await session.delete(data["version"])
    await session.flush()

    with pytest.raises(RuntimeError):
        await verify_plan(session, plan)
