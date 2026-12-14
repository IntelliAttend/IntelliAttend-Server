"""Examination paper management — service, permission and isolation tests.

These exercise the Phase 3 service layer against the real schema (in-memory
SQLite) and the real tenant context. HTTP-level permission gating is pinned
by the permission-mapping tests and by the route manifest; ownership and
state rules are pinned here because that is where they are enforced.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.core.authorization import AuthContext
from app.core.rbac.permissions import PERMISSION_MODULE, Permission
from app.core.rbac.policies import ROLE_PERMISSIONS
from app.core.tenancy.context import TenantContext, set_tenant_context
from app.models.exam_management import (
    Examination,
    ExamPaperAssignment,
    ExamPaperQuestion,
    ExamPaperReview,
    ExamPaperReviewComment,
    ExamPaperSubmission,
    ExamPaperVersion,
    ExamTemplate,
)
from app.models.institution import Institution
from app.models.tenant_audit import TenantAuditEvent
from app.models.user import User
from app.modules.exam_management.errors import (
    ExamConflictError,
    ExamForbiddenError,
    ExamNotFoundError,
    ExamUnprocessableError,
    ExamValidationError,
)
from app.modules.exam_management.permissions import has_any, is_branch
from app.modules.exam_management.schemas import DraftQuestionIn, DraftSave, DraftSectionIn
from app.modules.exam_management.service import (
    AssignmentService,
    ExaminationService,
    PaperService,
    PdfService,
    ReviewService,
    TemplateService,
    hash_assignment_token,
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


_RECENT_AUTH = object()


def make_ctx(
    user_id: str = "u-admin",
    *,
    role: str = "admin",
    institution_id: str = TENANT,
    permissions: list[Permission] | None = None,
    auth_time: int | None | object = _RECENT_AUTH,
) -> AuthContext:
    if auth_time is _RECENT_AUTH:
        auth_time = int(datetime.now(UTC).timestamp())
    return AuthContext(
        uid=user_id,
        user_id=user_id,
        email=f"{user_id}@example.com",
        name=user_id,
        role=role,
        institution_id=institution_id,
        permissions=[p.value for p in (permissions if permissions is not None else ALL_BRANCH)],
        auth_time=auth_time,  # type: ignore[arg-type]
    )


# ── Permission vocabulary ──────────────────────────────────────────────


def test_new_permissions_are_mapped_to_examinations():
    for perm in (
        Permission.EXAM_TEMPLATE_MANAGE,
        Permission.EXAM_PAPER_MANAGE,
        Permission.EXAM_PAPER_ASSIGN,
        Permission.EXAM_PAPER_REVIEW,
        Permission.EXAM_PAPER_CONTRIBUTE,
    ):
        assert PERMISSION_MODULE[perm] == "examinations"


def test_admin_holds_all_branch_permissions_and_faculty_only_contributes():
    admin = set(ROLE_PERMISSIONS["admin"])
    assert {
        Permission.EXAM_TEMPLATE_MANAGE,
        Permission.EXAM_PAPER_MANAGE,
        Permission.EXAM_PAPER_ASSIGN,
        Permission.EXAM_PAPER_REVIEW,
        Permission.EXAM_PAPER_CONTRIBUTE,
    } <= admin

    faculty = set(ROLE_PERMISSIONS["faculty"])
    assert Permission.EXAM_PAPER_CONTRIBUTE in faculty
    assert not {
        Permission.EXAM_TEMPLATE_MANAGE,
        Permission.EXAM_PAPER_MANAGE,
        Permission.EXAM_PAPER_ASSIGN,
        Permission.EXAM_PAPER_REVIEW,
    } & faculty


def test_branch_and_any_of_helpers():
    faculty = make_ctx(role="faculty", permissions=FACULTY_PERMS)
    assert not is_branch(faculty)
    assert has_any(faculty, (Permission.EXAM_PAPER_CONTRIBUTE,))
    branch = make_ctx(permissions=[Permission.EXAM_PAPER_REVIEW])
    assert is_branch(branch)


# ── Templates ──────────────────────────────────────────────────────────


async def _create_template(session, ctx, code: str = "tpl-1"):
    return await TemplateService.create(
        session,
        ctx,
        name="My Template",
        code=code,
        description=None,
        design_json={"page": {"size": "A4"}},
        schema_version=1,
        branding_locked=True,
    )


async def test_template_crud_duplicate_and_system_immutability(session):
    ctx = make_ctx()
    standard = await TemplateService.list(session, institution_id=TENANT)
    assert any(t["is_system"] for t in standard)

    created = await _create_template(session, ctx, "custom-1")
    assert created["is_system"] is False
    assert created["code"] == "custom-1"

    updated = await TemplateService.update(
        session, ctx, created["id"], fields={"name": "Renamed"}
    )
    assert updated["name"] == "Renamed"

    dup = await TemplateService.duplicate(session, ctx, created["id"], name="Copy", code="custom-2")
    assert dup["code"] == "custom-2"
    assert dup["duplicated_from_id"] == created["id"]

    archived = await TemplateService.archive(session, ctx, dup["id"])
    assert archived["status"] == "archived"

    system = next(t for t in standard if t["is_system"])
    with pytest.raises(ExamForbiddenError):
        await TemplateService.update(session, ctx, system["id"], fields={"name": "x"})


async def test_template_create_rejects_duplicate_code(session):
    ctx = make_ctx()
    await _create_template(session, ctx, "dup-code")
    with pytest.raises(ExamConflictError):
        await _create_template(session, ctx, "dup-code")


async def test_template_design_round_trip_and_stale_token(session):
    """The designer's canonical document round-trips, and a stale save is refused."""
    ctx = make_ctx()
    created = await _create_template(session, ctx, "design-round-trip")
    design = {
        "schema": "intelliattend.exam-paper-design",
        "version": 2,
        "page": {
            "size": "A4",
            "orientation": "portrait",
            "margins": {"top": 18, "right": 18, "bottom": 18, "left": 18},
        },
        "header": {"institution": {"name": "MRCET", "details": "Hyderabad"}},
        "footer": {"page_number": {"format": "Page {page} of {pages}"}},
        "body": {"font_size": 11},
    }
    updated = await TemplateService.update(
        session,
        ctx,
        created["id"],
        fields={"design_json": design, "schema_version": 2},
        expected_updated_at=created["updated_at"],
    )
    assert updated["design_json"] == design
    assert updated["schema_version"] == 2

    with pytest.raises(ExamConflictError):
        await TemplateService.update(
            session,
            ctx,
            created["id"],
            fields={"name": "stale"},
            expected_updated_at="2000-01-01T00:00:00+00:00",
        )


# ── Examinations ───────────────────────────────────────────────────────


async def _create_examination(session, ctx, **overrides):
    fields = {
        "name": "Mid Term",
        "category": "mid_term",
        "academic_year": "2026-27",
        "settings_json": {},
    }
    fields.update(overrides)
    return await ExaminationService.create(session, ctx, fields=fields)


async def test_examination_crud_and_archive(session):
    ctx = make_ctx()
    exam = await _create_examination(session, ctx, code="EX1")
    assert exam["category"] == "mid_term"

    listed = await ExaminationService.list(session, academic_year="2026-27")
    assert listed["total"] == 1

    updated = await ExaminationService.update(session, ctx, exam["id"], fields={"semester": "I"})
    assert updated["semester"] == "I"

    archived = await ExaminationService.archive(session, ctx, exam["id"])
    assert archived["status"] == "archived"


async def test_examination_rejects_unknown_course_code_with_a_named_error(session):
    """An unknown code is a 400 that names the field, never an FK 500."""
    ctx = make_ctx()
    with pytest.raises(ExamValidationError) as caught:
        await _create_examination(session, ctx, course_code="R22A6669")

    assert caught.value.code == "COURSE_CODE_NOT_FOUND"
    assert caught.value.status_code == 400
    assert "R22A6669" in caught.value.message
    assert "institution" in caught.value.message

    total = (
        await session.execute(
            select(func.count())
            .select_from(Examination)
            .where(Examination.institution_id == TENANT)
        )
    ).scalar_one()
    assert total == 0


async def test_examination_course_code_must_belong_to_the_callers_institution(session):
    from app.models.department import Course
    from app.models.institution import Institution

    session.add(Course(code="CS101", institution_id=TENANT, name="Intro to CS"))
    session.add(
        Institution(
            id=OTHER_TENANT,
            name="Other School",
            code="other",
            slug="other-school",
            timezone="Asia/Kolkata",
            status="active",
        )
    )
    session.add(Course(code="OTH101", institution_id=OTHER_TENANT, name="Other course"))
    await session.flush()

    ctx = make_ctx()
    exam = await _create_examination(session, ctx, course_code="CS101")
    assert exam["course_code"] == "CS101"

    with pytest.raises(ExamValidationError) as caught:
        await _create_examination(session, ctx, name="Cross tenant", course_code="OTH101")
    assert caught.value.code == "COURSE_CODE_NOT_FOUND"


async def test_examination_update_also_names_an_unknown_course_code(session):
    ctx = make_ctx()
    exam = await _create_examination(session, ctx)
    with pytest.raises(ExamValidationError) as caught:
        await ExaminationService.update(
            session, ctx, exam["id"], fields={"course_code": "R22A6669"}
        )
    assert caught.value.code == "COURSE_CODE_NOT_FOUND"
    assert caught.value.status_code == 400


# ── Papers ─────────────────────────────────────────────────────────────


async def _setup_paper(session, ctx, **exam_overrides):
    await _create_template(session, ctx, "paper-tpl")
    exam = await _create_examination(session, ctx, **exam_overrides)
    paper = await PaperService.create(
        session,
        ctx,
        fields={
            "examination_id": exam["id"],
            "template_id": paper_template_id(await _templates(session)),
            "title": "Mathematics",
            "subject_name": "Mathematics",
        },
    )
    return paper, exam


async def _templates(session):
    return await TemplateService.list(session, institution_id=TENANT)


def paper_template_id(templates):
    return next(t["id"] for t in templates if t["code"] == "paper-tpl")


async def test_paper_creation_generates_permanent_paper_id(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    assert paper["paper_code"].startswith("EXM-")
    assert paper["current_version"]["version_no"] == 1
    assert paper["current_version"]["status"] == "draft"


async def test_paper_id_collision_is_retried(session, monkeypatch):
    ctx = make_ctx()
    first, _ = await _setup_paper(session, ctx)
    existing_code = first["paper_code"]

    codes = iter([existing_code, "EXM-UNIQUE01"])
    monkeypatch.setattr(
        "app.modules.exam_management.service.new_paper_code", lambda: next(codes)
    )
    exam = await _create_examination(session, ctx, name="Second", academic_year="2026-28")
    second = await PaperService.create(
        session,
        ctx,
        fields={
            "examination_id": exam["id"],
            "template_id": paper_template_id(await _templates(session)),
            "title": "Physics",
            "subject_name": "Physics",
        },
    )
    assert second["paper_code"] == "EXM-UNIQUE01"


async def test_draft_save_persists_sections_questions_and_hash(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    payload = DraftSave(
        sections=[
            DraftSectionIn(ref="s1", title="Section A", section_order=1),
            DraftSectionIn(ref="s2", title="Sub A", section_order=2, parent_ref="s1"),
        ],
        questions=[
            DraftQuestionIn(section_ref="s1", question_type="mcq", marks=2, content_json={"text": "2+2"}),
            DraftQuestionIn(section_ref="s2", question_type="descriptive", marks=5),
        ],
    )
    out = await PaperService.save_draft(session, ctx, paper["id"], payload)
    assert out["marks_total"] == 7
    assert out["sections"] == 2
    assert out["questions"] == 2
    assert len(out["content_hash"]) == 64

    detail = await PaperService.get(session, ctx, paper["id"])
    sections = {s["id"]: s for s in detail["sections"]}
    sub = next(s for s in detail["sections"] if s["title"] == "Sub A")
    assert sub["parent_section_id"] is not None
    assert sub["parent_section_id"] in sections
    # Auto numbering per section.
    numbers = [q["question_number"] for q in detail["questions"]]
    assert numbers == ["1", "1"] or all(n.isdigit() for n in numbers)


async def test_draft_save_rejects_marks_above_examination_maximum(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx, settings_json={"max_marks": 5})
    payload = DraftSave(
        questions=[DraftQuestionIn(question_type="descriptive", marks=10)]
    )
    with pytest.raises(ExamValidationError) as exc:
        await PaperService.save_draft(session, ctx, paper["id"], payload)
    assert exc.value.code == "MARKS_EXCEEDED"


async def test_draft_save_rejects_unknown_section_ref(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    payload = DraftSave(
        questions=[DraftQuestionIn(section_ref="nope", question_type="descriptive", marks=1)]
    )
    with pytest.raises(ExamValidationError) as exc:
        await PaperService.save_draft(session, ctx, paper["id"], payload)
    assert exc.value.code == "UNKNOWN_SECTION_REF"


async def test_internal_choice_marks_count_one_alternative(session):
    """Two OR alternatives are one question: the group counts once, not twice."""

    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx, settings_json={"max_marks": 10})
    payload = DraftSave(
        questions=[
            DraftQuestionIn(
                question_type="descriptive", marks=5, choice_group="g1", choice_label="OR"
            ),
            DraftQuestionIn(
                question_type="descriptive", marks=5, choice_group="g1", choice_label="OR"
            ),
            DraftQuestionIn(question_type="descriptive", marks=4),
        ]
    )
    out = await PaperService.save_draft(session, ctx, paper["id"], payload)
    # 5 (one of the alternatives) + 4, never 5 + 5 + 4.
    assert out["marks_total"] == 9

    detail = await PaperService.get(session, ctx, paper["id"])
    assert detail["marks_total"] == 9


async def test_internal_choice_uses_largest_alternative(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    payload = DraftSave(
        questions=[
            DraftQuestionIn(question_type="descriptive", marks=3, choice_group="g1"),
            DraftQuestionIn(question_type="descriptive", marks=7, choice_group="g1"),
        ]
    )
    out = await PaperService.save_draft(session, ctx, paper["id"], payload)
    assert out["marks_total"] == 7


async def test_internal_choice_does_not_let_marks_bypass_maximum(session):
    """Effective marks, not the raw sum, decide the maximum-marks guard."""

    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx, settings_json={"max_marks": 10})
    payload = DraftSave(
        questions=[
            DraftQuestionIn(question_type="descriptive", marks=8, choice_group="g1"),
            DraftQuestionIn(question_type="descriptive", marks=8, choice_group="g1"),
        ]
    )
    out = await PaperService.save_draft(session, ctx, paper["id"], payload)
    assert out["marks_total"] == 8


async def test_branch_can_change_template_but_faculty_cannot(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    second = await _create_template(session, ctx, "paper-tpl-2")

    updated = await PaperService.update(
        session, ctx, paper["id"], fields={"template_id": second["id"]}
    )
    assert updated["template_id"] == second["id"]

    await _add_faculty(session, "u-fac-tpl")
    await AssignmentService.assign(
        session, ctx, paper["id"], faculty_user_id="u-fac-tpl",
        deadline_at=None, token_expires_at=None, instructions=None,
    )
    faculty = make_ctx("u-fac-tpl", role="faculty", permissions=FACULTY_PERMS)
    with pytest.raises(ExamForbiddenError) as exc:
        await PaperService.update(
            session, faculty, paper["id"], fields={"template_id": paper["template_id"]}
        )
    assert exc.value.code == "LAYOUT_LOCKED"


async def test_paper_update_rejects_archived_template(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    archived = await _create_template(session, ctx, "paper-tpl-archived")
    await TemplateService.archive(session, ctx, archived["id"])

    with pytest.raises(ExamValidationError) as exc:
        await PaperService.update(
            session, ctx, paper["id"], fields={"template_id": archived["id"]}
        )
    assert exc.value.code == "TEMPLATE_ARCHIVED"


async def test_draft_optimistic_concurrency(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    first = await PaperService.save_draft(
        session,
        ctx,
        paper["id"],
        DraftSave(questions=[DraftQuestionIn(question_type="descriptive", marks=1)]),
    )
    with pytest.raises(ExamConflictError) as exc:
        await PaperService.save_draft(
            session,
            ctx,
            paper["id"],
            DraftSave(
                questions=[DraftQuestionIn(question_type="descriptive", marks=2)],
                expected_content_hash="deadbeef" * 8,
            ),
        )
    assert exc.value.code == "STALE_DRAFT"

    await PaperService.save_draft(
        session,
        ctx,
        paper["id"],
        DraftSave(
            questions=[DraftQuestionIn(question_type="descriptive", marks=2)],
            expected_content_hash=first["content_hash"],
        ),
    )


async def test_submitted_version_is_immutable(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    await PaperService.save_draft(
        session,
        ctx,
        paper["id"],
        DraftSave(
            questions=[
                DraftQuestionIn(
                    question_type="descriptive",
                    marks=1,
                    prompt_text="Solve 1 + 1",
                )
            ]
        ),
    )
    submitted = await PaperService.submit(session, ctx, paper["id"])
    assert submitted["status"] == "locked"

    with pytest.raises(ExamConflictError):
        await PaperService.save_draft(
            session, ctx, paper["id"], DraftSave(questions=[])
        )
    with pytest.raises(ExamConflictError):
        await PaperService.update(session, ctx, paper["id"], fields={"title": "x"})


async def test_reopen_requires_recent_auth_and_preserves_previous_version(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    await PaperService.save_draft(
        session,
        ctx,
        paper["id"],
        DraftSave(
            questions=[
                DraftQuestionIn(
                    question_type="descriptive",
                    marks=1,
                    prompt_text="Solve 1 + 1",
                )
            ]
        ),
    )
    await PaperService.submit(session, ctx, paper["id"])

    stale = make_ctx(auth_time=int(datetime.now(UTC).timestamp()) - 3600)
    with pytest.raises(ExamForbiddenError) as exc:
        await PaperService.reopen(session, stale, paper["id"])
    assert exc.value.code == "RECENT_AUTH_REQUIRED"

    missing = make_ctx(auth_time=None)
    with pytest.raises(ExamForbiddenError) as exc2:
        await PaperService.reopen(session, missing, paper["id"])
    assert exc2.value.code == "RECENT_AUTH_REQUIRED"

    reopened = await PaperService.reopen(session, ctx, paper["id"])
    assert reopened["current_version"]["version_no"] == 2
    assert reopened["reopened_from_version_no"] == 1
    versions = await PaperService.versions(session, ctx, paper["id"])
    assert {v["version_no"] for v in versions["items"]} == {1, 2}
    locked = next(v for v in versions["items"] if v["version_no"] == 1)
    assert locked["status"] == "locked"


# ── Submission workflow ────────────────────────────────────────────────


async def _faculty_with_assigned_content(
    session,
    ctx,
    *,
    marks: int = 5,
    max_marks: int | None = None,
    question_count: int = 1,
    content: bool = True,
    token_expires_at=None,
):
    overrides = {"settings_json": {"max_marks": max_marks}} if max_marks is not None else {}
    paper, exam = await _setup_paper(session, ctx, **overrides)
    await _add_faculty(session, "u-fac")
    await AssignmentService.assign(
        session,
        ctx,
        paper["id"],
        faculty_user_id="u-fac",
        deadline_at=None,
        token_expires_at=token_expires_at,
        instructions=None,
    )
    faculty = make_ctx("u-fac", role="faculty", permissions=FACULTY_PERMS)
    questions = [
        DraftQuestionIn(
            question_type="descriptive",
            marks=marks,
            prompt_text=f"Question {index + 1}" if content else None,
        )
        for index in range(question_count)
    ]
    await PaperService.save_draft(session, faculty, paper["id"], DraftSave(questions=questions))
    return paper, exam, faculty


async def test_faculty_submits_valid_paper_and_metadata_is_recorded(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _faculty_with_assigned_content(
        session, ctx, marks=5, max_marks=10, question_count=2
    )

    out = await PaperService.submit(session, faculty, paper["id"])
    assert out["status"] == "locked"
    assert out["version_no"] == 1
    assert out["marks_total"] == 10
    assert out["question_count"] == 2
    assert len(out["content_hash"]) == 64

    submission = (
        await session.execute(
            select(ExamPaperSubmission).where(ExamPaperSubmission.paper_id == paper["id"])
        )
    ).scalar_one()
    assert submission.submission_status == "submitted"
    assert submission.submitted_by == "u-fac"
    assert submission.version_id == out["version_id"]
    assert submission.content_hash == out["content_hash"]

    version = (
        await session.execute(
            select(ExamPaperVersion).where(ExamPaperVersion.id == submission.version_id)
        )
    ).scalar_one()
    assert version.status == "locked"
    assert version.content_snapshot is not None

    refreshed = await PaperService._get(session, paper["id"])
    assert refreshed.status == "locked"

    assignment = (
        await session.execute(
            select(ExamPaperAssignment).where(ExamPaperAssignment.paper_id == paper["id"])
        )
    ).scalar_one()
    assert assignment.status == "completed"


async def test_empty_paper_is_rejected_on_submit(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    await _add_faculty(session, "u-fac")
    await AssignmentService.assign(
        session, ctx, paper["id"], faculty_user_id="u-fac",
        deadline_at=None, token_expires_at=None, instructions=None,
    )
    faculty = make_ctx("u-fac", role="faculty", permissions=FACULTY_PERMS)
    with pytest.raises(ExamValidationError) as exc:
        await PaperService.submit(session, faculty, paper["id"])
    assert exc.value.code == "EMPTY_PAPER"


async def test_missing_question_content_is_rejected_on_submit(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _faculty_with_assigned_content(
        session, ctx, marks=1, content=False
    )
    with pytest.raises(ExamValidationError) as exc:
        await PaperService.submit(session, faculty, paper["id"])
    assert exc.value.code == "QUESTION_CONTENT_REQUIRED"


async def test_option_only_question_submits_without_a_statement(session):
    """An MCQ seeded as options-only is valid content, not an empty question."""

    ctx = make_ctx()
    paper, _exam = await _setup_paper(session, ctx)
    await _add_faculty(session, "u-fac")
    await AssignmentService.assign(
        session, ctx, paper["id"], faculty_user_id="u-fac",
        deadline_at=None, token_expires_at=None, instructions=None,
    )
    faculty = make_ctx("u-fac", role="faculty", permissions=FACULTY_PERMS)
    question = DraftQuestionIn(
        question_type="mcq",
        marks=1,
        options_json=[
            {"text": "True", "is_correct": True},
            {"text": "False", "is_correct": False},
        ],
    )
    await PaperService.save_draft(
        session, faculty, paper["id"], DraftSave(questions=[question])
    )
    out = await PaperService.submit(session, faculty, paper["id"])
    assert out["status"] == "locked"


async def test_negative_marks_rejected_on_submit(session):
    """Marks are non-negative at every layer: schema, DB check and service."""

    from pydantic import ValidationError
    from sqlalchemy.exc import IntegrityError

    ctx = make_ctx()
    paper, _exam, faculty = await _faculty_with_assigned_content(session, ctx, marks=1)
    with pytest.raises(ValidationError):
        DraftQuestionIn(question_type="descriptive", marks=-1, prompt_text="x")
    # The DB check constraint blocks a negative value even if it bypasses the
    # schema, so a persisted question can never carry sub-zero marks.
    question = await session.execute(
        select(ExamPaperQuestion).where(
            ExamPaperQuestion.paper_version_id == paper["current_version"]["id"]
        )
    )
    row = question.scalars().first()
    row.marks = -1
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()


async def test_total_must_match_examination_maximum(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _faculty_with_assigned_content(
        session, ctx, marks=5, max_marks=20, question_count=1
    )
    with pytest.raises(ExamValidationError) as exc:
        await PaperService.submit(session, faculty, paper["id"])
    assert exc.value.code == "MARKS_MISMATCH"


async def test_internal_choice_total_is_validated_by_effective_marks(session):
    ctx = make_ctx()
    paper, _exam = await _setup_paper(session, ctx, settings_json={"max_marks": 7})
    await _add_faculty(session, "u-fac")
    await AssignmentService.assign(
        session, ctx, paper["id"], faculty_user_id="u-fac",
        deadline_at=None, token_expires_at=None, instructions=None,
    )
    faculty = make_ctx("u-fac", role="faculty", permissions=FACULTY_PERMS)
    await PaperService.save_draft(
        session,
        faculty,
        paper["id"],
        DraftSave(
            questions=[
                DraftQuestionIn(
                    question_type="descriptive", marks=3,
                    choice_group="g1", prompt_text="Option A",
                ),
                DraftQuestionIn(
                    question_type="descriptive", marks=7,
                    choice_group="g1", prompt_text="Option B",
                ),
            ]
        ),
    )
    # Effective total is 7 (largest alternative), which matches the maximum.
    out = await PaperService.submit(session, faculty, paper["id"])
    assert out["marks_total"] == 7


async def test_duplicate_submission_is_rejected(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _faculty_with_assigned_content(
        session, ctx, marks=1, max_marks=1
    )
    await PaperService.submit(session, faculty, paper["id"])
    with pytest.raises(ExamConflictError) as exc:
        await PaperService.submit(session, faculty, paper["id"])
    assert exc.value.code == "PAPER_ALREADY_SUBMITTED"

    count = (
        await session.execute(
            select(func.count()).select_from(ExamPaperSubmission).where(
                ExamPaperSubmission.paper_id == paper["id"]
            )
        )
    ).scalar_one()
    assert count == 1


async def test_submitted_snapshot_is_not_overwritten_by_later_state(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _faculty_with_assigned_content(
        session, ctx, marks=4, max_marks=4
    )
    await PaperService.submit(session, faculty, paper["id"])
    submission = (
        await session.execute(
            select(ExamPaperSubmission).where(ExamPaperSubmission.paper_id == paper["id"])
        )
    ).scalar_one()
    snapshot = submission.content_snapshot
    hash_before = submission.content_hash

    with pytest.raises(ExamConflictError):
        await PaperService.save_draft(session, faculty, paper["id"], DraftSave(questions=[]))

    await session.refresh(submission)
    assert submission.content_snapshot == snapshot
    assert submission.content_hash == hash_before


async def test_faculty_cannot_see_content_of_submitted_paper(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _faculty_with_assigned_content(
        session, ctx, marks=2, max_marks=2
    )
    await PaperService.submit(session, faculty, paper["id"])

    detail = await PaperService.get(session, faculty, paper["id"])
    assert detail["content_available"] is False
    assert detail["questions"] == []
    assert detail["sections"] == []
    assert detail["marks_total"] == 2
    assert detail["question_count"] == 1
    assert detail["submission"]["submission_status"] == "submitted"

    version_id = detail["version"]["id"]
    version_detail = await PaperService.version_detail(
        session, faculty, paper["id"], version_id
    )
    assert version_detail["content_available"] is False
    assert version_detail["questions"] == []

    # Branch keeps read access to the frozen content for review.
    branch = await PaperService.get(session, ctx, paper["id"])
    assert branch["content_available"] is True
    assert len(branch["questions"]) == 1


async def test_revoked_or_expired_assignment_cannot_submit(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _faculty_with_assigned_content(
        session, ctx, marks=1, max_marks=1
    )
    assignment = (
        await session.execute(
            select(ExamPaperAssignment).where(ExamPaperAssignment.paper_id == paper["id"])
        )
    ).scalar_one()
    assignment.status = "revoked"
    assignment.revoked_at = datetime.now(UTC)
    await session.flush()
    with pytest.raises(ExamNotFoundError):
        await PaperService.submit(session, faculty, paper["id"])


async def test_unassigned_faculty_cannot_submit_another_paper(session):
    ctx = make_ctx()
    paper, _exam, _ = await _faculty_with_assigned_content(session, ctx, marks=1, max_marks=1)
    other = make_ctx("u-other", role="faculty", permissions=FACULTY_PERMS)
    with pytest.raises(ExamNotFoundError):
        await PaperService.submit(session, other, paper["id"])


async def test_submission_audit_has_no_content_or_hash_leak(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _faculty_with_assigned_content(
        session, ctx, marks=1, max_marks=1
    )
    await PaperService.submit(session, faculty, paper["id"])
    details = (
        await session.execute(
            select(TenantAuditEvent.detail).where(
                TenantAuditEvent.institution_id == TENANT,
                TenantAuditEvent.action == "EXAM_PAPER_SUBMITTED",
            )
        )
    ).scalars().all()
    assert details, "a submission audit event must exist"
    blob = str(details)
    assert "Question 1" not in blob
    assert "content_hash" not in blob


async def test_branch_submission_visibility_lists_submitted_state(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _faculty_with_assigned_content(
        session, ctx, marks=1, max_marks=1
    )
    await PaperService.submit(session, faculty, paper["id"])
    listing = await AssignmentService.list_for_paper(session, paper["id"])
    item = listing["items"][0]
    assert item["submitted"] is True
    assert item["submission_status"] == "submitted"
    assert item["version_no"] == 1
    assert item["submitted_at"]


async def test_second_submission_row_for_version_is_blocked(session):
    """The DB unique constraint is the last line of defence against doubles."""

    from sqlalchemy.exc import IntegrityError

    ctx = make_ctx()
    paper, _exam, faculty = await _faculty_with_assigned_content(
        session, ctx, marks=1, max_marks=1
    )
    out = await PaperService.submit(session, faculty, paper["id"])
    duplicate = ExamPaperSubmission(
        institution_id=TENANT,
        paper_id=paper["id"],
        version_id=out["version_id"],
        submitted_by="u-fac",
        submission_status="submitted",
        content_hash=out["content_hash"],
        content_snapshot={},
    )
    session.add(duplicate)
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()


async def test_parent_passage_without_own_text_can_be_submitted(session):
    """A grouping question may have no text of its own when a subquestion does."""

    ctx = make_ctx()
    paper, _exam = await _setup_paper(session, ctx, settings_json={"max_marks": 2})
    await _add_faculty(session, "u-fac")
    await AssignmentService.assign(
        session, ctx, paper["id"], faculty_user_id="u-fac",
        deadline_at=None, token_expires_at=None, instructions=None,
    )
    faculty = make_ctx("u-fac", role="faculty", permissions=FACULTY_PERMS)
    await PaperService.save_draft(
        session,
        faculty,
        paper["id"],
        DraftSave(
            questions=[
                DraftQuestionIn(
                    question_type="descriptive", marks=0,
                    content_json={"_ia": {"client_ref": "p1"}},
                ),
                DraftQuestionIn(
                    question_type="descriptive", marks=2,
                    prompt_text="Sub-part (a)",
                    content_json={"_ia": {"client_ref": "c1", "parent_ref": "p1"}},
                ),
            ]
        ),
    )
    out = await PaperService.submit(session, faculty, paper["id"])
    assert out["status"] == "locked"


# ── Reopen workflow ────────────────────────────────────────────────────


async def _submitted_faculty_paper(session, ctx, **kwargs):
    paper, exam, faculty = await _faculty_with_assigned_content(session, ctx, **kwargs)
    await PaperService.submit(session, faculty, paper["id"])
    return paper, exam, faculty


async def test_reopen_within_five_minutes_creates_editable_draft(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _submitted_faculty_paper(
        session, ctx, marks=5, max_marks=5
    )
    reopened = await PaperService.reopen(session, faculty, paper["id"])
    assert reopened["id"] == paper["id"]
    assert reopened["current_version"]["version_no"] == 2
    assert reopened["current_version"]["status"] == "draft"
    assert reopened["reopened_from_version_no"] == 1

    # The new draft is editable and its content was seeded from version 1.
    detail = await PaperService.get(session, faculty, paper["id"])
    assert detail["content_available"] is True
    assert detail["version"]["version_no"] == 2
    assert len(detail["questions"]) == 1
    assert detail["previous_submission"]["version_no"] == 1
    out = await PaperService.save_draft(
        session,
        faculty,
        paper["id"],
        DraftSave(
            questions=[
                DraftQuestionIn(
                    question_type="descriptive", marks=5, prompt_text="Revised question"
                )
            ]
        ),
    )
    assert out["version_no"] == 2
    assert out["marks_total"] == 5


async def test_reopen_rejects_stale_future_and_missing_auth_time(session):
    ctx = make_ctx()
    paper, _exam, _faculty = await _submitted_faculty_paper(
        session, ctx, marks=1, max_marks=1
    )
    now = int(datetime.now(UTC).timestamp())
    cases = {
        "stale": now - 301,
        "missing": None,
        "future": now + 3600,
    }
    for label, value in cases.items():
        faculty = make_ctx("u-fac", role="faculty", permissions=FACULTY_PERMS, auth_time=value)
        with pytest.raises(ExamForbiddenError) as exc:
            await PaperService.reopen(session, faculty, paper["id"])
        assert exc.value.code == "RECENT_AUTH_REQUIRED", label


async def test_reopen_preserves_submitted_version_and_submission(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _submitted_faculty_paper(
        session, ctx, marks=3, max_marks=3
    )
    submission = (
        await session.execute(
            select(ExamPaperSubmission).where(ExamPaperSubmission.paper_id == paper["id"])
        )
    ).scalar_one()
    version_one = (
        await session.execute(
            select(ExamPaperVersion).where(ExamPaperVersion.version_no == 1)
        )
    ).scalar_one()
    snapshot_before = version_one.content_snapshot
    submission_before = submission.content_snapshot

    await PaperService.reopen(session, faculty, paper["id"])

    await session.refresh(version_one)
    await session.refresh(submission)
    assert version_one.status == "locked"
    assert version_one.content_snapshot == snapshot_before
    assert submission.content_snapshot == submission_before
    assert submission.version_id == version_one.id

    # Faculty cannot edit version 1's content through the version API.
    v1_detail = await PaperService.version_detail(session, faculty, paper["id"], version_one.id)
    assert v1_detail["content_available"] is False
    assert v1_detail["questions"] == []


async def test_second_reopen_does_not_create_another_draft(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _submitted_faculty_paper(
        session, ctx, marks=1, max_marks=1
    )
    await PaperService.reopen(session, faculty, paper["id"])
    with pytest.raises(ExamConflictError) as exc:
        await PaperService.reopen(session, faculty, paper["id"])
    assert exc.value.code == "PAPER_ALREADY_DRAFT"
    drafts = (
        await session.execute(
            select(ExamPaperVersion).where(
                ExamPaperVersion.paper_id == paper["id"],
                ExamPaperVersion.status == "draft",
            )
        )
    ).scalars().all()
    assert len(drafts) == 1


async def test_other_faculty_cannot_reopen(session):
    ctx = make_ctx()
    paper, _exam, _faculty = await _submitted_faculty_paper(
        session, ctx, marks=1, max_marks=1
    )
    other = make_ctx("u-other", role="faculty", permissions=FACULTY_PERMS)
    with pytest.raises(ExamNotFoundError):
        await PaperService.reopen(session, other, paper["id"])


async def test_revoked_assignment_cannot_reopen(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _submitted_faculty_paper(
        session, ctx, marks=1, max_marks=1
    )
    assignment = (
        await session.execute(
            select(ExamPaperAssignment).where(ExamPaperAssignment.paper_id == paper["id"])
        )
    ).scalar_one()
    assignment.status = "revoked"
    assignment.revoked_at = datetime.now(UTC)
    await session.flush()
    with pytest.raises(ExamNotFoundError):
        await PaperService.reopen(session, faculty, paper["id"])


async def test_reopen_cross_institution_rejected(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _submitted_faculty_paper(
        session, ctx, marks=1, max_marks=1
    )
    session.add(
        Institution(id=OTHER_TENANT, name="Other", code="oth3", slug="other-school-3", status="active")
    )
    await session.flush()
    set_tenant_context(TenantContext(tenant_id=OTHER_TENANT, user_id="x", role="admin"))
    try:
        other = make_ctx("u-other", institution_id=OTHER_TENANT)
        with pytest.raises(ExamNotFoundError):
            await PaperService.reopen(session, other, paper["id"])
    finally:
        set_tenant_context(TenantContext(tenant_id=TENANT, user_id="u-admin", role="admin"))


async def test_reopened_draft_preserves_subsections(session):
    ctx = make_ctx()
    paper, _exam = await _setup_paper(session, ctx, settings_json={"max_marks": 2})
    await _add_faculty(session, "u-fac")
    await AssignmentService.assign(
        session, ctx, paper["id"], faculty_user_id="u-fac",
        deadline_at=None, token_expires_at=None, instructions=None,
    )
    faculty = make_ctx("u-fac", role="faculty", permissions=FACULTY_PERMS)
    await PaperService.save_draft(
        session,
        faculty,
        paper["id"],
        DraftSave(
            sections=[
                DraftSectionIn(ref="s1", title="Section A", section_order=1),
                DraftSectionIn(ref="s2", title="Sub A", section_order=2, parent_ref="s1"),
            ],
            questions=[
                DraftQuestionIn(
                    section_ref="s2", question_type="descriptive", marks=2, prompt_text="Q"
                )
            ],
        ),
    )
    await PaperService.submit(session, faculty, paper["id"])
    await PaperService.reopen(session, faculty, paper["id"])
    detail = await PaperService.get(session, faculty, paper["id"])
    sub = next(s for s in detail["sections"] if s["title"] == "Sub A")
    assert sub["parent_section_id"] is not None
    assert sub["parent_section_id"] in {s["id"] for s in detail["sections"]}


async def test_reopened_draft_can_be_resubmitted(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _submitted_faculty_paper(
        session, ctx, marks=4, max_marks=4
    )
    await PaperService.reopen(session, faculty, paper["id"])
    await PaperService.save_draft(
        session,
        faculty,
        paper["id"],
        DraftSave(
            questions=[
                DraftQuestionIn(question_type="descriptive", marks=4, prompt_text="Resubmitted")
            ]
        ),
    )
    out = await PaperService.submit(session, faculty, paper["id"])
    assert out["version_no"] == 2
    assert out["status"] == "locked"

    submissions = (
        await session.execute(
            select(ExamPaperSubmission).where(ExamPaperSubmission.paper_id == paper["id"])
        )
    ).scalars().all()
    assert {s.version_id for s in submissions} == {
        v.id
        for v in (
            await session.execute(
                select(ExamPaperVersion).where(ExamPaperVersion.paper_id == paper["id"])
            )
        ).scalars().all()
        if v.status == "locked"
    }

    # v2 is now metadata-only for faculty again.
    detail = await PaperService.get(session, faculty, paper["id"])
    assert detail["content_available"] is False
    assert detail["version"]["version_no"] == 2


async def test_reopen_audit_has_no_content(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _submitted_faculty_paper(
        session, ctx, marks=1, max_marks=1
    )
    await PaperService.reopen(session, faculty, paper["id"])
    details = (
        await session.execute(
            select(TenantAuditEvent.detail).where(
                TenantAuditEvent.institution_id == TENANT,
                TenantAuditEvent.action == "EXAM_PAPER_REOPENED",
            )
        )
    ).scalars().all()
    assert details
    blob = str(details)
    assert "Question" not in blob
    assert "content_hash" not in blob


# ── Assignments ────────────────────────────────────────────────────────
async def _add_faculty(session, user_id: str, institution_id: str = TENANT) -> User:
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


async def test_assignment_stores_only_token_hash(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    await _add_faculty(session, "u-fac")

    out = await AssignmentService.assign(
        session,
        ctx,
        paper["id"],
        faculty_user_id="u-fac",
        deadline_at=None,
        token_expires_at=None,
        instructions="Please prepare",
    )
    raw = out["assignment_token"]
    assert raw and len(raw) > 20
    assert "assignment_token_hash" not in out

    row = (
        await session.execute(
            select(ExamPaperAssignment).where(ExamPaperAssignment.id == out["id"])
        )
    ).scalar_one()
    assert row.assignment_token_hash == hashlib.sha256(raw.encode()).hexdigest()
    assert row.assignment_token_hash != raw


async def test_assignment_accept_expiry_and_revocation(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    await _add_faculty(session, "u-fac")
    faculty_ctx = make_ctx("u-fac", role="faculty", permissions=FACULTY_PERMS)

    out = await AssignmentService.assign(
        session,
        ctx,
        paper["id"],
        faculty_user_id="u-fac",
        deadline_at=None,
        token_expires_at=datetime.now(UTC) + timedelta(days=1),
        instructions=None,
    )
    accepted = await AssignmentService.accept(
        session, faculty_ctx, out["id"], token=out["assignment_token"]
    )
    assert accepted["status"] == "accepted"

    with pytest.raises(ExamForbiddenError):
        await AssignmentService.accept(session, faculty_ctx, out["id"], token="wrong-secret")

    # Expired link is refused, without a fresh assignment.
    paper2, _ = await _setup_paper2(session, ctx)
    expired = await AssignmentService.assign(
        session,
        ctx,
        paper2["id"],
        faculty_user_id="u-fac",
        deadline_at=None,
        token_expires_at=datetime.now(UTC) - timedelta(seconds=1),
        instructions=None,
    )
    with pytest.raises(ExamForbiddenError) as exc:
        await AssignmentService.accept(session, faculty_ctx, expired["id"], token=None)
    assert exc.value.code == "ASSIGNMENT_EXPIRED"

    # Revoked link is refused (reusing the expired row, now re-armed).
    revoked = await AssignmentService.assign(
        session,
        ctx,
        paper2["id"],
        faculty_user_id="u-fac",
        deadline_at=None,
        token_expires_at=None,
        instructions=None,
    )
    await AssignmentService.revoke(session, ctx, revoked["id"])
    with pytest.raises(ExamForbiddenError) as exc2:
        await AssignmentService.accept(session, faculty_ctx, revoked["id"], token=None)
    assert exc2.value.code == "ASSIGNMENT_REVOKED"


async def _setup_paper2(session, ctx):
    exam = await _create_examination(session, ctx, name="Second exam", academic_year="2027-28")
    paper = await PaperService.create(
        session,
        ctx,
        fields={
            "examination_id": exam["id"],
            "template_id": paper_template_id(await _templates(session)),
            "title": "Chemistry",
            "subject_name": "Chemistry",
        },
    )
    return paper, exam


async def test_faculty_cannot_read_or_edit_another_faculty_paper(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    await _add_faculty(session, "u-fac-a")
    await _add_faculty(session, "u-fac-b")
    await AssignmentService.assign(
        session, ctx, paper["id"], faculty_user_id="u-fac-a",
        deadline_at=None, token_expires_at=None, instructions=None,
    )
    other = make_ctx("u-fac-b", role="faculty", permissions=FACULTY_PERMS)
    with pytest.raises(ExamNotFoundError):
        await PaperService.get(session, other, paper["id"])
    with pytest.raises(ExamNotFoundError):
        await PaperService.save_draft(
            session, other, paper["id"], DraftSave(questions=[])
        )


async def test_faculty_cannot_change_layout_but_can_save_own_draft(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    await _add_faculty(session, "u-fac")
    await AssignmentService.assign(
        session, ctx, paper["id"], faculty_user_id="u-fac",
        deadline_at=None, token_expires_at=None, instructions=None,
    )
    faculty = make_ctx("u-fac", role="faculty", permissions=FACULTY_PERMS)

    with pytest.raises(ExamForbiddenError) as exc:
        await PaperService.update(session, faculty, paper["id"], fields={"paper_size": "A3"})
    assert exc.value.code == "LAYOUT_LOCKED"

    saved = await PaperService.save_draft(
        session,
        faculty,
        paper["id"],
        DraftSave(questions=[DraftQuestionIn(question_type="descriptive", marks=3)]),
    )
    assert saved["marks_total"] == 3


async def test_expired_assignment_denies_paper_access(session):
    """An expired assignment is not a valid grant, even for its own faculty."""

    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    await _add_faculty(session, "u-fac")
    await AssignmentService.assign(
        session,
        ctx,
        paper["id"],
        faculty_user_id="u-fac",
        deadline_at=None,
        token_expires_at=datetime.now(UTC) - timedelta(seconds=1),
        instructions=None,
    )
    faculty = make_ctx("u-fac", role="faculty", permissions=FACULTY_PERMS)
    with pytest.raises(ExamNotFoundError):
        await PaperService.get(session, faculty, paper["id"])
    with pytest.raises(ExamNotFoundError):
        await PaperService.save_draft(session, faculty, paper["id"], DraftSave(questions=[]))


async def test_reissue_link_rotates_token_and_invalidates_old(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    await _add_faculty(session, "u-fac")
    faculty = make_ctx("u-fac", role="faculty", permissions=FACULTY_PERMS)

    original = await AssignmentService.assign(
        session,
        ctx,
        paper["id"],
        faculty_user_id="u-fac",
        deadline_at=None,
        token_expires_at=datetime.now(UTC) + timedelta(days=1),
        instructions=None,
    )
    reissued = await AssignmentService.reissue_link(
        session,
        ctx,
        original["id"],
        token_expires_at=datetime.now(UTC) + timedelta(days=2),
    )
    assert reissued["assignment_token"] != original["assignment_token"]

    row = (
        await session.execute(
            select(ExamPaperAssignment).where(ExamPaperAssignment.id == original["id"])
        )
    ).scalar_one()
    assert row.assignment_token_hash == hashlib.sha256(
        reissued["assignment_token"].encode()
    ).hexdigest()

    # The superseded token no longer works; only the reissued one does.
    with pytest.raises(ExamForbiddenError) as exc:
        await AssignmentService.accept(
            session, faculty, original["id"], token=original["assignment_token"]
        )
    assert exc.value.code == "INVALID_ASSIGNMENT_TOKEN"
    accepted = await AssignmentService.accept(
        session, faculty, original["id"], token=reissued["assignment_token"]
    )
    assert accepted["status"] == "accepted"


async def test_reissue_is_refused_for_accepted_and_revoked_links(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    await _add_faculty(session, "u-fac")
    faculty = make_ctx("u-fac", role="faculty", permissions=FACULTY_PERMS)

    out = await AssignmentService.assign(
        session, ctx, paper["id"], faculty_user_id="u-fac",
        deadline_at=None, token_expires_at=None, instructions=None,
    )
    await AssignmentService.accept(session, faculty, out["id"], token=out["assignment_token"])
    with pytest.raises(ExamConflictError) as exc:
        await AssignmentService.reissue_link(session, ctx, out["id"], token_expires_at=None)
    assert exc.value.code == "ASSIGNMENT_NOT_REISSUABLE"

    await AssignmentService.revoke(session, ctx, out["id"])
    with pytest.raises(ExamConflictError) as exc2:
        await AssignmentService.reissue_link(session, ctx, out["id"], token_expires_at=None)
    assert exc2.value.code == "ASSIGNMENT_REVOKED"


async def test_assignment_list_carries_paper_and_examination_labels(session):
    ctx = make_ctx()
    paper, exam = await _setup_paper(session, ctx)
    await _add_faculty(session, "u-fac")
    await AssignmentService.assign(
        session, ctx, paper["id"], faculty_user_id="u-fac",
        deadline_at=None, token_expires_at=None, instructions=None,
    )
    faculty = make_ctx("u-fac", role="faculty", permissions=FACULTY_PERMS)
    listing = await AssignmentService.list_for_faculty(session, faculty)
    assert len(listing["items"]) == 1
    item = listing["items"][0]
    assert item["paper_id"] == paper["id"]
    assert item["paper_title"] == "Mathematics"
    assert item["examination_name"] == exam["name"]


async def test_cross_institution_assignment_is_not_visible(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    await _add_faculty(session, "u-fac")
    out = await AssignmentService.assign(
        session, ctx, paper["id"], faculty_user_id="u-fac",
        deadline_at=None, token_expires_at=None, instructions=None,
    )
    session.add(
        Institution(id=OTHER_TENANT, name="Other", code="oth2", slug="other-school-2", status="active")
    )
    await session.flush()
    set_tenant_context(TenantContext(tenant_id=OTHER_TENANT, user_id="x", role="admin"))
    try:
        with pytest.raises(ExamNotFoundError):
            await AssignmentService.get(session, make_ctx("x", institution_id=OTHER_TENANT), out["id"])
    finally:
        set_tenant_context(TenantContext(tenant_id=TENANT, user_id="u-admin", role="admin"))


# ── Tenant isolation ───────────────────────────────────────────────────


async def test_cross_institution_access_is_not_found(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    template_id = paper["template_id"]
    session.add(
        Institution(id=OTHER_TENANT, name="Other", code="oth", slug="other-school", status="active")
    )
    await session.flush()
    set_tenant_context(TenantContext(tenant_id=OTHER_TENANT, user_id="x", role="admin"))
    try:
        with pytest.raises(ExamNotFoundError):
            await PaperService.get(session, make_ctx("x", institution_id=OTHER_TENANT), paper["id"])
        with pytest.raises(ExamNotFoundError):
            await TemplateService.get(session, template_id)
    finally:
        set_tenant_context(TenantContext(tenant_id=TENANT, user_id="u-admin", role="admin"))


async def test_custom_templates_stay_within_their_institution(session):
    ctx = make_ctx()
    await _create_template(session, ctx, "tenant-a-only")

    tenant_a_codes = {t["code"] for t in await TemplateService.list(session, institution_id=TENANT)}
    assert "tenant-a-only" in tenant_a_codes

    set_tenant_context(TenantContext(tenant_id=OTHER_TENANT, user_id="x", role="admin"))
    try:
        tenant_b = await TemplateService.list(session, institution_id=OTHER_TENANT)
    finally:
        set_tenant_context(TenantContext(tenant_id=TENANT, user_id="u-admin", role="admin"))
    tenant_b_codes = {t["code"] for t in tenant_b}
    assert "tenant-a-only" not in tenant_b_codes
    # System starters are materialised per institution and available everywhere.
    assert any(t["is_system"] for t in tenant_b)


async def test_large_draft_saves_and_reads_within_a_sane_budget(session):
    import time

    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    sections = [
        DraftSectionIn(
            ref=f"s{i}",
            title=f"Section {i}",
            section_order=i,
            metadata_json={
                "attempt_policy": "all",
                "marks_per_question": 1,
            },
        )
        for i in range(1, 6)
    ]
    questions = [
        DraftQuestionIn(
            section_ref=f"s{(i % 5) + 1}",
            question_type="descriptive",
            marks=1,
            content_json={
                "type": "doc",
                "content": [
                    {"type": "paragraph", "content": [{"type": "text", "text": f"Large question {i}"}]}
                ],
            },
        )
        for i in range(1, 301)
    ]

    started = time.monotonic()
    saved = await PaperService.save_draft(
        session, ctx, paper["id"], DraftSave(sections=sections, questions=questions)
    )
    save_seconds = time.monotonic() - started

    started = time.monotonic()
    detail = await PaperService.get(session, ctx, paper["id"])
    read_seconds = time.monotonic() - started

    assert saved["questions"] == 300
    assert saved["marks_total"] == 300
    assert len(detail["questions"]) == 300
    assert save_seconds < 20.0, f"300-question save took {save_seconds:.2f}s"
    assert read_seconds < 10.0, f"300-question read took {read_seconds:.2f}s"


async def test_pdf_endpoints_are_branch_only_and_tenant_scoped(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)

    faculty = make_ctx("u-fac", role="faculty", permissions=FACULTY_PERMS)
    with pytest.raises(ExamForbiddenError):
        await PdfService.list_for_paper(session, faculty, paper["id"])

    session.add(
        Institution(id=OTHER_TENANT, name="Other", code="oth3", slug="other-school-3", status="active")
    )
    await session.flush()
    other = make_ctx("x", institution_id=OTHER_TENANT)
    set_tenant_context(TenantContext(tenant_id=OTHER_TENANT, user_id="x", role="admin"))
    try:
        with pytest.raises(ExamNotFoundError):
            await PdfService.list_for_paper(session, other, paper["id"])
        with pytest.raises(ExamNotFoundError):
            await PdfService.get(session, other, paper["id"], "any-pdf-id")
    finally:
        set_tenant_context(TenantContext(tenant_id=TENANT, user_id="u-admin", role="admin"))


# ── Audit ──────────────────────────────────────────────────────────────


async def test_important_transitions_write_tenant_audit(session):
    ctx = make_ctx()
    await _create_template(session, ctx, "audit-tpl")
    await _create_examination(session, ctx, name="Audit exam", academic_year="2026-27")
    paper, _ = await _setup_paper(session, ctx)
    await _add_faculty(session, "u-fac")
    await AssignmentService.assign(
        session, ctx, paper["id"], faculty_user_id="u-fac",
        deadline_at=None, token_expires_at=None, instructions=None,
    )

    actions = set(
        (
            await session.execute(
                select(TenantAuditEvent.action).where(TenantAuditEvent.institution_id == TENANT)
            )
        ).scalars().all()
    )
    assert {
        "EXAM_TEMPLATE_CREATED",
        "EXAMINATION_CREATED",
        "EXAM_PAPER_CREATED",
        "EXAM_ASSIGNMENT_CREATED",
    } <= actions


async def test_audit_never_contains_question_or_token_content(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    await _add_faculty(session, "u-fac")
    out = await AssignmentService.assign(
        session, ctx, paper["id"], faculty_user_id="u-fac",
        deadline_at=None, token_expires_at=None, instructions=None,
    )
    await PaperService.save_draft(
        session,
        ctx,
        paper["id"],
        DraftSave(questions=[DraftQuestionIn(question_type="descriptive", marks=1, prompt_text="SECRET-QUESTION")]),
    )
    details = (
        await session.execute(
            select(TenantAuditEvent.detail).where(TenantAuditEvent.institution_id == TENANT)
        )
    ).scalars().all()
    blob = str(details)
    assert "SECRET-QUESTION" not in blob
    assert out["assignment_token"] not in blob


# ── Custom Exam Branch (exam_cell) role ────────────────────────────────


async def _seed_custom_role(session, role_key: str, permissions: list[Permission]) -> None:
    from app.models.institution_role import (
        InstitutionRole,
        InstitutionRolePermission,
        UserRole,
    )

    user_id = f"u-{role_key}"
    await _add_faculty(session, user_id)
    session.add(
        InstitutionRole(
            institution_id=TENANT,
            role_key=role_key,
            name=role_key,
            scope_class="institution",
            use_static_floor=False,
            is_active=True,
        )
    )
    for perm in permissions:
        session.add(
            InstitutionRolePermission(
                institution_id=TENANT,
                role_key=role_key,
                permission=perm.value,
                allowed=True,
            )
        )
    session.add(
        UserRole(id=f"ur-{role_key}", user_id=user_id, institution_id=TENANT, role_key=role_key)
    )
    await session.flush()


async def test_custom_exam_cell_role_gets_branch_permissions(session):
    from app.core.tenancy.access import resolve_access

    await _seed_custom_role(session, "exam_cell", ALL_BRANCH)
    access = await resolve_access(
        user_id="u-exam_cell",
        role="faculty",
        institution_id=TENANT,
        modules=frozenset({"examinations"}),
        session=session,
    )
    assert access.has(Permission.EXAM_PAPER_MANAGE)
    assert access.has(Permission.EXAM_PAPER_ASSIGN)
    assert access.has(Permission.EXAM_TEMPLATE_MANAGE)
    assert not access.has(Permission.EXAM_PAPER_CONTRIBUTE)


async def test_custom_faculty_role_gets_only_contribution(session):
    from app.core.tenancy.access import resolve_access

    await _seed_custom_role(session, "paper_writer", FACULTY_PERMS)
    access = await resolve_access(
        user_id="u-paper_writer",
        role="faculty",
        institution_id=TENANT,
        modules=frozenset({"examinations"}),
        session=session,
    )
    assert access.has(Permission.EXAM_PAPER_CONTRIBUTE)
    assert not access.has(Permission.EXAM_PAPER_MANAGE)


async def test_exam_branch_opens_and_edits_an_unassigned_paper(session):
    """A resolved branch role can open/edit a paper nobody assigned to them."""
    from app.core.tenancy.access import resolve_access

    await _seed_custom_role(session, "exam_cell", ALL_BRANCH)
    access = await resolve_access(
        user_id="u-exam_cell",
        role="faculty",
        institution_id=TENANT,
        modules=frozenset({"examinations"}),
        session=session,
    )
    branch_ctx = make_ctx("u-exam_cell", role="faculty", permissions=[])
    branch_ctx.permissions = sorted(access.permissions)
    branch_ctx.persona = "exam_cell"

    author = make_ctx()
    paper, _ = await _setup_paper(session, author)

    detail = await PaperService.get(session, branch_ctx, paper["id"])
    assert detail["paper"]["id"] == paper["id"]
    assert detail["content_available"] is True

    saved = await PaperService.save_draft(
        session,
        branch_ctx,
        paper["id"],
        DraftSave(
            questions=[
                DraftQuestionIn(
                    question_type="descriptive",
                    marks=1,
                    content_json={"type": "doc", "content": []},
                )
            ]
        ),
    )
    assert saved["questions"] == 1


async def test_assigned_faculty_open_but_unassigned_faculty_are_denied(session):
    author = make_ctx()
    paper, _ = await _setup_paper(session, author)
    await _add_faculty(session, "u-assigned")
    await _add_faculty(session, "u-other-fac")
    await AssignmentService.assign(
        session,
        author,
        paper["id"],
        faculty_user_id="u-assigned",
        deadline_at=None,
        token_expires_at=None,
        instructions=None,
    )

    assigned = make_ctx("u-assigned", role="faculty", permissions=FACULTY_PERMS)
    detail = await PaperService.get(session, assigned, paper["id"])
    assert detail["paper"]["id"] == paper["id"]

    other = make_ctx("u-other-fac", role="faculty", permissions=FACULTY_PERMS)
    with pytest.raises(ExamNotFoundError):
        await PaperService.get(session, other, paper["id"])
    with pytest.raises(ExamNotFoundError):
        await PaperService.save_draft(
            session, other, paper["id"], DraftSave(questions=[])
        )


async def test_module_ceiling_withholds_paper_permissions(session):
    from app.core.tenancy.access import resolve_access

    await _seed_custom_role(session, "exam_cell", ALL_BRANCH)
    access = await resolve_access(
        user_id="u-exam_cell",
        role="faculty",
        institution_id=TENANT,
        modules=frozenset(),  # examinations module not bought
        session=session,
    )
    assert not access.has(Permission.EXAM_PAPER_MANAGE)


# ══════════════════════════════════════════════════════════════════════
# Exam Branch review workspace (Phase 10)
# ══════════════════════════════════════════════════════════════════════


async def _submitted_version_id(session, ctx, paper_id: str) -> str:
    detail = await PaperService.get(session, ctx, paper_id)
    return detail["version"]["id"]


async def _submitted_question_id(session, ctx, paper_id: str) -> str:
    detail = await PaperService.get(session, ctx, paper_id)
    return detail["questions"][0]["id"]


async def test_review_workspace_summary_and_rows(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _submitted_faculty_paper(
        session, ctx, marks=5, max_marks=10, question_count=2
    )

    workspace = await ReviewService.workspace(session, ctx)
    assert workspace["summary"]["total_papers"] == 1
    assert workspace["summary"]["assigned_papers"] == 1
    assert workspace["summary"]["submitted_papers"] == 1
    assert workspace["summary"]["awaiting_review"] == 1
    assert workspace["summary"]["returned_for_correction"] == 0

    row = next(item for item in workspace["items"] if item["paper_id"] == paper["id"])
    assert row["paper_code"] == paper["paper_code"]
    assert row["faculty_user_id"] == "u-fac"
    assert row["submission_status"] == "submitted"
    assert row["submitted_version_no"] == 1
    assert row["review_status"] == "pending"
    assert row["paper_status"] == "locked"

    by_faculty = await ReviewService.workspace(session, ctx, faculty_user_id="u-fac")
    assert by_faculty["total"] == 1
    none_returned = await ReviewService.workspace(session, ctx, review_status="changes_requested")
    assert none_returned["total"] == 0


async def test_branch_comment_and_return_for_correction(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _submitted_faculty_paper(
        session, ctx, marks=5, max_marks=10, question_count=2
    )
    version_id = await _submitted_version_id(session, ctx, paper["id"])
    question_id = await _submitted_question_id(session, ctx, paper["id"])

    review = await ReviewService.add_comment(
        session,
        ctx,
        paper["id"],
        version_id,
        body="Please clarify question 1",
        question_id=question_id,
    )
    assert review["status"] == "in_review"
    assert len(review["comments"]) == 1
    assert review["comments"][0]["question_id"] == question_id

    returned = await ReviewService.set_status(
        session,
        ctx,
        paper["id"],
        version_id,
        status="changes_requested",
        overall_comment="Correct the marks and rephrase Q1",
    )
    assert returned["status"] == "changes_requested"
    assert returned["returned_at"] is not None
    assert returned["overall_comment"] == "Correct the marks and rephrase Q1"

    # Returning for correction must not unlock or rewrite the submission.
    refreshed = await PaperService._get(session, paper["id"])
    assert refreshed.status == "locked"
    detail = await PaperService.get(session, faculty, paper["id"])
    assert detail["version"]["status"] == "locked"
    assert detail["content_available"] is False
    assert detail["review"]["status"] == "changes_requested"
    assert detail["review"]["overall_comment"].startswith("Correct")

    events = (
        await session.execute(
            select(TenantAuditEvent).where(
                TenantAuditEvent.action.in_(
                    ["EXAM_PAPER_REVIEW_COMMENT_ADDED", "EXAM_PAPER_RETURNED_FOR_CORRECTION"]
                )
            )
        )
    ).scalars().all()
    assert {event.action for event in events} == {
        "EXAM_PAPER_REVIEW_COMMENT_ADDED",
        "EXAM_PAPER_RETURNED_FOR_CORRECTION",
    }
    for event in events:
        # Audit detail carries ids/status only — never comment text.
        assert "clarify" not in str(event.detail).lower()
        assert "body" not in str(event.detail).lower()


async def test_mark_version_reviewed_updates_workspace(session):
    ctx = make_ctx()
    paper, _exam, _faculty = await _submitted_faculty_paper(session, ctx, marks=1, max_marks=1)
    version_id = await _submitted_version_id(session, ctx, paper["id"])

    reviewed = await ReviewService.set_status(
        session, ctx, paper["id"], version_id, status="reviewed"
    )
    assert reviewed["status"] == "reviewed"
    assert reviewed["reviewed_at"] is not None
    assert reviewed["reviewed_by"] == "u-admin"

    workspace = await ReviewService.workspace(session, ctx)
    row = next(item for item in workspace["items"] if item["paper_id"] == paper["id"])
    assert row["review_status"] == "reviewed"
    assert workspace["summary"]["awaiting_review"] == 0


async def test_review_requires_a_submitted_version(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    detail = await PaperService.get(session, ctx, paper["id"])
    draft_version_id = detail["version"]["id"]
    with pytest.raises(ExamConflictError):
        await ReviewService.add_comment(
            session, ctx, paper["id"], draft_version_id, body="too early"
        )


async def test_correction_requires_an_explanation(session):
    ctx = make_ctx()
    paper, _exam, _faculty = await _submitted_faculty_paper(session, ctx, marks=1, max_marks=1)
    version_id = await _submitted_version_id(session, ctx, paper["id"])
    with pytest.raises(ExamValidationError):
        await ReviewService.set_status(
            session,
            ctx,
            paper["id"],
            version_id,
            status="changes_requested",
            overall_comment="   ",
        )


async def test_review_anchor_must_belong_to_the_version(session):
    ctx = make_ctx()
    paper, _exam, _faculty = await _submitted_faculty_paper(session, ctx, marks=1, max_marks=1)
    version_id = await _submitted_version_id(session, ctx, paper["id"])
    with pytest.raises(ExamValidationError):
        await ReviewService.add_comment(
            session,
            ctx,
            paper["id"],
            version_id,
            body="bad anchor",
            section_id="not-a-section",
        )


async def test_faculty_can_read_own_review_but_cannot_review(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _submitted_faculty_paper(session, ctx, marks=1, max_marks=1)
    version_id = await _submitted_version_id(session, ctx, paper["id"])
    await ReviewService.set_status(
        session,
        ctx,
        paper["id"],
        version_id,
        status="changes_requested",
        overall_comment="Fix it",
    )

    own = await ReviewService.list_reviews(session, faculty, paper["id"])
    assert own["items"][0]["review_status"] == "changes_requested"
    assert own["items"][0]["review"]["comments"] == []

    with pytest.raises(ExamForbiddenError):
        await ReviewService.add_comment(
            session, faculty, paper["id"], version_id, body="faculty cannot review"
        )
    with pytest.raises(ExamForbiddenError):
        await ReviewService.set_status(
            session, faculty, paper["id"], version_id, status="reviewed"
        )


async def test_other_faculty_cannot_read_review(session):
    ctx = make_ctx()
    paper, _exam, _faculty = await _submitted_faculty_paper(session, ctx, marks=1, max_marks=1)
    await _add_faculty(session, "u-other")
    other = make_ctx("u-other", role="faculty", permissions=FACULTY_PERMS)
    with pytest.raises(ExamNotFoundError):
        await ReviewService.list_reviews(session, other, paper["id"])


async def test_workspace_rejects_non_branch(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _submitted_faculty_paper(session, ctx, marks=1, max_marks=1)
    with pytest.raises(ExamForbiddenError):
        await ReviewService.workspace(session, faculty)


async def test_review_cross_institution_rejected(session):
    ctx = make_ctx()
    paper, _exam, _faculty = await _submitted_faculty_paper(session, ctx, marks=1, max_marks=1)
    version_id = await _submitted_version_id(session, ctx, paper["id"])
    session.add(
        Institution(id=OTHER_TENANT, name="Other", code="oth4", slug="other-school-4", status="active")
    )
    await session.flush()
    set_tenant_context(TenantContext(tenant_id=OTHER_TENANT, user_id="x", role="admin"))
    try:
        other = make_ctx("u-other", institution_id=OTHER_TENANT)
        with pytest.raises(ExamNotFoundError):
            await ReviewService.add_comment(
                session, other, paper["id"], version_id, body="cross tenant"
            )
        with pytest.raises(ExamNotFoundError):
            await ReviewService.list_reviews(session, other, paper["id"])
    finally:
        set_tenant_context(TenantContext(tenant_id=TENANT, user_id="u-admin", role="admin"))


async def test_review_does_not_mutate_the_submitted_snapshot(session):
    ctx = make_ctx()
    paper, _exam, _faculty = await _submitted_faculty_paper(session, ctx, marks=2, max_marks=2)
    version_id = await _submitted_version_id(session, ctx, paper["id"])
    submission = (
        await session.execute(
            select(ExamPaperSubmission).where(ExamPaperSubmission.paper_id == paper["id"])
        )
    ).scalar_one()
    snapshot_before = submission.content_snapshot
    hash_before = submission.content_hash
    version_before = (
        await session.execute(
            select(ExamPaperVersion).where(ExamPaperVersion.id == version_id)
        )
    ).scalar_one()
    version_hash_before = version_before.content_hash

    await ReviewService.add_comment(session, ctx, paper["id"], version_id, body="note")
    await ReviewService.set_status(
        session, ctx, paper["id"], version_id, status="changes_requested", overall_comment="redo"
    )

    await session.refresh(submission)
    await session.refresh(version_before)
    assert submission.content_snapshot == snapshot_before
    assert submission.content_hash == hash_before
    assert version_before.content_hash == version_hash_before
    assert version_before.status == "locked"


async def test_correction_cycle_keeps_comments_on_original_version(session):
    ctx = make_ctx()
    paper, _exam, faculty = await _submitted_faculty_paper(
        session, ctx, marks=1, max_marks=1
    )
    v1_id = await _submitted_version_id(session, ctx, paper["id"])
    await ReviewService.add_comment(
        session, ctx, paper["id"], v1_id, body="Tighten the wording"
    )
    await ReviewService.set_status(
        session,
        ctx,
        paper["id"],
        v1_id,
        status="changes_requested",
        overall_comment="Please correct Q1",
    )

    before = await ReviewService.workspace(session, ctx)
    assert before["summary"]["returned_for_correction"] == 1

    # Faculty reopen (Phase 9 auth) then resubmit version 2.
    await PaperService.reopen(session, faculty, paper["id"])
    await PaperService.submit(session, faculty, paper["id"])

    threads = await ReviewService.list_reviews(session, ctx, paper["id"])
    by_no = {item["version_no"]: item for item in threads["items"]}
    assert by_no[2]["review_status"] == "pending"
    assert by_no[1]["review_status"] == "changes_requested"
    assert by_no[1]["review"]["comments"][0]["body"] == "Tighten the wording"

    # The original submission still exists and is untouched by the cycle.
    v1_submission = (
        await session.execute(
            select(ExamPaperSubmission).where(ExamPaperSubmission.version_id == v1_id)
        )
    ).scalar_one()
    assert v1_submission.submission_status == "submitted"
    # Once version 2 is submitted the paper is awaiting fresh review, so it is
    # no longer counted as "returned for correction".
    workspace = await ReviewService.workspace(session, ctx)
    assert workspace["summary"]["returned_for_correction"] == 0
    assert workspace["summary"]["awaiting_review"] == 1


async def test_workspace_filters_by_examination_and_year(session):
    ctx = make_ctx()
    paper_a, exam_a, _ = await _submitted_faculty_paper(
        session, ctx, marks=1, max_marks=1
    )
    exam_b = await _create_examination(
        session, ctx, name="Second Exam", academic_year="2027-28"
    )
    paper_b = await PaperService.create(
        session,
        ctx,
        fields={
            "examination_id": exam_b["id"],
            "template_id": paper_template_id(await _templates(session)),
            "title": "Mathematics",
            "subject_name": "Mathematics",
        },
    )

    by_exam = await ReviewService.workspace(session, ctx, examination_id=exam_a["id"])
    assert {row["paper_id"] for row in by_exam["items"]} == {paper_a["id"]}
    by_year = await ReviewService.workspace(session, ctx, academic_year="2027-28")
    assert {row["paper_id"] for row in by_year["items"]} == {paper_b["id"]}
    by_subject = await ReviewService.workspace(session, ctx, subject="mathematics")
    assert {row["paper_id"] for row in by_subject["items"]} == {paper_a["id"], paper_b["id"]}


# ── Section metadata (Phase A) ─────────────────────────────────────────


async def test_section_metadata_round_trips_and_defaults_empty(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    payload = DraftSave(
        sections=[
            DraftSectionIn(
                ref="s1",
                title="Section A",
                section_order=0,
                metadata_json={
                    "attempt": {"enabled": True, "answer_count": 1, "total_count": 1},
                    "marks": {"total": 25, "formula": "5x5=25", "alignment": "right"},
                },
            ),
            DraftSectionIn(ref="s2", title="Section B", section_order=1),
        ],
        questions=[
            DraftQuestionIn(section_ref="s1", question_type="descriptive", marks=5),
        ],
    )
    await PaperService.save_draft(session, ctx, paper["id"], payload)

    detail = await PaperService.get(session, ctx, paper["id"])
    by_title = {section["title"]: section for section in detail["sections"]}
    assert by_title["Section A"]["metadata_json"]["attempt"]["answer_count"] == 1
    assert by_title["Section A"]["metadata_json"]["marks"]["formula"] == "5x5=25"
    # An older/simpler section keeps the additive default.
    assert by_title["Section B"]["metadata_json"] == {}


async def test_section_metadata_survives_reopen_and_copy(session):
    """Reopening a version clones sections; the rules must travel with them."""
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    payload = DraftSave(
        sections=[
            DraftSectionIn(
                ref="s1",
                title="Section A",
                metadata_json={"page_limit": {"value": 2, "unit": "pages"}},
            ),
        ],
        questions=[DraftQuestionIn(section_ref="s1", question_type="descriptive", marks=5, prompt_text="Solve 1 + 1")],
    )
    await PaperService.save_draft(session, ctx, paper["id"], payload)

    version = paper["current_version"]
    await PaperService.submit(session, ctx, paper["id"])
    reopened = await PaperService.reopen(session, ctx, paper["id"])
    detail = await PaperService.get(session, ctx, paper["id"])
    assert reopened["current_version"]["version_no"] != version["version_no"]
    metadata = detail["sections"][0]["metadata_json"]
    assert metadata["page_limit"] == {"value": 2, "unit": "pages"}


# ── Question-kind registry (Phase B) ───────────────────────────────────


async def test_unknown_question_kind_is_rejected_with_422(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    payload = DraftSave(
        questions=[
            DraftQuestionIn(
                question_type="descriptive",
                marks=1,
                prompt_text="Mystery",
                content_json={
                    "type": "doc",
                    "content": [],
                    "_ia": {"kind": "mystery_kind", "client_ref": "q1"},
                },
            )
        ]
    )
    with pytest.raises(ExamUnprocessableError) as exc:
        await PaperService.save_draft(session, ctx, paper["id"], payload)
    assert exc.value.code == "UNKNOWN_QUESTION_KIND"
    assert exc.value.status_code == 422

    # The rejected save leaves the draft untouched.
    detail = await PaperService.get(session, ctx, paper["id"])
    assert detail["questions"] == []


async def test_registry_kinds_round_trip_and_legacy_mcq_is_accepted(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    payload = DraftSave(
        sections=[DraftSectionIn(ref="s1", title="Section A", section_order=0)],
        questions=[
            DraftQuestionIn(
                section_ref="s1",
                question_type="short_answer",
                marks=1,
                prompt_text="Fill the blank",
                content_json={
                    "type": "doc",
                    "content": [],
                    "_ia": {"kind": "fill_blanks", "client_ref": "q1"},
                },
            ),
            DraftQuestionIn(
                section_ref="s1",
                question_type="descriptive",
                marks=4,
                prompt_text="Match",
                content_json={
                    "type": "doc",
                    "content": [],
                    "_ia": {"kind": "matching", "client_ref": "q2"},
                },
            ),
            DraftQuestionIn(
                section_ref="s1",
                question_type="mcq",
                marks=1,
                prompt_text="Legacy choice",
                content_json={
                    "type": "doc",
                    "content": [],
                    "_ia": {"kind": "mcq", "client_ref": "q3"},
                },
            ),
        ],
    )
    out = await PaperService.save_draft(session, ctx, paper["id"], payload)
    assert out["questions"] == 3

    detail = await PaperService.get(session, ctx, paper["id"])
    by_kind = {
        question["content_json"]["_ia"]["kind"]: question for question in detail["questions"]
    }
    assert set(by_kind) == {"fill_blanks", "matching", "mcq"}
    # The coarse API bucket stays within the existing six-value CHECK.
    assert by_kind["fill_blanks"]["question_type"] == "short_answer"
    assert by_kind["matching"]["question_type"] == "descriptive"
    assert by_kind["mcq"]["question_type"] == "mcq"


# ── Phase D: authoritative attempt policies and marks ─────────────────


def _attempt_payload(answer_count, marks, *, awarded=None):
    attempt = {"enabled": True, "answer_count": answer_count, "total_count": len(marks)}
    if awarded is not None:
        attempt["marks_awarded"] = awarded
    return DraftSave(
        sections=[
            DraftSectionIn(
                ref="s1",
                title="Section A",
                section_order=0,
                metadata_json={
                    "attempt": attempt,
                    "marks": {"display": True, "formula": "5 × 4 = 20"},
                },
            )
        ],
        questions=[
            DraftQuestionIn(
                section_ref="s1",
                question_type="descriptive",
                marks=mark,
                prompt_text=f"Question {index + 1}",
            )
            for index, mark in enumerate(marks)
        ],
    )


async def test_attempt_policy_awards_answer_count_times_uniform_marks(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    payload = _attempt_payload(2, [5, 5, 5])
    out = await PaperService.save_draft(session, ctx, paper["id"], payload)
    assert out["marks_total"] == 10

    detail = await PaperService.get(session, ctx, paper["id"])
    assert detail["marks_total"] == 10
    assert detail["sections"][0]["marks_total"] == 10
    assert detail["sections"][0]["metadata_json"]["attempt"]["answer_count"] == 2


async def test_attempt_policy_honours_an_explicit_award(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    payload = _attempt_payload(2, [5, 5, 5], awarded=12)
    out = await PaperService.save_draft(session, ctx, paper["id"], payload)
    assert out["marks_total"] == 12
    detail = await PaperService.get(session, ctx, paper["id"])
    assert detail["sections"][0]["marks_total"] == 12


async def test_non_uniform_attempt_section_requires_an_award(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    with pytest.raises(ExamUnprocessableError) as exc:
        await PaperService.save_draft(
            session, ctx, paper["id"], _attempt_payload(2, [5, 3, 3])
        )
    assert exc.value.code == "NON_UNIFORM_ATTEMPT_MARKS"

    # The same section saves once an explicit award is supplied.
    out = await PaperService.save_draft(
        session, ctx, paper["id"], _attempt_payload(2, [5, 3, 3], awarded=8)
    )
    assert out["marks_total"] == 8


async def test_attempt_policy_cannot_exceed_printed_questions(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    payload = DraftSave(
        sections=[
            DraftSectionIn(
                ref="s1",
                title="Section A",
                section_order=0,
                metadata_json={
                    # The policy itself is coherent (3 of 3), but only two
                    # questions are actually printed.
                    "attempt": {"enabled": True, "answer_count": 3, "total_count": 3}
                },
            )
        ],
        questions=[
            DraftQuestionIn(section_ref="s1", question_type="descriptive", marks=5, prompt_text="A"),
            DraftQuestionIn(section_ref="s1", question_type="descriptive", marks=5, prompt_text="B"),
        ],
    )
    with pytest.raises(ExamUnprocessableError) as exc:
        await PaperService.save_draft(session, ctx, paper["id"], payload)
    assert exc.value.code == "ATTEMPT_POLICY_INVALID"


async def test_paper_total_is_the_sum_of_section_awards(session):
    ctx = make_ctx()
    paper, _ = await _setup_paper(session, ctx)
    payload = DraftSave(
        sections=[
            DraftSectionIn(
                ref="s1",
                title="Attempt section",
                section_order=0,
                metadata_json={
                    "attempt": {"enabled": True, "answer_count": 1, "total_count": 2}
                },
            ),
            DraftSectionIn(ref="s2", title="All questions", section_order=1),
        ],
        questions=[
            DraftQuestionIn(section_ref="s1", question_type="descriptive", marks=5, prompt_text="A"),
            DraftQuestionIn(section_ref="s1", question_type="descriptive", marks=5, prompt_text="B"),
            DraftQuestionIn(section_ref="s2", question_type="descriptive", marks=3, prompt_text="C"),
            DraftQuestionIn(section_ref="s2", question_type="descriptive", marks=7, prompt_text="D"),
        ],
    )
    out = await PaperService.save_draft(session, ctx, paper["id"], payload)
    # Section 1 awards 1 x 5; section 2 sums 3 + 7.
    assert out["marks_total"] == 15

    detail = await PaperService.get(session, ctx, paper["id"])
    by_title = {section["title"]: section for section in detail["sections"]}
    assert by_title["Attempt section"]["marks_total"] == 5
    assert by_title["All questions"]["marks_total"] == 10
    assert detail["marks_total"] == 15


# ── Phase E: seeded school/college starting templates ─────────────────

PHASE_E_TEMPLATE_CODES = {
    "system_school_worksheet": ("school", "primary"),
    "system_school_term_exam": ("school", "secondary"),
    "system_school_board_exam": ("school", "senior"),
    "system_college_semester": ("college", "undergrad"),
    "system_college_register": ("college", "engineering"),
}


async def test_system_templates_include_school_and_college_starters(session):
    templates = await TemplateService.list(session, institution_id=TENANT)
    by_code = {template["code"]: template for template in templates}

    for code, (audience, level) in PHASE_E_TEMPLATE_CODES.items():
        assert code in by_code, code
        template = by_code[code]
        assert template["is_system"] is True
        meta = template["design_json"]["meta"]
        assert meta["audience"] == audience
        assert meta["level"] == level
        assert meta["description"]
        assert meta["tags"]

    # Idempotent: a second list does not duplicate the seeds.
    again = await TemplateService.list(session, institution_id=TENANT)
    assert len(again) == len(templates)


async def test_seeded_templates_are_duplicable_starting_points(session):
    ctx = make_ctx()
    templates = await TemplateService.list(session, institution_id=TENANT)
    source = next(t for t in templates if t["code"] == "system_college_register")

    # System templates stay immutable; institutions customise them by
    # duplicating into an ordinary, editable template.
    with pytest.raises(ExamForbiddenError):
        await TemplateService.update(
            session, ctx, source["id"], fields={"name": "Direct edit"}
        )

    duplicate = await TemplateService.duplicate(
        session, ctx, source["id"], name="My register paper", code="my-register"
    )
    assert duplicate["is_system"] is False
    assert duplicate["name"] == "My register paper"
    updated = await TemplateService.update(
        session, ctx, duplicate["id"], fields={"name": "Renamed register"}
    )
    assert updated["name"] == "Renamed register"
    assert updated["design_json"]["meta"]["audience"] == "college"


async def test_every_college_tenant_shares_the_corrected_standard_header(session):
    """All College standard starters carry the same corrected letterhead.

    Seeding happens per institution; run it for two tenants and check both
    materialise the shared College header with no removed fields.
    """
    from app.core.tenancy.context import TenantContext, set_tenant_context
    from app.models.institution import Institution
    from app.modules.exam_management.service import (
        _COLLEGE_STANDARD_CODES,
        _college_standard_header,
    )

    session.add(
        Institution(
            id="tenant_b",
            name="Second College",
            code="second",
            slug="second-college",
            domain="second-college.edu",
            timezone="Asia/Kolkata",
            status="active",
        )
    )
    await session.commit()

    expected = _college_standard_header()

    async def college_templates_for(tenant: str) -> dict[str, dict]:
        set_tenant_context(TenantContext(tenant_id=tenant, user_id="u-1", role="admin"))
        templates = await TemplateService.list(session, institution_id=tenant)
        return {t["code"]: t for t in templates if t["code"] in _COLLEGE_STANDARD_CODES}

    for tenant in (TENANT, "tenant_b"):
        by_code = await college_templates_for(tenant)
        assert set(by_code) == set(_COLLEGE_STANDARD_CODES), tenant
        for code, template in by_code.items():
            design = template["design_json"]
            assert design["header"] == expected, (tenant, code)
            assert not (design.get("exam") or {}).get("extra_rows"), (tenant, code)
            assert design["header"]["left_text"]["text"] == "Code No: {subject_code}"
            assert design["header"]["right_text"]["text"] == "{regulation}"


# ── Phase F: one end-to-end workflow ──────────────────────────────────

FAKE_PDF_BYTES = b"%PDF-1.4\n%phase-f\n"


async def test_end_to_end_template_to_review_and_pdf(session, monkeypatch):
    """Template → examination → paper → assignment → submit → review → PDF."""
    from app.modules.exam_management import pdf_renderer

    async def fake_render(_html):
        return FAKE_PDF_BYTES

    monkeypatch.setattr(pdf_renderer, "render_html_to_pdf", fake_render)
    monkeypatch.setattr(pdf_renderer, "count_pdf_pages", lambda _data: 1)

    # PdfService.generate persists bytes through ArtifactService.upload, which
    # needs a configured object store (R2); fake the ledger write so this test
    # stays hermetic instead of depending on environment storage config.
    from types import SimpleNamespace

    from app.services.storage.artifact_service import ArtifactService

    async def fake_upload(session, **kwargs):
        return SimpleNamespace(id="art-e2e-fake")

    monkeypatch.setattr(ArtifactService, "upload", staticmethod(fake_upload))

    branch = make_ctx()

    # 1. A branch-authored template, classified as a school paper.
    template = await TemplateService.create(
        session,
        branch,
        name="E2E School Design",
        code="e2e-school",
        description="End-to-end hardening template",
        design_json={
            "meta": {"audience": "school", "level": "secondary", "tags": ["e2e"]},
            "page": {"size": "A4", "orientation": "portrait", "margins": "18mm"},
            "header": {
                "rows": [
                    {
                        "id": "r1",
                        "left": "Class: {class}",
                        "center": "{subject_name}",
                        "right": "Max. Marks: {max_marks}",
                        "font_size": 10,
                        "visible": True,
                    }
                ]
            },
            "body": {"layout": "flow"},
        },
        schema_version=4,
        branding_locked=False,
    )

    # 2. An examination using it.
    exam = await ExaminationService.create(
        session,
        branch,
        fields={
            "name": "E2E Term Examination",
            "category": "mid_term",
            "academic_year": "2026-27",
            "settings_json": {
                "max_marks": 10,
                "audience": "school",
                "level": "secondary",
                "class": "IX",
                "instructions": "Answer all questions.",
            },
        },
    )

    # 3. A paper against the template.
    paper = await PaperService.create(
        session,
        branch,
        fields={
            "examination_id": exam["id"],
            "template_id": template["id"],
            "title": "E2E Mathematics",
            "subject_name": "Mathematics",
        },
    )

    # 4. Mixed content: an attempt section and a comprehension with children.
    draft = DraftSave(
        sections=[
            DraftSectionIn(
                ref="s1",
                title="Section A",
                section_order=0,
                metadata_json={
                    "attempt": {"enabled": True, "answer_count": 1, "total_count": 2},
                    "marks": {"formula": "1 × 5 = 5", "alignment": "right"},
                },
            ),
            DraftSectionIn(ref="s2", title="Section B", section_order=1),
        ],
        questions=[
            DraftQuestionIn(
                section_ref="s1",
                question_type="descriptive",
                marks=5,
                prompt_text="E2E Q1",
                content_json={
                    "type": "doc",
                    "content": [
                        {"type": "paragraph", "content": [{"type": "text", "text": "E2E Q1"}]}
                    ],
                    "_ia": {"client_ref": "a1", "kind": "descriptive"},
                },
            ),
            DraftQuestionIn(
                section_ref="s1",
                question_type="descriptive",
                marks=5,
                prompt_text="E2E Q2",
                content_json={
                    "type": "doc",
                    "content": [
                        {"type": "paragraph", "content": [{"type": "text", "text": "E2E Q2"}]}
                    ],
                    "_ia": {"client_ref": "a2", "kind": "descriptive"},
                },
            ),
            DraftQuestionIn(
                section_ref="s2",
                question_type="descriptive",
                marks=0,
                prompt_text="E2E passage",
                content_json={
                    "type": "doc",
                    "content": [
                        {
                            "type": "iaStimulus",
                            "attrs": {"title": "E2E passage"},
                            "content": [
                                {
                                    "type": "paragraph",
                                    "content": [{"type": "text", "text": "Once upon a time."}],
                                }
                            ],
                        }
                    ],
                    "_ia": {"client_ref": "p1", "kind": "comprehension", "marks_mode": "children_list"},
                },
            ),
            DraftQuestionIn(
                section_ref="s2",
                question_type="short_answer",
                marks=3,
                prompt_text="E2E child",
                content_json={
                    "type": "doc",
                    "content": [
                        {"type": "paragraph", "content": [{"type": "text", "text": "E2E child"}]}
                    ],
                    "_ia": {"client_ref": "c1", "parent_ref": "p1", "kind": "short_answer"},
                },
            ),
        ],
    )
    saved = await PaperService.save_draft(session, branch, paper["id"], draft)
    # Section A awards 1 x 5; section B sums the parent's child (3).
    assert saved["marks_total"] == 8

    # 5. Assign to faculty and accept.
    await _add_faculty(session, "u-e2e")
    faculty = make_ctx("u-e2e", role="faculty", permissions=FACULTY_PERMS)
    assignment = await AssignmentService.assign(
        session,
        branch,
        paper["id"],
        faculty_user_id="u-e2e",
        deadline_at=None,
        token_expires_at=None,
        instructions="Prepare the paper.",
    )
    accepted = await AssignmentService.accept(
        session, faculty, assignment["id"], token=assignment["assignment_token"]
    )
    assert accepted["status"] == "accepted"

    # 6. Faculty edits the accepted draft and submits it.
    faculty_draft = DraftSave(
        sections=draft.sections,
        questions=draft.questions
        + [
            DraftQuestionIn(
                section_ref="s2",
                question_type="short_answer",
                marks=2,
                prompt_text="E2E child 2",
                content_json={
                    "type": "doc",
                    "content": [
                        {"type": "paragraph", "content": [{"type": "text", "text": "E2E child 2"}]}
                    ],
                    "_ia": {"client_ref": "c2", "parent_ref": "p1", "kind": "short_answer"},
                },
            )
        ],
        change_summary="Faculty added the second subquestion",
    )
    faculty_saved = await PaperService.save_draft(session, faculty, paper["id"], faculty_draft)
    assert faculty_saved["marks_total"] == 10

    submitted = await PaperService.submit(session, faculty, paper["id"])
    assert submitted["status"] == "locked"
    assert submitted["marks_total"] == 10
    version_id = submitted["version_id"]

    # 7. Branch review: comment then approve.
    review = await ReviewService.add_comment(
        session,
        branch,
        paper["id"],
        version_id,
        body="Marks check out.",
        question_id=None,
    )
    assert review["status"] == "in_review"
    reviewed = await ReviewService.set_status(
        session,
        branch,
        paper["id"],
        version_id,
        status="reviewed",
        overall_comment="Approved for printing.",
    )
    assert reviewed["status"] == "reviewed"

    # 8. Generate the official PDF from the locked version.
    generated = await PdfService.generate(session, branch, paper["id"], version_id)
    assert generated["status"] == "completed"
    assert generated["page_count"] == 1
    assert generated["is_current"] is True

    listing = await PdfService.list_for_paper(session, branch, paper["id"])
    assert len(listing["items"]) == 1
    assert listing["items"][0]["id"] == generated["id"]

    # 9. Audit trail covers the whole workflow.
    actions = {
        event.action
        for event in (
            await session.execute(select(TenantAuditEvent))
        ).scalars().all()
    }
    assert {
        "EXAM_PAPER_DRAFT_SAVED",
        "EXAM_PAPER_SUBMITTED",
        "EXAM_PAPER_REVIEW_COMMENT_ADDED",
        "EXAM_PAPER_PDF_GENERATED",
    }.issubset(actions)
