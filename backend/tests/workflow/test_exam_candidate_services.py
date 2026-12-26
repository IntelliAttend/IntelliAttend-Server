"""Phase 3: candidate groups, independent candidates and final selection.

These tests drive the services against the same in-memory schema the models
are declared on. They pin the contract the API relies on:

* a group is unique per institution + examination + normalised subject,
* adding a candidate creates one independent paper with a fresh empty draft
  and exactly one faculty assignment; no other faculty's content is copied,
* only a submitted (locked) version with its own submission can be selected,
* the selection stores the exact paper/version/submission/assignment/faculty,
* replacing a selection supersedes the old row instead of deleting it,
* the selected final paper cannot be archived, trashed, detached or purged,
* every read/write is tenant-scoped and branch-authorised.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

import app.models  # noqa: F401 - register every model
from app.core.authorization import AuthContext
from app.core.rbac.permissions import Permission
from app.core.tenancy.context import TenantContext, set_tenant_context
from app.models.exam_management import (
    ExamFinalPaperSelection,
    ExamPaper,
    ExamPaperAssignment,
    ExamPaperGroup,
    ExamPaperQuestion,
    ExamPaperSection,
    ExamPaperSubmission,
    ExamPaperVersion,
)
from app.models.institution import Institution
from app.models.user import User
from app.modules.exam_management.errors import (
    ExamConflictError,
    ExamForbiddenError,
    ExamNotFoundError,
    ExamValidationError,
)
from app.modules.exam_management.schemas import DraftQuestionIn, DraftSave
from app.modules.exam_management.service import (
    AssignmentService,
    CandidateService,
    ExaminationService,
    FinalSelectionService,
    PaperService,
    TemplateService,
)

TENANT = "tenant_a"
OTHER_TENANT = "tenant_b"
ALL_BRANCH = [
    Permission.EXAM_TEMPLATE_MANAGE,
    Permission.EXAM_PAPER_MANAGE,
    Permission.EXAM_PAPER_ASSIGN,
    Permission.EXAM_PAPER_REVIEW,
]
FACULTY_PERMS = [Permission.EXAM_PAPER_CONTRIBUTE]


def make_ctx(
    user_id: str = "u-admin",
    *,
    role: str = "admin",
    institution_id: str = TENANT,
    permissions: list[Permission] | None = None,
) -> AuthContext:
    return AuthContext(
        uid=user_id,
        user_id=user_id,
        email=f"{user_id}@example.com",
        name=user_id,
        role=role,
        institution_id=institution_id,
        permissions=[p.value for p in (permissions if permissions is not None else ALL_BRANCH)],
        auth_time=int(datetime.now(UTC).timestamp()),  # type: ignore[arg-type]
    )


async def _faculty(session, user_id: str, institution_id: str = TENANT) -> User:
    user = User(
        id=user_id,
        institution_id=institution_id,
        email=f"{user_id}@example.com",
        role="faculty",
        name=user_id,
        auth_status="active",
        is_active=True,
    )
    session.add(user)
    await session.flush()
    return user


async def _template(session, ctx, code: str = "candidate-tpl"):
    return await TemplateService.create(
        session,
        ctx,
        name="Candidate Template",
        code=code,
        description=None,
        design_json={"page": {"size": "A4"}},
        schema_version=1,
        branding_locked=True,
    )


async def _examination(session, ctx, name: str = "Mid Term"):
    return await ExaminationService.create(
        session,
        ctx,
        fields={
            "name": name,
            "category": "mid_term",
            "academic_year": "2026-27",
            "settings_json": {},
        },
    )


async def _group(session, ctx, *, subject_name="JAVA", subject_code="R22A6678"):
    template = await _template(session, ctx)
    exam = await _examination(session, ctx)
    group = await CandidateService.create_group(
        session,
        ctx,
        examination_id=exam["id"],
        subject_name=subject_name,
        subject_code=subject_code,
        template_id=template["id"],
    )
    return group, exam, template


async def _submitted_candidate(session, ctx, group_id: str, faculty_id: str) -> dict:
    await _faculty(session, faculty_id)
    candidate = await CandidateService.create_candidate(
        session,
        ctx,
        group_id,
        faculty_user_id=faculty_id,
        deadline_at=None,
        token_expires_at=None,
        instructions="Prepare the paper",
    )
    faculty = make_ctx(faculty_id, role="faculty", permissions=FACULTY_PERMS)
    await PaperService.save_draft(
        session,
        faculty,
        candidate["id"],
        DraftSave(
            questions=[
                DraftQuestionIn(
                    question_type="descriptive",
                    marks=5,
                    prompt_text=f"Question from {faculty_id}",
                )
            ]
        ),
    )
    submission = await PaperService.submit(session, faculty, candidate["id"])
    return {"candidate": candidate, "submission": submission}


async def _count(session, model, *where) -> int:
    stmt = select(func.count()).select_from(model)
    for clause in where:
        stmt = stmt.where(clause)
    return int((await session.execute(stmt)).scalar_one())


# ── Groups ─────────────────────────────────────────────────────────────────


async def test_group_creation_is_idempotent_and_normalises_subject(session) -> None:
    ctx = make_ctx()
    template = await _template(session, ctx)
    exam = await _examination(session, ctx)

    first = await CandidateService.create_group(
        session,
        ctx,
        examination_id=exam["id"],
        subject_name=" Data   Structures ",
        subject_code=" CS201 ",
        template_id=template["id"],
    )
    assert first["created"] is True
    assert first["subject_key"] == "cs201"

    second = await CandidateService.create_group(
        session,
        ctx,
        examination_id=exam["id"],
        subject_name="Data Structures and Algorithms",
        subject_code="cs201",
        template_id=template["id"],
    )
    assert second["created"] is False
    assert second["id"] == first["id"]
    assert await _count(session, ExamPaperGroup) == 1


async def test_attach_paper_rejects_a_different_subject(session) -> None:
    ctx = make_ctx()
    group, exam, template = await _group(session, ctx)
    paper = await PaperService.create(
        session,
        ctx,
        fields={
            "examination_id": exam["id"],
            "template_id": template["id"],
            "title": "Physics",
            "subject_name": "Physics",
            "subject_code": "PH101",
        },
    )
    with pytest.raises(ExamValidationError) as caught:
        await CandidateService.attach_paper(session, ctx, group["id"], paper["id"])
    assert caught.value.code == "GROUP_SUBJECT_MISMATCH"


async def test_attach_paper_links_a_matching_legacy_paper(session) -> None:
    ctx = make_ctx()
    group, exam, template = await _group(session, ctx)
    paper = await PaperService.create(
        session,
        ctx,
        fields={
            "examination_id": exam["id"],
            "template_id": template["id"],
            "title": "JAVA",
            "subject_name": "JAVA",
            "subject_code": "R22A6678",
        },
    )
    linked = await CandidateService.attach_paper(session, ctx, group["id"], paper["id"])
    assert linked["id"] == paper["id"]
    stored = await session.get(ExamPaper, paper["id"])
    assert stored.group_id == group["id"]


async def test_attaching_a_shared_paper_is_rejected(session) -> None:
    ctx = make_ctx()
    group, exam, template = await _group(session, ctx)
    paper = await PaperService.create(
        session,
        ctx,
        fields={
            "examination_id": exam["id"],
            "template_id": template["id"],
            "title": "JAVA",
            "subject_name": "JAVA",
            "subject_code": "R22A6678",
        },
    )
    for faculty_id in ("u-fac-a", "u-fac-b"):
        await _faculty(session, faculty_id)
        await AssignmentService.assign(
            session,
            ctx,
            paper["id"],
            faculty_user_id=faculty_id,
            deadline_at=None,
            token_expires_at=None,
            instructions=None,
        )
    with pytest.raises(ExamConflictError) as caught:
        await CandidateService.attach_paper(session, ctx, group["id"], paper["id"])
    assert caught.value.code == "PAPER_HAS_MULTIPLE_ASSIGNMENTS"


async def test_assigning_a_second_faculty_to_a_grouped_candidate_is_rejected(session) -> None:
    ctx = make_ctx()
    group, _exam, _template_row = await _group(session, ctx)
    await _faculty(session, "u-fac-1")
    await _faculty(session, "u-fac-2")
    candidate = await CandidateService.create_candidate(
        session,
        ctx,
        group["id"],
        faculty_user_id="u-fac-1",
        deadline_at=None,
        token_expires_at=None,
        instructions=None,
    )
    with pytest.raises(ExamConflictError) as caught:
        await AssignmentService.assign(
            session,
            ctx,
            candidate["id"],
            faculty_user_id="u-fac-2",
            deadline_at=None,
            token_expires_at=None,
            instructions=None,
        )
    assert caught.value.code == "PAPER_IS_GROUPED_CANDIDATE"


# ── Candidates ─────────────────────────────────────────────────────────────


async def test_candidate_creation_makes_an_independent_empty_draft(session) -> None:
    ctx = make_ctx()
    group, _exam, _template_row = await _group(session, ctx)
    await _faculty(session, "u-fac-1")

    candidate = await CandidateService.create_candidate(
        session,
        ctx,
        group["id"],
        faculty_user_id="u-fac-1",
        deadline_at=None,
        token_expires_at=None,
        instructions="Instructions",
    )
    assert candidate["group_id"] == group["id"]
    assert candidate["assignment_token"]
    assert candidate["id"] != group["id"]

    version = (
        await session.execute(
            select(ExamPaperVersion).where(
                ExamPaperVersion.paper_id == candidate["id"],
                ExamPaperVersion.is_current.is_(True),
            )
        )
    ).scalar_one()
    assert version.status == "draft"
    assert version.version_no == 1
    assert await _count(
        session, ExamPaperSection, ExamPaperSection.paper_version_id == version.id
    ) == 0
    assert await _count(
        session, ExamPaperQuestion, ExamPaperQuestion.paper_version_id == version.id
    ) == 0
    assert await _count(
        session, ExamPaperSubmission, ExamPaperSubmission.paper_id == candidate["id"]
    ) == 0

    assignment = (
        await session.execute(
            select(ExamPaperAssignment).where(
                ExamPaperAssignment.paper_id == candidate["id"]
            )
        )
    ).scalar_one()
    assert assignment.faculty_user_id == "u-fac-1"
    assert assignment.status == "pending"
    assert assignment.assignment_token_hash
    assert assignment.assignment_token_hash != candidate["assignment_token"]


async def test_duplicate_faculty_candidate_in_a_group_is_rejected(session) -> None:
    ctx = make_ctx()
    group, _exam, _template_row = await _group(session, ctx)
    await _faculty(session, "u-fac-1")
    await CandidateService.create_candidate(
        session,
        ctx,
        group["id"],
        faculty_user_id="u-fac-1",
        deadline_at=None,
        token_expires_at=None,
        instructions=None,
    )
    with pytest.raises(ExamConflictError) as caught:
        await CandidateService.create_candidate(
            session,
            ctx,
            group["id"],
            faculty_user_id="u-fac-1",
            deadline_at=None,
            token_expires_at=None,
            instructions=None,
        )
    assert caught.value.code == "CANDIDATE_EXISTS"


async def test_adding_a_candidate_never_copies_another_facultys_content(session) -> None:
    ctx = make_ctx()
    group, _exam, _template_row = await _group(session, ctx)
    first = await _submitted_candidate(session, ctx, group["id"], "u-fac-1")
    await _faculty(session, "u-fac-2")

    second = await CandidateService.create_candidate(
        session,
        ctx,
        group["id"],
        faculty_user_id="u-fac-2",
        deadline_at=None,
        token_expires_at=None,
        instructions=None,
    )
    version = (
        await session.execute(
            select(ExamPaperVersion).where(
                ExamPaperVersion.paper_id == second["id"],
                ExamPaperVersion.is_current.is_(True),
            )
        )
    ).scalar_one()
    assert version.status == "draft"
    assert version.content_snapshot is None
    assert await _count(
        session, ExamPaperSection, ExamPaperSection.paper_version_id == version.id
    ) == 0
    assert await _count(
        session, ExamPaperQuestion, ExamPaperQuestion.paper_version_id == version.id
    ) == 0
    # The first candidate's submitted content is untouched.
    assert first["submission"]["version_id"] == (
        await session.execute(
            select(ExamPaperSubmission.version_id).where(
                ExamPaperSubmission.paper_id == first["candidate"]["id"]
            )
        )
    ).scalar_one()


async def test_detach_unsubmitted_candidate_keeps_the_paper(session) -> None:
    ctx = make_ctx()
    group, _exam, _template_row = await _group(session, ctx)
    await _faculty(session, "u-fac-1")
    candidate = await CandidateService.create_candidate(
        session,
        ctx,
        group["id"],
        faculty_user_id="u-fac-1",
        deadline_at=None,
        token_expires_at=None,
        instructions=None,
    )
    detached = await CandidateService.detach_candidate(
        session, ctx, group["id"], candidate["id"]
    )
    assert detached["detached"] is True
    stored = await session.get(ExamPaper, candidate["id"])
    assert stored is not None
    assert stored.group_id is None
    assignment = (
        await session.execute(
            select(ExamPaperAssignment).where(
                ExamPaperAssignment.paper_id == candidate["id"]
            )
        )
    ).scalar_one()
    assert assignment.status == "revoked"
    assert assignment.assignment_token_hash is None


async def test_detach_submitted_candidate_is_refused(session) -> None:
    ctx = make_ctx()
    group, _exam, _template_row = await _group(session, ctx)
    data = await _submitted_candidate(session, ctx, group["id"], "u-fac-1")
    with pytest.raises(ExamConflictError) as caught:
        await CandidateService.detach_candidate(
            session, ctx, group["id"], data["candidate"]["id"]
        )
    assert caught.value.code == "CANDIDATE_HAS_SUBMISSION"


# ── Final selection ────────────────────────────────────────────────────────


async def test_selection_stores_the_exact_submitted_references(session) -> None:
    ctx = make_ctx()
    group, exam, _template_row = await _group(session, ctx)
    data = await _submitted_candidate(session, ctx, group["id"], "u-fac-1")

    result = await FinalSelectionService.select(
        session,
        ctx,
        group["id"],
        paper_id=data["candidate"]["id"],
        version_id=data["submission"]["version_id"],
        note="Best paper",
    )
    current = result["current"]
    assert result["created"] is True
    assert current["paper_id"] == data["candidate"]["id"]
    assert current["version_id"] == data["submission"]["version_id"]
    assert current["submission_id"] == data["submission"]["id"]
    assert current["assignment_id"] == data["submission"]["assignment_id"]
    assert current["faculty_user_id"] == "u-fac-1"
    assert current["examination_id"] == exam["id"]
    assert current["subject_name"] == "JAVA"
    assert current["subject_code"] == "R22A6678"
    assert current["selected_by"] == "u-admin"
    assert current["is_active"] is True
    assert current["note"] == "Best paper"

    assert await _count(
        session,
        ExamFinalPaperSelection,
        ExamFinalPaperSelection.superseded_at.is_(None),
    ) == 1


async def test_selection_rejects_a_draft_version(session) -> None:
    ctx = make_ctx()
    group, _exam, _template_row = await _group(session, ctx)
    await _faculty(session, "u-fac-1")
    candidate = await CandidateService.create_candidate(
        session,
        ctx,
        group["id"],
        faculty_user_id="u-fac-1",
        deadline_at=None,
        token_expires_at=None,
        instructions=None,
    )
    version = (
        await session.execute(
            select(ExamPaperVersion).where(
                ExamPaperVersion.paper_id == candidate["id"],
                ExamPaperVersion.is_current.is_(True),
            )
        )
    ).scalar_one()
    with pytest.raises(ExamValidationError) as caught:
        await FinalSelectionService.select(
            session,
            ctx,
            group["id"],
            paper_id=candidate["id"],
            version_id=version.id,
            note=None,
        )
    assert caught.value.code == "VERSION_NOT_SUBMITTED"


async def test_selection_rejects_a_version_from_another_paper(session) -> None:
    ctx = make_ctx()
    group, _exam, _template_row = await _group(session, ctx)
    first = await _submitted_candidate(session, ctx, group["id"], "u-fac-1")
    second = await _submitted_candidate(session, ctx, group["id"], "u-fac-2")
    with pytest.raises(ExamNotFoundError) as caught:
        await FinalSelectionService.select(
            session,
            ctx,
            group["id"],
            paper_id=first["candidate"]["id"],
            version_id=second["submission"]["version_id"],
            note=None,
        )
    assert caught.value.code == "PAPER_VERSION_NOT_FOUND"


async def test_replacing_the_final_paper_preserves_history(session) -> None:
    ctx = make_ctx()
    group, _exam, _template_row = await _group(session, ctx)
    first = await _submitted_candidate(session, ctx, group["id"], "u-fac-1")
    second = await _submitted_candidate(session, ctx, group["id"], "u-fac-2")

    first_result = await FinalSelectionService.select(
        session,
        ctx,
        group["id"],
        paper_id=first["candidate"]["id"],
        version_id=first["submission"]["version_id"],
        note="first",
    )
    replaced_id = first_result["current"]["id"]

    second_result = await FinalSelectionService.select(
        session,
        ctx,
        group["id"],
        paper_id=second["candidate"]["id"],
        version_id=second["submission"]["version_id"],
        note="second",
    )
    assert second_result["created"] is True
    assert second_result["replaced_selection_id"] == replaced_id
    assert second_result["current"]["paper_id"] == second["candidate"]["id"]
    assert len(second_result["history"]) == 2
    assert await _count(
        session,
        ExamFinalPaperSelection,
        ExamFinalPaperSelection.superseded_at.is_(None),
    ) == 1
    current = (
        await session.execute(
            select(ExamFinalPaperSelection).where(
                ExamFinalPaperSelection.superseded_at.is_(None)
            )
        )
    ).scalar_one()
    assert current.paper_id == second["candidate"]["id"]
    old = await session.get(ExamFinalPaperSelection, replaced_id)
    assert old is not None
    assert old.superseded_at is not None

    # Selecting the same paper again is an idempotent no-op.
    again = await FinalSelectionService.select(
        session,
        ctx,
        group["id"],
        paper_id=second["candidate"]["id"],
        version_id=second["submission"]["version_id"],
        note=None,
    )
    assert again["created"] is False
    assert len(again["history"]) == 2


async def test_selected_final_paper_cannot_be_archived_or_trashed(session) -> None:
    ctx = make_ctx()
    group, _exam, _template_row = await _group(session, ctx)
    data = await _submitted_candidate(session, ctx, group["id"], "u-fac-1")
    await FinalSelectionService.select(
        session,
        ctx,
        group["id"],
        paper_id=data["candidate"]["id"],
        version_id=data["submission"]["version_id"],
        note=None,
    )
    with pytest.raises(ExamConflictError) as archived:
        await PaperService.archive(session, ctx, data["candidate"]["id"])
    assert archived.value.code == "PAPER_FINAL_SELECTED"
    with pytest.raises(ExamConflictError) as trashed:
        await PaperService.trash(session, ctx, data["candidate"]["id"], force=True)
    assert trashed.value.code == "PAPER_FINAL_SELECTED"
    with pytest.raises(ExamConflictError) as detached:
        await CandidateService.detach_candidate(
            session, ctx, group["id"], data["candidate"]["id"]
        )
    assert detached.value.code == "PAPER_FINAL_SELECTED"


async def test_independent_faculty_submissions_are_not_mixed(session) -> None:
    ctx = make_ctx()
    group, _exam, _template_row = await _group(session, ctx)
    first = await _submitted_candidate(session, ctx, group["id"], "u-fac-1")
    second = await _submitted_candidate(session, ctx, group["id"], "u-fac-2")

    # Each candidate owns a distinct locked version and submission.
    assert first["submission"]["version_id"] != second["submission"]["version_id"]
    assert first["submission"]["id"] != second["submission"]["id"]
    first_version = await session.get(
        ExamPaperVersion, first["submission"]["version_id"]
    )
    second_version = await session.get(
        ExamPaperVersion, second["submission"]["version_id"]
    )
    first_question = (
        await session.execute(
            select(ExamPaperQuestion).where(
                ExamPaperQuestion.paper_version_id == first_version.id
            )
        )
    ).scalar_one()
    second_question = (
        await session.execute(
            select(ExamPaperQuestion).where(
                ExamPaperQuestion.paper_version_id == second_version.id
            )
        )
    ).scalar_one()
    assert "u-fac-1" in first_question.prompt_text
    assert "u-fac-2" in second_question.prompt_text

    await FinalSelectionService.select(
        session,
        ctx,
        group["id"],
        paper_id=first["candidate"]["id"],
        version_id=first_version.id,
        note=None,
    )

    # The other faculty member's frozen work is untouched.
    await session.refresh(second_version)
    assert second_version.status == "locked"
    assert second_version.content_hash is not None
    assert len(second_version.content_hash) == 64
    second_submission = await session.get(
        ExamPaperSubmission, second["submission"]["id"]
    )
    assert second_submission is not None
    assert second_submission.version_id == second_version.id
    assert "u-fac-2" in second_question.prompt_text

    active = (
        await session.execute(
            select(ExamFinalPaperSelection).where(
                ExamFinalPaperSelection.superseded_at.is_(None)
            )
        )
    ).scalar_one()
    assert active.paper_id == first["candidate"]["id"]
    assert active.version_id == first_version.id
    assert active.submission_id == first["submission"]["id"]


async def test_replacement_preserves_the_old_exact_references(session) -> None:
    ctx = make_ctx()
    group, _exam, _template_row = await _group(session, ctx)
    first = await _submitted_candidate(session, ctx, group["id"], "u-fac-1")
    second = await _submitted_candidate(session, ctx, group["id"], "u-fac-2")

    first_result = await FinalSelectionService.select(
        session,
        ctx,
        group["id"],
        paper_id=first["candidate"]["id"],
        version_id=first["submission"]["version_id"],
        note="first",
    )
    old_id = first_result["current"]["id"]
    await FinalSelectionService.select(
        session,
        ctx,
        group["id"],
        paper_id=second["candidate"]["id"],
        version_id=second["submission"]["version_id"],
        note="second",
    )

    old = await session.get(ExamFinalPaperSelection, old_id)
    assert old is not None
    assert old.paper_id == first["candidate"]["id"]
    assert old.version_id == first["submission"]["version_id"]
    assert old.submission_id == first["submission"]["id"]
    assert old.assignment_id == first["submission"]["assignment_id"]
    assert old.faculty_user_id == "u-fac-1"
    assert old.note == "first"
    assert old.superseded_at is not None

    active = (
        await session.execute(
            select(ExamFinalPaperSelection).where(
                ExamFinalPaperSelection.superseded_at.is_(None)
            )
        )
    ).scalar_one()
    assert active.paper_id == second["candidate"]["id"]
    assert active.note == "second"


async def test_archiving_a_non_selected_candidate_is_allowed(session) -> None:
    ctx = make_ctx()
    group, _exam, _template_row = await _group(session, ctx)
    first = await _submitted_candidate(session, ctx, group["id"], "u-fac-1")
    second = await _submitted_candidate(session, ctx, group["id"], "u-fac-2")
    await FinalSelectionService.select(
        session,
        ctx,
        group["id"],
        paper_id=first["candidate"]["id"],
        version_id=first["submission"]["version_id"],
        note=None,
    )
    archived = await PaperService.archive(
        session, ctx, second["candidate"]["id"]
    )
    assert archived["status"] == "archived"


async def test_purge_never_removes_a_selected_paper(session) -> None:
    ctx = make_ctx()
    group, _exam, _template_row = await _group(session, ctx)
    data = await _submitted_candidate(session, ctx, group["id"], "u-fac-1")
    await FinalSelectionService.select(
        session,
        ctx,
        group["id"],
        paper_id=data["candidate"]["id"],
        version_id=data["submission"]["version_id"],
        note=None,
    )

    # Simulate a legacy row whose retention already elapsed. Trash/archive is
    # blocked at the service layer, so this is the second line of defence.
    paper = await session.get(ExamPaper, data["candidate"]["id"])
    now = datetime.now(UTC)
    paper.deleted_at = now - timedelta(days=60)
    paper.purge_after = now - timedelta(days=1)
    await session.flush()
    assert await PaperService.purge_expired(session, now=now) == 0
    assert await session.get(ExamPaper, paper.id) is not None


async def test_candidate_creation_requires_a_group_template(session) -> None:
    ctx = make_ctx()
    exam = await _examination(session, ctx, name="No Template Exam")
    group = await CandidateService.create_group(
        session,
        ctx,
        examination_id=exam["id"],
        subject_name="No Template Subject",
        subject_code="NT101",
        template_id=None,
    )
    await _faculty(session, "u-fac-nt")
    with pytest.raises(ExamValidationError) as caught:
        await CandidateService.create_candidate(
            session,
            ctx,
            group["id"],
            faculty_user_id="u-fac-nt",
            deadline_at=None,
            token_expires_at=None,
            instructions=None,
        )
    assert caught.value.code == "GROUP_TEMPLATE_REQUIRED"


async def test_clearing_the_selection_keeps_it_as_history(session) -> None:
    ctx = make_ctx()
    group, _exam, _template_row = await _group(session, ctx)
    data = await _submitted_candidate(session, ctx, group["id"], "u-fac-1")
    await FinalSelectionService.select(
        session,
        ctx,
        group["id"],
        paper_id=data["candidate"]["id"],
        version_id=data["submission"]["version_id"],
        note=None,
    )
    cleared = await FinalSelectionService.clear(session, ctx, group["id"])
    assert cleared["current"] is None
    assert len(cleared["history"]) == 1
    assert cleared["history"][0]["superseded_at"] is not None
    assert cleared["history"][0]["paper_id"] == data["candidate"]["id"]
    # An archived former final paper is allowed once it is no longer active.
    await PaperService.archive(session, ctx, data["candidate"]["id"])


# ── Authorization and tenant isolation ─────────────────────────────────────


async def test_faculty_cannot_manage_groups_or_selection(session) -> None:
    ctx = make_ctx()
    group, _exam, _template_row = await _group(session, ctx)
    faculty = make_ctx("u-fac-1", role="faculty", permissions=FACULTY_PERMS)
    with pytest.raises(ExamForbiddenError):
        await CandidateService.list_groups(session, faculty)
    with pytest.raises(ExamForbiddenError):
        await CandidateService.create_candidate(
            session,
            faculty,
            group["id"],
            faculty_user_id="u-fac-1",
            deadline_at=None,
            token_expires_at=None,
            instructions=None,
        )
    with pytest.raises(ExamForbiddenError):
        await FinalSelectionService.get(session, faculty, group["id"])


async def test_another_tenant_cannot_read_or_select_the_group(session) -> None:
    ctx = make_ctx()
    group, _exam, _template_row = await _group(session, ctx)
    data = await _submitted_candidate(session, ctx, group["id"], "u-fac-1")
    await FinalSelectionService.select(
        session,
        ctx,
        group["id"],
        paper_id=data["candidate"]["id"],
        version_id=data["submission"]["version_id"],
        note=None,
    )

    session.add(
        Institution(
            id=OTHER_TENANT, name="Other", code="othx", slug="other-school-x", status="active"
        )
    )
    await session.flush()
    set_tenant_context(TenantContext(tenant_id=OTHER_TENANT, user_id="u-other", role="admin"))
    try:
        other = make_ctx("u-other", institution_id=OTHER_TENANT)
        with pytest.raises(ExamNotFoundError):
            await CandidateService.get_group(session, other, group["id"])
        with pytest.raises(ExamNotFoundError):
            await FinalSelectionService.get(session, other, group["id"])
        with pytest.raises(ExamNotFoundError):
            await FinalSelectionService.select(
                session,
                other,
                group["id"],
                paper_id=data["candidate"]["id"],
                version_id=data["submission"]["version_id"],
                note=None,
            )
        rows = await CandidateService.list_groups(session, other)
        assert rows["items"] == []
    finally:
        set_tenant_context(TenantContext(tenant_id=TENANT, user_id="u-admin", role="admin"))


async def test_group_detail_lists_candidates_and_current_selection(session) -> None:
    ctx = make_ctx()
    group, _exam, _template_row = await _group(session, ctx)
    data = await _submitted_candidate(session, ctx, group["id"], "u-fac-1")
    await FinalSelectionService.select(
        session,
        ctx,
        group["id"],
        paper_id=data["candidate"]["id"],
        version_id=data["submission"]["version_id"],
        note=None,
    )
    detail = await CandidateService.get_group(session, ctx, group["id"])
    assert detail["id"] == group["id"]
    assert len(detail["candidates"]) == 1
    candidate = detail["candidates"][0]
    assert candidate["faculty_user_id"] == "u-fac-1"
    assert candidate["submitted"] is True
    assert candidate["is_selected_final"] is True
    assert detail["final_selection"]["current"]["paper_id"] == data["candidate"]["id"]
