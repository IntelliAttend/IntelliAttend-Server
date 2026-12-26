"""Archive / Trash lifecycle for examination templates and papers.

Covers the soft-delete contract: archive and restore, moving to Trash with a
retention period, the submitted-paper protection, and that permanent cleanup
only removes rows that are past retention and free of protected dependencies.
Tenant isolation is asserted for the destructive paths.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from app.core.authorization import AuthContext
from app.core.rbac.permissions import Permission
from app.core.tenancy.context import TenantContext, set_tenant_context
from app.models.exam_management import ExamPaper, ExamPaperVersion, ExamTemplate
from app.models.institution import Institution
from app.modules.exam_management.errors import (
    ExamConflictError,
    ExamForbiddenError,
    ExamNotFoundError,
    ExamValidationError,
)
from app.modules.exam_management.service import (
    ExaminationService,
    PaperService,
    ReviewService,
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


def make_ctx(user_id: str = "u-admin", *, institution_id: str = TENANT) -> AuthContext:
    return AuthContext(
        uid=user_id,
        user_id=user_id,
        email=f"{user_id}@example.com",
        name=user_id,
        role="admin",
        institution_id=institution_id,
        permissions=[p.value for p in ALL_BRANCH],
        auth_time=int(datetime.now(UTC).timestamp()),  # type: ignore[arg-type]
    )


async def _create_template(session, ctx, code: str = "life-tpl"):
    return await TemplateService.create(
        session,
        ctx,
        name="Lifecycle Template",
        code=code,
        description=None,
        design_json={"page": {"size": "A4"}},
        schema_version=1,
        branding_locked=True,
    )


async def _create_examination(session, ctx):
    return await ExaminationService.create(
        session,
        ctx,
        fields={
            "name": "Lifecycle Exam",
            "category": "mid_term",
            "academic_year": "2026-27",
            "settings_json": {},
        },
    )


async def _create_paper(session, ctx, template_id: str):
    exam = await _create_examination(session, ctx)
    return await PaperService.create(
        session,
        ctx,
        fields={
            "examination_id": exam["id"],
            "template_id": template_id,
            "title": "Mathematics",
            "subject_name": "Mathematics",
        },
    )


# ── Templates ──────────────────────────────────────────────────────────


async def test_template_archive_restore_and_lifecycle_filter(session):
    ctx = make_ctx()
    created = await _create_template(session, ctx, "archive-tpl")

    archived = await TemplateService.archive(session, ctx, created["id"])
    assert archived["status"] == "archived"
    assert archived["lifecycle"] == "archived"

    active = await TemplateService.list(session, institution_id=TENANT, lifecycle="active")
    assert all(t["id"] != created["id"] for t in active)
    archived_list = await TemplateService.list(
        session, institution_id=TENANT, lifecycle="archived"
    )
    assert any(t["id"] == created["id"] for t in archived_list)

    restored = await TemplateService.restore(session, ctx, created["id"])
    assert restored["status"] == "active"
    assert restored["lifecycle"] == "active"


async def test_template_trash_sets_retention_and_restores(session):
    ctx = make_ctx()
    created = await _create_template(session, ctx, "trash-tpl")

    trashed = await TemplateService.trash(session, ctx, created["id"], retention_days=15)
    assert trashed["lifecycle"] == "trash"
    assert trashed["deleted_at"] is not None
    assert trashed["retention_days"] == 15
    assert trashed["purge_after"] is not None

    # Trashed rows disappear from the visible lists.
    visible = await TemplateService.list(session, institution_id=TENANT)
    assert all(t["id"] != created["id"] for t in visible)
    trash_list = await TemplateService.list(
        session, institution_id=TENANT, lifecycle="trash"
    )
    assert any(t["id"] == created["id"] for t in trash_list)

    restored = await TemplateService.restore_from_trash(session, ctx, created["id"])
    assert restored["lifecycle"] == "active"
    assert restored["purge_after"] is None


async def test_template_trash_rejects_invalid_retention(session):
    ctx = make_ctx()
    created = await _create_template(session, ctx, "bad-retention")
    with pytest.raises(ExamValidationError):
        await TemplateService.trash(session, ctx, created["id"], retention_days=7)


async def test_system_template_cannot_be_archived_or_trashed(session):
    ctx = make_ctx()
    standard = next(
        t for t in await TemplateService.list(session, institution_id=TENANT) if t["is_system"]
    )
    with pytest.raises(ExamForbiddenError):
        await TemplateService.archive(session, ctx, standard["id"])
    with pytest.raises(ExamForbiddenError):
        await TemplateService.trash(session, ctx, standard["id"])


async def test_template_purge_respects_retention_and_references(session):
    ctx = make_ctx()
    created = await _create_template(session, ctx, "purge-tpl")
    paper = await _create_paper(session, ctx, created["id"])

    await TemplateService.trash(session, ctx, created["id"], retention_days=15)
    future = datetime.now(UTC).replace(year=datetime.now(UTC).year + 1)

    # Still referenced by a paper → protected from purge.
    assert await TemplateService.purge_expired(session, now=future) == 0
    still_there = (
        await session.execute(select(ExamTemplate.id).where(ExamTemplate.id == created["id"]))
    ).first()
    assert still_there is not None

    # Remove the paper, then the template becomes eligible.
    await PaperService.trash(session, ctx, paper["id"])
    assert await PaperService.purge_expired(session, now=future) == 1
    assert await TemplateService.purge_expired(session, now=future) == 1
    gone = (
        await session.execute(select(ExamTemplate.id).where(ExamTemplate.id == created["id"]))
    ).first()
    assert gone is None


async def test_template_purge_not_before_retention(session):
    ctx = make_ctx()
    created = await _create_template(session, ctx, "early-purge")
    await TemplateService.trash(session, ctx, created["id"], retention_days=30)
    # Now is still inside the grace window.
    assert await TemplateService.purge_expired(session) == 0


# ── Papers ─────────────────────────────────────────────────────────────


async def _paper_and_template(session, ctx):
    template = await _create_template(session, ctx, "paper-life")
    paper = await _create_paper(session, ctx, template["id"])
    return paper, template


async def test_paper_archive_restore_round_trip(session):
    ctx = make_ctx()
    paper, _ = await _paper_and_template(session, ctx)
    active_before = await PaperService.list(
        session, ctx, lifecycle="active", examination_id=paper["examination_id"]
    )
    assert any(p["id"] == paper["id"] for p in active_before["items"])

    archived = await PaperService.archive(session, ctx, paper["id"])
    assert archived["lifecycle"] == "archived"

    listed = await PaperService.list(
        session, ctx, lifecycle="active", examination_id=paper["examination_id"]
    )
    assert all(p["id"] != paper["id"] for p in listed["items"])
    archived_list = await PaperService.list(
        session, ctx, lifecycle="archived", examination_id=paper["examination_id"]
    )
    assert any(p["id"] == paper["id"] for p in archived_list["items"])

    restored = await PaperService.restore(session, ctx, paper["id"])
    assert restored["status"] == "draft"


async def test_paper_trash_protects_submitted_content(session):
    ctx = make_ctx()
    paper, _ = await _paper_and_template(session, ctx)

    # Simulate a frozen version without going through a full submission flow.
    version = ExamPaperVersion(
        institution_id=TENANT,
        paper_id=paper["id"],
        version_no=2,
        status="locked",
        is_current=False,
    )
    session.add(version)
    await session.flush()

    with pytest.raises(ExamConflictError):
        await PaperService.trash(session, ctx, paper["id"])
    # An explicit force is required and then succeeds.
    trashed = await PaperService.trash(session, ctx, paper["id"], force=True)
    assert trashed["lifecycle"] == "trash"


async def test_paper_purge_only_removes_expired_drafts(session):
    ctx = make_ctx()
    paper, _ = await _paper_and_template(session, ctx)
    await PaperService.trash(session, ctx, paper["id"], retention_days=15)

    future = datetime.now(UTC).replace(year=datetime.now(UTC).year + 1)
    assert await PaperService.purge_expired(session, now=future) == 1
    # The paper and its versions cascade away with it.
    paper_gone = (
        await session.execute(select(ExamPaper.id).where(ExamPaper.id == paper["id"]))
    ).first()
    assert paper_gone is None
    version_gone = (
        await session.execute(
            select(ExamPaperVersion.id).where(ExamPaperVersion.paper_id == paper["id"])
        )
    ).first()
    assert version_gone is None


async def test_paper_restore_from_trash(session):
    ctx = make_ctx()
    paper, _ = await _paper_and_template(session, ctx)
    await PaperService.trash(session, ctx, paper["id"])
    restored = await PaperService.restore_from_trash(session, ctx, paper["id"])
    assert restored["lifecycle"] == "active"


async def test_review_workspace_excludes_trashed_papers(session):
    ctx = make_ctx()
    paper, _ = await _paper_and_template(session, ctx)

    workspace = await ReviewService.workspace(session, ctx)
    assert workspace["summary"]["total_papers"] == 1
    assert any(row["paper_id"] == paper["id"] for row in workspace["items"])

    await PaperService.trash(session, ctx, paper["id"])
    after = await ReviewService.workspace(session, ctx)
    assert after["summary"]["total_papers"] == 0
    assert after["summary"]["total_examinations"] == 0
    assert all(row["paper_id"] != paper["id"] for row in after["items"])

    # Restoring returns it to the review workspace.
    await PaperService.restore_from_trash(session, ctx, paper["id"])
    restored = await ReviewService.workspace(session, ctx)
    assert restored["summary"]["total_papers"] == 1


# ── Tenant isolation ───────────────────────────────────────────────────


async def test_cross_institution_cannot_trash_or_restore(session):
    ctx = make_ctx()
    template = await _create_template(session, ctx, "iso-tpl")
    await TemplateService.trash(session, ctx, template["id"])

    session.add(
        Institution(
            id=OTHER_TENANT, name="Other", code="othx", slug="other-school-x", status="active"
        )
    )
    await session.flush()
    set_tenant_context(TenantContext(tenant_id=OTHER_TENANT, user_id="x", role="admin"))
    try:
        other = make_ctx("u-other", institution_id=OTHER_TENANT)
        with pytest.raises(ExamNotFoundError):
            await TemplateService.restore_from_trash(session, other, template["id"])
        # The other tenant's list never surfaces the row either.
        rows = await TemplateService.list(session, institution_id=OTHER_TENANT, lifecycle="trash")
        assert all(t["id"] != template["id"] for t in rows)
    finally:
        set_tenant_context(TenantContext(tenant_id=TENANT, user_id="u-admin", role="admin"))
