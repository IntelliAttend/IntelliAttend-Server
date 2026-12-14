"""Examination paper management API.

Three separately-mounted prefixes keep the new authoring surface apart from
the existing ``/api/v1/exams`` schedule/marks/seating API:

  /api/v1/exam-templates   reusable paper designs and their assets
  /api/v1/examinations     paper-based examination metadata
  /api/v1/exam-papers      permanent paper identities, drafts and assignments

Every route requires authentication and a permission; the module gate is
applied at include time in ``main.py``. Ownership and state rules live in the
service layer, never here.
"""

from __future__ import annotations

import io
import json
import logging

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Path,
    Query,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse

from app.core.authorization import AuthContext, authorize
from app.core.database import get_session_factory
from app.core.rbac.permissions import Permission
from app.modules.exam_management import preferences as exam_preferences
from app.modules.exam_management.errors import ExamManagementError
from app.modules.exam_management.permissions import (
    BRANCH_PERMISSIONS,
    PAPER_READ_PERMISSIONS,
    TEMPLATE_READ_PERMISSIONS,
    is_branch,
    require_any,
)
from app.modules.exam_management.schemas import (
    AssignmentAccept,
    AssignmentCreate,
    AssignmentReissue,
    CandidateCreate,
    DesignBlockIn,
    DraftSave,
    ExaminationCreate,
    ExaminationUpdate,
    ExamPreferencesUpdate,
    FinalSelectionCreate,
    GroupCreate,
    GroupPaperAttach,
    PaperCreate,
    PaperUpdate,
    PdfGenerateRequest,
    ReviewCommentCreate,
    ReviewStatusUpdate,
    TemplateAssetCreate,
    TemplateCreate,
    TemplateDuplicate,
    TemplateUpdate,
    TrashRequest,
)
from app.modules.exam_management.service import (
    AssignmentService,
    CandidateService,
    ExaminationService,
    ExamSetupService,
    FinalSelectionService,
    PaperService,
    PdfService,
    ReviewService,
    TemplateService,
)
from app.modules.faculties.service import FacultyService

logger = logging.getLogger(__name__)

templates_router = APIRouter(prefix="/api/v1/exam-templates", tags=["Exam Templates"])
examinations_router = APIRouter(prefix="/api/v1/examinations", tags=["Examinations"])
papers_router = APIRouter(prefix="/api/v1/exam-papers", tags=["Exam Papers"])
setup_router = APIRouter(prefix="/api/v1/exam-setup", tags=["Exam Setup"])

_EXAM_READ = PAPER_READ_PERMISSIONS + (Permission.EXAM_TEMPLATE_MANAGE,)


def _fail(exc: ExamManagementError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"error_code": exc.code, "message": exc.message},
    )


# ══════════════════════════════════════════════════════════════════════
# Templates
# ══════════════════════════════════════════════════════════════════════


@templates_router.get("")
async def list_templates(
    status_filter: str | None = Query(None, alias="status", max_length=20),
    lifecycle: str | None = Query(None, max_length=20),
    include_system: bool = Query(True),
    ctx: AuthContext = Depends(require_any(*TEMPLATE_READ_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        items = await TemplateService.list(
            session,
            institution_id=ctx.institution_id or "",
            status=status_filter,
            lifecycle=lifecycle,
            include_system=include_system,
        )
        return {"items": items}


@templates_router.get("/standard")
async def list_standard_templates(
    ctx: AuthContext = Depends(require_any(*TEMPLATE_READ_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        items = await TemplateService.list(
            session, institution_id=ctx.institution_id or "", include_system=True
        )
        return {"items": [t for t in items if t["is_system"]]}


@templates_router.post("", status_code=status.HTTP_201_CREATED)
async def create_template(
    body: TemplateCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_TEMPLATE_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await TemplateService.create(
                session,
                ctx,
                name=body.name,
                code=body.code,
                description=body.description,
                design_json=body.design_json,
                schema_version=body.schema_version,
                branding_locked=body.branding_locked,
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@templates_router.get("/{template_id}")
async def get_template(
    template_id: str,
    ctx: AuthContext = Depends(require_any(*TEMPLATE_READ_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await TemplateService.get(session, template_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@templates_router.put("/{template_id}")
async def update_template(
    template_id: str,
    body: TemplateUpdate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_TEMPLATE_MANAGE])),
):
    fields = body.model_dump(exclude_unset=True, exclude={"expected_updated_at"})
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await TemplateService.update(
                session,
                ctx,
                template_id,
                fields=fields,
                expected_updated_at=body.expected_updated_at,
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@templates_router.post("/{template_id}/duplicate", status_code=status.HTTP_201_CREATED)
async def duplicate_template(
    template_id: str,
    body: TemplateDuplicate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_TEMPLATE_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await TemplateService.duplicate(
                session, ctx, template_id, name=body.name, code=body.code
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@templates_router.post("/{template_id}/archive")
async def archive_template(
    template_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_TEMPLATE_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await TemplateService.archive(session, ctx, template_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@templates_router.post("/{template_id}/restore")
async def restore_template(
    template_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_TEMPLATE_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await TemplateService.restore(session, ctx, template_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@templates_router.post("/{template_id}/trash")
async def trash_template(
    template_id: str,
    body: TrashRequest | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_TEMPLATE_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await TemplateService.trash(
                session,
                ctx,
                template_id,
                retention_days=body.retention_days if body else None,
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@templates_router.post("/{template_id}/restore-from-trash")
async def restore_template_from_trash(
    template_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_TEMPLATE_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await TemplateService.restore_from_trash(session, ctx, template_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@templates_router.post("/purge-expired")
async def purge_expired_templates(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_TEMPLATE_MANAGE])),
):
    """Permanently remove trashed templates past their retention date.

    Safe by construction: only rows already in Trash, past ``purge_after``, not
    system-provided and no longer referenced by a paper are removed.
    """
    factory = get_session_factory()
    async with factory() as session:
        return {"purged": await TemplateService.purge_expired(session)}


@templates_router.get("/{template_id}/preview")
async def preview_template(
    template_id: str,
    ctx: AuthContext = Depends(require_any(*TEMPLATE_READ_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await TemplateService.preview(session, template_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@templates_router.get("/{template_id}/assets")
async def list_template_assets(
    template_id: str,
    ctx: AuthContext = Depends(require_any(*TEMPLATE_READ_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return {"items": await TemplateService.list_assets(session, template_id)}
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@templates_router.post("/{template_id}/assets", status_code=status.HTTP_201_CREATED)
async def add_template_asset(
    template_id: str,
    file: UploadFile = File(...),
    asset_kind: str = Form("image"),
    label: str | None = Form(None),
    metadata_json: str | None = Form(None),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_TEMPLATE_MANAGE])),
):
    parsed = TemplateAssetCreate(asset_kind=asset_kind, label=label)
    metadata: dict = {}
    if metadata_json:
        try:
            metadata = json.loads(metadata_json)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=422, detail="metadata_json must be valid JSON") from exc
    data = await file.read()
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await TemplateService.add_asset(
                session,
                ctx,
                template_id,
                data=data,
                file_name=file.filename or "asset",
                mime_type=file.content_type or "application/octet-stream",
                asset_kind=parsed.asset_kind,
                label=parsed.label,
                metadata_json=metadata,
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@templates_router.delete("/{template_id}/assets/{asset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_template_asset(
    template_id: str,
    asset_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_TEMPLATE_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            await TemplateService.delete_asset(session, ctx, template_id, asset_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


# ══════════════════════════════════════════════════════════════════════
# Examinations
# ══════════════════════════════════════════════════════════════════════


@examinations_router.get("")
async def list_examinations(
    status_filter: str | None = Query(None, alias="status", max_length=20),
    academic_year: str | None = Query(None, max_length=20),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(require_any(*_EXAM_READ)),
):
    factory = get_session_factory()
    async with factory() as session:
        return await ExaminationService.list(
            session, status=status_filter, academic_year=academic_year, limit=limit, offset=offset
        )


@examinations_router.post("", status_code=status.HTTP_201_CREATED)
async def create_examination(
    body: ExaminationCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await ExaminationService.create(
                session, ctx, fields=body.model_dump(exclude_unset=False)
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@examinations_router.get("/{examination_id}")
async def get_examination(
    examination_id: str,
    ctx: AuthContext = Depends(require_any(*_EXAM_READ)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await ExaminationService.get(session, examination_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@examinations_router.put("/{examination_id}")
async def update_examination(
    examination_id: str,
    body: ExaminationUpdate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await ExaminationService.update(
                session, ctx, examination_id, fields=body.model_dump(exclude_unset=True)
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@examinations_router.post("/{examination_id}/archive")
async def archive_examination(
    examination_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await ExaminationService.archive(session, ctx, examination_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@examinations_router.get("/{examination_id}/papers")
async def list_examination_papers(
    examination_id: str,
    lifecycle: str | None = Query(None, max_length=20),
    ctx: AuthContext = Depends(require_any(*_EXAM_READ)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await ExaminationService.list_papers(
                session, examination_id, lifecycle=lifecycle
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


# ══════════════════════════════════════════════════════════════════════
# Papers
# ══════════════════════════════════════════════════════════════════════


@papers_router.post("", status_code=status.HTTP_201_CREATED)
async def create_paper(
    body: PaperCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PaperService.create(session, ctx, fields=body.model_dump())
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.get("")
async def list_papers(
    status_filter: str | None = Query(None, alias="status", max_length=20),
    lifecycle: str | None = Query(None, max_length=20),
    examination_id: str | None = Query(None, max_length=36),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    ctx: AuthContext = Depends(require_any(*PAPER_READ_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        return await PaperService.list(
            session,
            ctx,
            status=status_filter,
            lifecycle=lifecycle,
            examination_id=examination_id,
            faculty_only=not is_branch(ctx),
            limit=limit,
            offset=offset,
        )


@papers_router.get("/mine")
async def list_my_papers(
    ctx: AuthContext = Depends(require_any(Permission.EXAM_PAPER_CONTRIBUTE)),
):
    factory = get_session_factory()
    async with factory() as session:
        return await PaperService.list(session, ctx, faculty_only=True, limit=200)


@papers_router.get("/assignments/mine")
async def list_my_assignments(
    ctx: AuthContext = Depends(require_any(Permission.EXAM_PAPER_CONTRIBUTE)),
):
    factory = get_session_factory()
    async with factory() as session:
        return await AssignmentService.list_for_faculty(session, ctx)


# ── Faculty lookup (exam branch) ───────────────────────────────────────


@papers_router.get("/faculty")
async def list_assignable_faculty(
    search: str | None = Query(None, max_length=200),
    department_id: str | None = Query(None, max_length=36),
    limit: int = Query(200, ge=1, le=500),
    ctx: AuthContext = Depends(require_any(*BRANCH_PERMISSIONS)),
):
    """Institution-scoped, active-faculty lookup for assignment pickers.

    The Exam Branch owns papers but not the admin console, so the shared
    ``/api/v2/admin/faculties`` route (gated by ``report:view``/``room:view``)
    is not available to it. This returns the same tenant-scoped list behind an
    examination-branch permission instead; the query is scoped by
    ``scope_select`` so a caller only ever sees their own institution's people.
    """
    return await FacultyService.list_faculties(
        limit=limit,
        search=search,
        department_id=department_id,
    )


# ── Candidate groups, candidates and final selection (exam branch) ─────


@papers_router.get("/groups")
async def list_candidate_groups(
    examination_id: str | None = Query(None, max_length=36),
    subject: str | None = Query(None, max_length=200),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await CandidateService.list_groups(
                session, ctx, examination_id=examination_id, subject=subject
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.post("/groups", status_code=status.HTTP_201_CREATED)
async def create_candidate_group(
    body: GroupCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await CandidateService.create_group(
                session,
                ctx,
                examination_id=body.examination_id,
                subject_name=body.subject_name,
                subject_code=body.subject_code,
                template_id=body.template_id,
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.get("/groups/{group_id}")
async def get_candidate_group(
    group_id: str = Path(max_length=36),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await CandidateService.get_group(session, ctx, group_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.post("/groups/{group_id}/papers", status_code=status.HTTP_201_CREATED)
async def attach_paper_to_group(
    body: GroupPaperAttach,
    group_id: str = Path(max_length=36),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await CandidateService.attach_paper(
                session, ctx, group_id, body.paper_id
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.get("/groups/{group_id}/candidates")
async def list_group_candidates(
    group_id: str = Path(max_length=36),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await CandidateService.list_candidates(session, ctx, group_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.post(
    "/groups/{group_id}/candidates", status_code=status.HTTP_201_CREATED
)
async def create_group_candidate(
    body: CandidateCreate,
    group_id: str = Path(max_length=36),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await CandidateService.create_candidate(
                session,
                ctx,
                group_id,
                faculty_user_id=body.faculty_user_id,
                deadline_at=body.deadline_at,
                token_expires_at=body.token_expires_at,
                instructions=body.instructions,
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.delete("/groups/{group_id}/candidates/{paper_id}")
async def detach_group_candidate(
    group_id: str = Path(max_length=36),
    paper_id: str = Path(max_length=36),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await CandidateService.detach_candidate(
                session, ctx, group_id, paper_id
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.get("/groups/{group_id}/final-selection")
async def get_final_selection(
    group_id: str = Path(max_length=36),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await FinalSelectionService.get(session, ctx, group_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.post("/groups/{group_id}/final-selection")
async def select_final_paper(
    body: FinalSelectionCreate,
    group_id: str = Path(max_length=36),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await FinalSelectionService.select(
                session,
                ctx,
                group_id,
                paper_id=body.paper_id,
                version_id=body.version_id,
                note=body.note,
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.delete("/groups/{group_id}/final-selection")
async def clear_final_selection(
    group_id: str = Path(max_length=36),
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await FinalSelectionService.clear(session, ctx, group_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


# ── Review workspace (exam branch) ─────────────────────────────────────


@papers_router.get("/review/workspace")
async def review_workspace(
    examination_id: str | None = Query(None, max_length=36),
    academic_year: str | None = Query(None, max_length=20),
    department_id: str | None = Query(None, max_length=20),
    subject: str | None = Query(None, max_length=200),
    faculty_user_id: str | None = Query(None, max_length=128),
    paper_status: str | None = Query(None, max_length=20),
    submission_status: str | None = Query(None, max_length=20),
    review_status_filter: str | None = Query(None, alias="review_status", max_length=20),
    ctx: AuthContext = Depends(require_any(*BRANCH_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await ReviewService.workspace(
                session,
                ctx,
                examination_id=examination_id,
                academic_year=academic_year,
                department_id=department_id,
                subject=subject,
                faculty_user_id=faculty_user_id,
                paper_status=paper_status,
                submission_status=submission_status,
                review_status=review_status_filter,
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.get("/{paper_id}/reviews")
async def list_paper_reviews(
    paper_id: str,
    ctx: AuthContext = Depends(require_any(*PAPER_READ_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await ReviewService.list_reviews(session, ctx, paper_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.post("/{paper_id}/reviews/{version_id}/comments", status_code=status.HTTP_201_CREATED)
async def add_paper_review_comment(
    paper_id: str,
    version_id: str,
    body: ReviewCommentCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_REVIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await ReviewService.add_comment(
                session,
                ctx,
                paper_id,
                version_id,
                body=body.body,
                section_id=body.section_id,
                question_id=body.question_id,
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.post("/{paper_id}/reviews/{version_id}/status")
async def set_paper_review_status(
    paper_id: str,
    version_id: str,
    body: ReviewStatusUpdate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_REVIEW])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await ReviewService.set_status(
                session,
                ctx,
                paper_id,
                version_id,
                status=body.status,
                overall_comment=body.overall_comment,
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.post("/{paper_id}/pdfs", status_code=status.HTTP_201_CREATED)
async def generate_paper_pdf(
    paper_id: str,
    body: PdfGenerateRequest,
    ctx: AuthContext = Depends(require_any(*BRANCH_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PdfService.generate(
                session,
                ctx,
                paper_id,
                body.version_id,
                regenerate=body.regenerate,
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.get("/{paper_id}/pdfs")
async def list_paper_pdfs(
    paper_id: str,
    ctx: AuthContext = Depends(require_any(*BRANCH_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PdfService.list_for_paper(session, ctx, paper_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.get("/{paper_id}/pdfs/{pdf_id}")
async def get_paper_pdf(
    paper_id: str,
    pdf_id: str,
    ctx: AuthContext = Depends(require_any(*BRANCH_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PdfService.get(session, ctx, paper_id, pdf_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.get("/{paper_id}/pdfs/{pdf_id}/download")
async def download_paper_pdf(
    paper_id: str,
    pdf_id: str,
    ctx: AuthContext = Depends(require_any(*BRANCH_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            data, file_name, mime = await PdfService.download(
                session, ctx, paper_id, pdf_id
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc
    safe_name = file_name.replace('"', "").replace("\\", "")
    return StreamingResponse(
        io.BytesIO(data),
        media_type=mime,
        headers={
            "Content-Disposition": f'attachment; filename="{safe_name}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@papers_router.post("/assignments/{assignment_id}/accept")
async def accept_assignment(
    assignment_id: str,
    body: AssignmentAccept | None = None,
    ctx: AuthContext = Depends(require_any(Permission.EXAM_PAPER_CONTRIBUTE)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await AssignmentService.accept(
                session, ctx, assignment_id, token=body.token if body else None
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.post("/assignments/{assignment_id}/revoke")
async def revoke_assignment(
    assignment_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_ASSIGN])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await AssignmentService.revoke(session, ctx, assignment_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.post("/assignments/{assignment_id}/reissue")
async def reissue_assignment_link(
    assignment_id: str,
    body: AssignmentReissue | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_ASSIGN])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await AssignmentService.reissue_link(
                session,
                ctx,
                assignment_id,
                token_expires_at=body.token_expires_at if body else None,
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.get("/assignments/{assignment_id}")
async def get_assignment(
    assignment_id: str,
    ctx: AuthContext = Depends(require_any(*PAPER_READ_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await AssignmentService.get(session, ctx, assignment_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.get("/{paper_id}")
async def get_paper(
    paper_id: str,
    ctx: AuthContext = Depends(require_any(*PAPER_READ_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PaperService.get(session, ctx, paper_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.put("/{paper_id}")
async def update_paper(
    paper_id: str,
    body: PaperUpdate,
    ctx: AuthContext = Depends(require_any(*PAPER_READ_PERMISSIONS)),
):
    fields = body.model_dump(exclude_unset=True, exclude={"expected_updated_at"})
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PaperService.update(
                session,
                ctx,
                paper_id,
                fields=fields,
                expected_updated_at=body.expected_updated_at,
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.post("/{paper_id}/archive")
async def archive_paper(
    paper_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PaperService.archive(session, ctx, paper_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.post("/{paper_id}/restore")
async def restore_paper(
    paper_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PaperService.restore(session, ctx, paper_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.post("/{paper_id}/trash")
async def trash_paper(
    paper_id: str,
    body: TrashRequest | None = None,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PaperService.trash(
                session,
                ctx,
                paper_id,
                retention_days=body.retention_days if body else None,
                force=body.force if body else False,
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.post("/{paper_id}/restore-from-trash")
async def restore_paper_from_trash(
    paper_id: str,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_MANAGE])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PaperService.restore_from_trash(session, ctx, paper_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.post("/purge-expired")
async def purge_expired_papers(
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_MANAGE])),
):
    """Permanently remove trashed papers past retention (safe, guarded)."""
    factory = get_session_factory()
    async with factory() as session:
        return {"purged": await PaperService.purge_expired(session)}


@papers_router.put("/{paper_id}/draft")
async def save_paper_draft(
    paper_id: str,
    body: DraftSave,
    ctx: AuthContext = Depends(require_any(*PAPER_READ_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PaperService.save_draft(session, ctx, paper_id, body)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.post("/{paper_id}/submit")
async def submit_paper(
    paper_id: str,
    ctx: AuthContext = Depends(require_any(*PAPER_READ_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PaperService.submit(session, ctx, paper_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.post("/{paper_id}/reopen")
async def reopen_paper(
    paper_id: str,
    ctx: AuthContext = Depends(require_any(*PAPER_READ_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PaperService.reopen(session, ctx, paper_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.get("/{paper_id}/submission")
async def get_paper_submission(
    paper_id: str,
    ctx: AuthContext = Depends(require_any(*PAPER_READ_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PaperService.submission(session, ctx, paper_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.get("/{paper_id}/preview")
async def preview_paper(
    paper_id: str,
    ctx: AuthContext = Depends(require_any(*PAPER_READ_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PaperService.preview(session, ctx, paper_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.get("/{paper_id}/versions")
async def list_paper_versions(
    paper_id: str,
    ctx: AuthContext = Depends(require_any(*PAPER_READ_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PaperService.versions(session, ctx, paper_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.get("/{paper_id}/versions/{version_id}")
async def get_paper_version(
    paper_id: str,
    version_id: str,
    ctx: AuthContext = Depends(require_any(*PAPER_READ_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await PaperService.version_detail(session, ctx, paper_id, version_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.get("/{paper_id}/assignments")
async def list_paper_assignments(
    paper_id: str,
    ctx: AuthContext = Depends(require_any(*BRANCH_PERMISSIONS)),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await AssignmentService.list_for_paper(session, paper_id)
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@papers_router.post("/{paper_id}/assignments", status_code=status.HTTP_201_CREATED)
async def create_paper_assignment(
    paper_id: str,
    body: AssignmentCreate,
    ctx: AuthContext = Depends(authorize(permissions=[Permission.EXAM_PAPER_ASSIGN])),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            out = await AssignmentService.assign(
                session,
                ctx,
                paper_id,
                faculty_user_id=body.faculty_user_id,
                deadline_at=body.deadline_at,
                token_expires_at=body.token_expires_at,
                instructions=body.instructions,
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc
    await _notify_assignment(ctx, body.faculty_user_id, out)
    return out


async def _notify_assignment(ctx: AuthContext, faculty_user_id: str, assignment: dict) -> None:
    """Best-effort dashboard notification. Never gates access.

    The assignment list endpoint is the source of truth; this only makes the
    new assignment visible immediately. A failure here is logged, not raised,
    and it is skipped entirely when the tenant has not bought notifications.
    """
    from app.core.tenancy.context import get_tenant_context

    tenant = get_tenant_context()
    modules = {str(m) for m in (tenant.modules if tenant else ())}
    if "notifications" not in modules:
        return
    try:
        from app.modules.user_notifications.service import UserNotificationService

        await UserNotificationService.send_to_user(
            admin_uid=ctx.user_id,
            user_id=faculty_user_id,
            title="New examination paper assigned",
            body=(
                f"Paper {assignment.get('paper_code', '')} is ready for you to prepare."
            ),
            priority="P2",
            notification_type="exam_paper",
        )
    except Exception:  # noqa: BLE001 - notification is a convenience, never a gate
        logger.warning("exam assignment notification failed", exc_info=True)


# ══════════════════════════════════════════════════════════════════════
# Examination setup lookups
#
# The examination branch cannot read /api/v2/admin/* (admin-console gate), so
# the setup form reads its dependent options here, scoped to the institution.
# ══════════════════════════════════════════════════════════════════════


@setup_router.get("/categories")
async def setup_categories(
    ctx: AuthContext = Depends(require_any(*_EXAM_READ)),
):
    factory = get_session_factory()
    async with factory() as session:
        return await ExamSetupService.categories(session, ctx=ctx)


@setup_router.get("/departments")
async def setup_departments(
    ctx: AuthContext = Depends(require_any(*_EXAM_READ)),
):
    factory = get_session_factory()
    async with factory() as session:
        return await ExamSetupService.departments(session)


@setup_router.get("/programs")
async def setup_programs(
    department_id: str | None = Query(None, max_length=20),
    ctx: AuthContext = Depends(require_any(*_EXAM_READ)),
):
    factory = get_session_factory()
    async with factory() as session:
        return await ExamSetupService.programs(session, department_id=department_id)


@setup_router.get("/sections")
async def setup_sections(
    academic_year: str | None = Query(None, max_length=20),
    semester: str | None = Query(None, max_length=20),
    department_id: str | None = Query(None, max_length=20),
    ctx: AuthContext = Depends(require_any(*_EXAM_READ)),
):
    factory = get_session_factory()
    async with factory() as session:
        return await ExamSetupService.sections(
            session,
            academic_year=academic_year,
            semester=semester,
            department_id=department_id,
        )


@setup_router.get("/subjects")
async def setup_subjects(
    department_id: str | None = Query(None, max_length=20),
    ctx: AuthContext = Depends(require_any(*_EXAM_READ)),
):
    factory = get_session_factory()
    async with factory() as session:
        return await ExamSetupService.subjects(session, department_id=department_id)


# ══════════════════════════════════════════════════════════════════════
# Institution preferences
#
# Reading is open to everyone who may read a paper (faculty included), because
# the designer needs the palette and field visibility to render. Writing is a
# branch decision: it changes the institution's own templates.
# ══════════════════════════════════════════════════════════════════════


@setup_router.get("/preferences")
async def get_exam_preferences(
    ctx: AuthContext = Depends(require_any(*_EXAM_READ)),
):
    factory = get_session_factory()
    async with factory() as session:
        return await exam_preferences.get_preferences(session, ctx=ctx)


@setup_router.put("/preferences")
async def update_exam_preferences(
    body: ExamPreferencesUpdate,
    ctx: AuthContext = Depends(
        authorize(permissions=[Permission.EXAM_TEMPLATE_MANAGE])
    ),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await exam_preferences.update_preferences(
                session,
                ctx=ctx,
                values=body.model_dump(exclude_unset=True),
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@setup_router.post("/design-blocks/{block_id}", status_code=status.HTTP_201_CREATED)
async def save_exam_design_block(
    body: DesignBlockIn,
    block_id: str = Path(..., min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9_-]*$"),
    ctx: AuthContext = Depends(
        authorize(permissions=[Permission.EXAM_TEMPLATE_MANAGE])
    ),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await exam_preferences.save_design_block(
                session,
                ctx=ctx,
                block_id=block_id,
                name=body.name,
                category=body.category,
                payload=body.payload,
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc


@setup_router.delete("/design-blocks/{block_id}")
async def delete_exam_design_block(
    block_id: str = Path(..., min_length=1, max_length=64, pattern=r"^[a-z0-9][a-z0-9_-]*$"),
    ctx: AuthContext = Depends(
        authorize(permissions=[Permission.EXAM_TEMPLATE_MANAGE])
    ),
):
    factory = get_session_factory()
    async with factory() as session:
        try:
            return await exam_preferences.delete_design_block(
                session, ctx=ctx, block_id=block_id
            )
        except ExamManagementError as exc:
            raise _fail(exc) from exc
