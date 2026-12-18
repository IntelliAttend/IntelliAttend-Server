"""Phase 11 — official question-paper PDFs.

Covers the HTML renderer contract, immutable-version integrity, branch-only
authorization, artifact storage and the audit trail. Browser rendering is
mocked for speed; a real Chromium render is available behind
``RUN_PDF_RENDER_TESTS=1``.
"""

from __future__ import annotations

import copy
import os
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from app.core.authorization import AuthContext
from app.core.rbac.permissions import Permission
from app.core.tenancy.context import TenantContext, set_tenant_context
from app.models.exam_management import (
    ExamPaperPdf,
    ExamPaperQuestion,
    ExamPaperSubmission,
    ExamPaperVersion,
)
from app.models.tenant_audit import TenantAuditEvent
from app.modules.exam_management import pdf_renderer
from app.modules.exam_management.errors import (
    ExamConflictError,
    ExamForbiddenError,
    ExamNotFoundError,
)
from app.modules.exam_management.schemas import DraftQuestionIn, DraftSave
from app.modules.exam_management.service import (
    AssignmentService,
    ExaminationService,
    PaperService,
    PdfService,
    TemplateService,
    canonical_hash,
)

TENANT = "tenant_a"
OTHER_TENANT = "tenant_b"

BRANCH = [
    Permission.EXAM_TEMPLATE_MANAGE,
    Permission.EXAM_PAPER_MANAGE,
    Permission.EXAM_PAPER_ASSIGN,
    Permission.EXAM_PAPER_REVIEW,
]
FACULTY = [Permission.EXAM_PAPER_CONTRIBUTE]

_RECENT = object()


def make_ctx(
    user_id: str = "u-admin",
    *,
    role: str = "admin",
    institution_id: str = TENANT,
    permissions: list[Permission] | None = None,
    auth_time: int | None | object = _RECENT,
) -> AuthContext:
    if auth_time is _RECENT:
        auth_time = int(datetime.now(UTC).timestamp())
    return AuthContext(
        uid=user_id,
        user_id=user_id,
        email=f"{user_id}@example.com",
        name=user_id,
        role=role,
        institution_id=institution_id,
        permissions=[p.value for p in (permissions if permissions is not None else BRANCH)],
        auth_time=auth_time,  # type: ignore[arg-type]
    )


# ── Renderer HTML contract ─────────────────────────────────────────────


def _doc(*nodes):
    return {"type": "doc", "content": list(nodes)}


def _p(text):
    return {"type": "paragraph", "content": [{"type": "text", "text": text}]}


def _math(latex, block=False):
    return {"type": "blockMath" if block else "inlineMath", "attrs": {"latex": latex}}


def _table():
    return {
        "type": "table",
        "content": [
            {
                "type": "tableRow",
                "content": [
                    {"type": "tableHeader", "content": [_p("Item")]},
                    {"type": "tableHeader", "content": [_p("Value")]},
                ],
            },
            {
                "type": "tableRow",
                "content": [
                    {"type": "tableCell", "content": [_p("A")]},
                    {"type": "tableCell", "content": [_p("1")]},
                ],
            },
        ],
    }


def _design(*, size="A4", orientation="portrait", border=False, header=True, footer=True):
    def text_block(text_value, align="left"):
        return {
            "enabled": True,
            "text": text_value,
            "font_family": "inter",
            "font_size": 9,
            "font_weight": 400,
            "text_align": align,
            "line_height": 1.35,
            "letter_spacing": 0,
            "color": "#475569",
            "margin_top": 0,
            "margin_bottom": 0,
        }

    return {
        "page": {
            "size": size,
            "orientation": orientation,
            "margins": {"top": 20, "right": 18, "bottom": 18, "left": 18},
            "background": "#ffffff",
            "border": {
                "enabled": border,
                "width": 0.6,
                "style": "solid",
                "color": "#1d4ed8",
                "inset": 6,
            },
            "print_sides": "single",
        },
        "header": {
            "enabled": header,
            "height": 30,
            "gap": 10,
            "vertical_align": "center",
            "left_logo": {
                "enabled": True,
                "artifact_id": None,
                "width": 18,
                "height": 18,
                "align": "left",
                "valign": "center",
                "fit": "contain",
                "radius": 0,
                "border": {"width": 0, "style": "solid", "color": "#cbd5e1"},
            },
            "institution": {
                "enabled": True,
                "name": "MRCET Hyderabad",
                "details": "Maisammaguda\nAffiliated to JNTUH",
                "font_family": "inter",
                "font_size": 15,
                "font_weight": 700,
                "text_align": "center",
                "line_height": 1.25,
                "letter_spacing": 0,
                "color": "#0f172a",
                "margin_top": 0,
                "margin_bottom": 0,
            },
            "right_logo": {
                "enabled": True,
                "artifact_id": None,
                "width": 22,
                "height": 16,
                "align": "right",
                "valign": "center",
                "fit": "contain",
                "radius": 0,
                "border": {"width": 0, "style": "solid", "color": "#cbd5e1"},
            },
            "separator": {
                "enabled": True,
                "width": 0.75,
                "style": "solid",
                "color": "#0f172a",
                "spacing": 3,
            },
        },
        "footer": {
            "enabled": footer,
            "height": 16,
            "gap": 8,
            "left_text": text_block("Examination Branch"),
            "center_text": text_block("Confidential", "center"),
            "right_text": text_block("IntelliAttend", "right"),
            "page_number": {
                "enabled": True,
                "format": "Page {page} of {pages}",
                "font_family": "inter",
                "font_size": 9,
                "font_weight": 400,
                "text_align": "right",
                "line_height": 1.35,
                "letter_spacing": 0,
                "color": "#475569",
            },
            "separator": {
                "enabled": True,
                "width": 0.5,
                "style": "solid",
                "color": "#94a3b8",
                "spacing": 2,
            },
        },
        "body": {
            "font_family": "times",
            "font_size": 11,
            "font_weight": 400,
            "text_align": "left",
            "line_height": 1.6,
            "letter_spacing": 0,
            "element_spacing": 6,
            "color": "#0f172a",
        },
    }


def _sections():
    return [
        {
            "id": "s1",
            "title": "Section A",
            "instructions": "Answer all questions.",
            "section_order": 0,
        }
    ]


def _questions():
    return [
        {
            "id": "q1",
            "section_id": "s1",
            "question_number": "1",
            "question_order": 0,
            "question_type": "descriptive",
            "marks": 5,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": _doc(
                {
                    "type": "paragraph",
                    "content": [
                        {"type": "text", "text": "Prove "},
                        _math("T(n) = O(\\log n)"),
                        {"type": "text", "text": "."},
                    ],
                },
                _math("\\sum_{i=1}^{n} i = \\frac{n(n+1)}{2}", block=True),
            ),
        },
        {
            "id": "q2",
            "section_id": "s1",
            "question_number": "2",
            "question_order": 1,
            "question_type": "mcq",
            "marks": 5,
            "choice_group": None,
            "choice_label": None,
            "options_json": [
                {"id": "o1", "text": "O(1)", "is_correct": False},
                {"id": "o2", "text": "O(log n)", "is_correct": True},
                {"id": "o3", "text": "O(n)", "is_correct": False},
            ],
            "content_json": _doc(_p("Complexity of binary search?")),
        },
        {
            "id": "q3",
            "section_id": "s1",
            "question_number": "3",
            "question_order": 2,
            "question_type": "descriptive",
            "marks": 10,
            "choice_group": "g1",
            "choice_label": "a",
            "options_json": None,
            "content_json": _doc(_p("Describe a linked list."), _table()),
        },
        {
            "id": "q4",
            "section_id": "s1",
            "question_number": "3",
            "question_order": 3,
            "question_type": "descriptive",
            "marks": 10,
            "choice_group": "g1",
            "choice_label": "b",
            "options_json": None,
            "content_json": _doc(_p("Describe a doubly linked list.")),
        },
    ]


def _build(**overrides):
    design = overrides.pop("design", _design())
    return pdf_renderer.build_pdf_html(
        design=design,
        paper={"paper_code": "EXM-1", "title": "Algorithms"},
        version_no=2,
        sections=_sections(),
        questions=_questions(),
        src_map={},
        left_logo=None,
        right_logo=None,
        paper_instructions="Time: 3 hours",
        **overrides,
    )


@pytest.mark.parametrize(
    ("size", "orientation", "expected"),
    [
        ("A4", "portrait", "210"),
        ("A4", "landscape", "297"),
        ("A3", "portrait", "297"),
        ("LEGAL", "portrait", "216"),
    ],
)
def test_pdf_html_page_size_and_orientation(size, orientation, expected):
    html = _build(design=_design(size=size, orientation=orientation))
    assert f"size: {expected}" in html or f"size: {float(expected)}" in html


def test_pdf_html_header_footer_logos_and_page_numbers():
    design = _design()
    left = pdf_renderer.fallback_logo_uri("left", 18, 18)
    right = pdf_renderer.fallback_logo_uri("right", 22, 16)
    html = pdf_renderer.build_pdf_html(
        design=design,
        paper={"paper_code": "EXM-1"},
        version_no=1,
        sections=_sections(),
        questions=_questions(),
        src_map={},
        left_logo=left,
        right_logo=right,
    )
    assert "MRCET Hyderabad" in html
    assert "Affiliated to JNTUH" in html
    assert "Examination Branch" in html
    assert "IntelliAttend" in html
    assert "counter(page)" in html
    assert "counter(pages)" in html
    assert "data:image/png;base64," in html
    assert "@top-left" in html and "@top-right" in html


def test_pdf_html_renders_content_math_options_and_or():
    html = _build()
    assert "Section A" in html
    assert "Answer all questions." in html
    assert "data-latex" in html
    assert "\\log n" in html or "log n" in html
    assert "O(log n)" in html  # every option is printed
    assert "is_correct" not in html
    assert "paper-table" in html
    assert ">OR<" in html


def test_pdf_html_tabular_layout_keeps_mcq_options():
    """Register-style (tabular) papers must not drop the option list."""
    design = _design()
    design["body"]["layout"] = "tabular"
    design["body"]["outcome_columns"] = {"co": True, "bcll": True, "marks": True}
    html = _build(design=design)
    assert "qt-row" in html
    assert "O(log n)" in html
    assert "mcq-options" in html
    assert "is_correct" not in html


def test_pdf_html_tabular_layout_prints_marks_in_template_bracket_notation():
    """The register grid keeps the template's `[NM]` marks notation and never
    invents a combined `[5+5]` value the template does not define."""
    design = _design()
    design["body"]["layout"] = "tabular"
    design["body"]["outcome_columns"] = {"co": True, "bcll": True, "marks": True}
    questions = [
        {
            "id": "q10",
            "section_id": "s1",
            "question_number": "10",
            "question_order": 0,
            "question_type": "descriptive",
            "marks": 0,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": {
                **_doc(_p("Answer both parts.")),
                "_ia": {
                    "client_ref": "q10",
                    "kind": "descriptive",
                    "marks_mode": "children_list",
                },
            },
        },
        {
            "id": "q11",
            "section_id": "s1",
            "question_number": "10(a)",
            "question_order": 1,
            "question_type": "short_answer",
            "marks": 5,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": {
                **_doc(_p("First part.")),
                "_ia": {"client_ref": "q11", "parent_ref": "q10"},
            },
        },
        {
            "id": "q12",
            "section_id": "s1",
            "question_number": "10(b)",
            "question_order": 2,
            "question_type": "short_answer",
            "marks": 5,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": {
                **_doc(_p("Second part.")),
                "_ia": {"client_ref": "q12", "parent_ref": "q10"},
            },
        },
    ]
    html = pdf_renderer.build_pdf_html(
        design=design,
        paper={"paper_code": "EXM-1", "title": "Algorithms"},
        version_no=1,
        sections=_sections(),
        questions=questions,
        src_map={},
        left_logo=None,
        right_logo=None,
    )
    assert html.count("[5M]") == 2  # both sub-questions, template notation
    assert "[5+5]" not in html


def test_pdf_html_missing_remote_image_is_placeholder_not_fetched():
    questions = _questions()
    questions[0]["content_json"] = _doc(
        _p("See diagram"),
        {"type": "image", "attrs": {"src": "https://evil.example/x.png", "alt": "diagram"}},
    )
    html = pdf_renderer.build_pdf_html(
        design=_design(),
        paper={"paper_code": "EXM-1"},
        version_no=1,
        sections=_sections(),
        questions=questions,
        src_map={},
        left_logo=None,
        right_logo=None,
    )
    assert "https://evil.example/x.png" not in html
    assert "image-missing" in html


def test_pdf_html_page_border_is_drawn():
    html = _build(design=_design(border=True))
    assert "<svg" in html or "image/svg" in html
    assert "1d4ed8" in html
    assert "background-image:url" in html
    # The frame is painted against the physical page, inset from the sheet
    # edge, not inset inside the text area (which crossed the header/rows).
    assert "background-position:-" in html
    assert "background-size:210mm 297mm" in html
    assert "viewBox%3D%220%200%20210%20297%22" in html


def test_pdf_html_applies_section_styles_and_canvas_elements():
    design = _design()
    design["sections"] = [
        {
            "id": "s1",
            "title": "Section A",
            "title_style": {
                "font_size": 13,
                "font_weight": 700,
                "italic": True,
                "underline": True,
                "text_align": "right",
                "offset_y": 2,
            },
            "instructions_style": {
                "font_size": 9,
                "italic": True,
                "text_align": "left",
            },
        }
    ]
    design["elements"] = [
        {"id": "c1", "type": "text", "x": 12, "y": 40, "width": 40, "text": "Custom"},
        {"id": "c2", "type": "line", "x": 5, "y": 60, "width": 80},
        {"id": "c3", "type": "rectangle", "x": 8, "y": 70, "width": 30, "height": 20},
    ]
    html = _build(design=design)
    assert "font-style:italic" in html
    assert "text-decoration:underline" in html
    assert "text-align:right" in html
    assert "Custom" in html
    # Canvas elements carry absolute/fixed positioning for the PDF page.
    assert "position:fixed" in html or "position:absolute" in html
    assert "z-index:9" in html


def test_pdf_header_tokens_resolve_to_examination_values():
    design = _design()
    design["header"]["left_text"] = {
        "enabled": True,
        "text": "Code No: R22A6602",
        "font_family": "inter",
        "font_size": 10,
        "font_weight": 700,
        "text_align": "left",
        "line_height": 1.35,
        "letter_spacing": 0,
        "color": "#0f172a",
        "margin_top": 0,
        "margin_bottom": 0,
        "boxed": False,
    }
    design["header"]["right_text"] = {
        "enabled": True,
        "text": "R22",
        "font_family": "inter",
        "font_size": 11,
        "font_weight": 700,
        "text_align": "right",
        "line_height": 1.35,
        "letter_spacing": 0,
        "color": "#0f172a",
        "margin_top": 0,
        "margin_bottom": 0,
        "boxed": True,
    }
    html = pdf_renderer.build_pdf_html(
        design=design,
        paper={
            "paper_code": "EXM-1",
            "title": "Machine Learning",
            "subject_name": "Machine Learning",
            "subject_code": "R22A6602",
            "regulation": "R22",
            "exam_date": "2024-11-18",
            "exam_time": "10:00",
            "course": "I",
            "duration": "3 hours",
            "max_marks": "80",
        },
        version_no=1,
        sections=_sections(),
        questions=_questions(),
        src_map={},
        left_logo=None,
        right_logo=None,
        paper_instructions=None,
    )
    # Legacy literals migrate to tokens and resolve to the examination values.
    assert "Code No: R22A6602" in html
    assert ">R22<" in html
    # The examination details block is auto-populated from setup and shows only
    # Date / Time / Subject / Maximum marks in a two-column, two-row grid.
    assert "10:00" in html
    assert "Machine Learning" in html
    assert "80" in html
    assert "Subject code:" not in html
    assert "Course / Semester" not in html
    assert "3 hours" not in html


# ── Fixtures: fast renderer + in-memory store ─────────────────────────

FAKE_PDF = b"%PDF-1.4\n% test pdf\n%%EOF\n"


class FakeStore:
    def __init__(self):
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.fail_put = False
        self.fail_get = False

    async def put(self, key, data, content_type):
        if self.fail_put:
            raise RuntimeError("store down")
        self.objects[key] = (data, content_type)

    async def get(self, key):
        if self.fail_get:
            raise RuntimeError("store down")
        return self.objects[key]

    async def delete(self, key):
        return self.objects.pop(key, None) is not None

    async def head(self, key):
        return key in self.objects

    async def presign(self, key, *, seconds=300):
        raise RuntimeError("local adapter does not presign")


@pytest.fixture
def fake_store(monkeypatch):
    store = FakeStore()
    import app.services.storage.object_store as object_store

    monkeypatch.setattr(object_store, "_store", store)
    return store


@pytest.fixture
def fast_renderer(monkeypatch):
    async def fake_render(html_content):
        assert "doctype html" in html_content
        return FAKE_PDF

    monkeypatch.setattr(pdf_renderer, "render_html_to_pdf", fake_render)
    monkeypatch.setattr(pdf_renderer, "count_pdf_pages", lambda data: 1)


# ── Service helpers ───────────────────────────────────────────────────


async def _add_faculty(session, user_id="u-fac"):
    from app.models.user import User

    session.add(
        User(
            id=user_id,
            institution_id=TENANT,
            email=f"{user_id}@example.com",
            role="faculty",
            name=user_id,
            auth_status="active",
            is_active=True,
        )
    )
    await session.flush()


async def _paper(session, ctx, *, submit=True, design=None):
    await TemplateService.create(
        session,
        ctx,
        name="PDF Template",
        code="pdf-tpl",
        description=None,
        design_json=design or _design(),
        schema_version=2,
        branding_locked=True,
    )
    templates = await TemplateService.list(session, institution_id=TENANT)
    template_id = next(t["id"] for t in templates if t["code"] == "pdf-tpl")
    exam = await ExaminationService.create(
        session,
        ctx,
        fields={
            "name": "Mid Term",
            "category": "mid_term",
            "academic_year": "2026-27",
            "settings_json": {"max_marks": 10, "instructions": "Answer all questions."},
        },
    )
    paper = await PaperService.create(
        session,
        ctx,
        fields={
            "examination_id": exam["id"],
            "template_id": template_id,
            "title": "Algorithms",
            "subject_name": "Algorithms",
        },
    )
    if not submit:
        return paper, paper["current_version"]["id"]

    await _add_faculty(session)
    await AssignmentService.assign(
        session,
        ctx,
        paper["id"],
        faculty_user_id="u-fac",
        deadline_at=None,
        token_expires_at=None,
        instructions=None,
    )
    faculty = make_ctx("u-fac", role="faculty", permissions=FACULTY)
    await PaperService.save_draft(
        session,
        faculty,
        paper["id"],
        DraftSave(
            questions=[
                DraftQuestionIn(question_type="descriptive", marks=5, prompt_text="Question one"),
                DraftQuestionIn(question_type="descriptive", marks=5, prompt_text="Question two"),
            ]
        ),
    )
    out = await PaperService.submit(session, faculty, paper["id"])
    return paper, out["version_id"]


# ── Version integrity ─────────────────────────────────────────────────


async def test_pdf_rejects_draft_version(session, fake_store, fast_renderer):
    ctx = make_ctx()
    paper, version_id = await _paper(session, ctx, submit=False)
    with pytest.raises(ExamConflictError) as exc:
        await PdfService.generate(session, ctx, paper["id"], version_id)
    assert exc.value.code == "VERSION_NOT_SUBMITTED"


async def test_pdf_generates_for_submitted_version_with_hash(
    session, fake_store, fast_renderer
):
    ctx = make_ctx()
    paper, version_id = await _paper(session, ctx)
    row = await PdfService.generate(session, ctx, paper["id"], version_id)

    assert row["status"] == "completed"
    assert row["revision"] == 1
    assert row["version_id"] == version_id
    assert row["version_no"] == 1
    assert row["page_count"] == 1
    assert row["file_name"].endswith("v1.pdf")

    version = (
        await session.execute(select(ExamPaperVersion).where(ExamPaperVersion.id == version_id))
    ).scalar_one()
    assert row["content_hash"] == version.content_hash
    assert fake_store.objects  # bytes stored through the ledger


async def test_pdf_deduplicates_without_explicit_regeneration(
    session, fake_store, fast_renderer
):
    ctx = make_ctx()
    paper, version_id = await _paper(session, ctx)
    first = await PdfService.generate(session, ctx, paper["id"], version_id)
    second = await PdfService.generate(session, ctx, paper["id"], version_id)
    assert second["id"] == first["id"]
    assert second["revision"] == 1
    count = (
        await session.execute(
            select(func.count()).select_from(ExamPaperPdf).where(
                ExamPaperPdf.paper_id == paper["id"]
            )
        )
    ).scalar_one()
    assert count == 1


async def test_pdf_regeneration_adds_revision_and_keeps_history(
    session, fake_store, fast_renderer
):
    ctx = make_ctx()
    paper, version_id = await _paper(session, ctx)
    first = await PdfService.generate(session, ctx, paper["id"], version_id)
    second = await PdfService.generate(
        session, ctx, paper["id"], version_id, regenerate=True
    )
    assert second["revision"] == 2
    assert second["id"] != first["id"]

    rows = (
        await session.execute(
            select(ExamPaperPdf)
            .where(ExamPaperPdf.paper_id == paper["id"])
            .order_by(ExamPaperPdf.revision)
        )
    ).scalars().all()
    assert [r.revision for r in rows] == [1, 2]
    assert rows[0].is_current is False
    assert rows[1].is_current is True
    # Both revisions remain downloadable records; the old one is never rewritten.
    assert rows[0].artifact_id is not None
    assert rows[1].artifact_id is not None


async def test_pdf_detects_tampered_version_rows(session, fake_store, fast_renderer):
    ctx = make_ctx()
    paper, version_id = await _paper(session, ctx)
    question = (
        await session.execute(
            select(ExamPaperQuestion).where(
                ExamPaperQuestion.paper_version_id == version_id
            )
        )
    ).scalars().first()
    question.content_json = {"type": "doc", "content": []}
    await session.flush()

    with pytest.raises(ExamConflictError) as exc:
        await PdfService.generate(session, ctx, paper["id"], version_id)
    assert exc.value.code == "SNAPSHOT_HASH_MISMATCH"


async def test_pdf_tampered_snapshot_hash_detected(session, fake_store, fast_renderer):
    ctx = make_ctx()
    paper, version_id = await _paper(session, ctx)
    version = (
        await session.execute(select(ExamPaperVersion).where(ExamPaperVersion.id == version_id))
    ).scalar_one()
    version.content_hash = "0" * 64
    await session.flush()

    with pytest.raises(ExamConflictError) as exc:
        await PdfService.generate(session, ctx, paper["id"], version_id)
    assert exc.value.code == "SNAPSHOT_HASH_MISMATCH"


async def test_pdf_accepts_reordered_legacy_snapshot(session, fake_store, fast_renderer):
    """A snapshot frozen in a different row order still describes the same paper.

    Submission once read the rows without an ORDER BY, and older snapshots
    serialised an empty ``metadata_json`` as null/omitted. Neither is a content
    change, so a historical version must still render while its hash stays
    self-consistent with its own stored snapshot.
    """
    ctx = make_ctx()
    paper, version_id = await _paper(session, ctx)
    version = (
        await session.execute(select(ExamPaperVersion).where(ExamPaperVersion.id == version_id))
    ).scalar_one()

    legacy = copy.deepcopy(version.content_snapshot)
    legacy["sections"] = list(reversed(legacy["sections"]))
    legacy["questions"] = list(reversed(legacy["questions"]))
    for section in legacy["sections"]:
        section.pop("metadata_json", None)
    version.content_snapshot = legacy
    version.content_hash = canonical_hash(legacy)

    submission = (
        await session.execute(
            select(ExamPaperSubmission).where(
                ExamPaperSubmission.version_id == version_id
            )
        )
    ).scalar_one()
    submission.content_snapshot = copy.deepcopy(legacy)
    submission.content_hash = version.content_hash
    await session.flush()

    row = await PdfService.generate(session, ctx, paper["id"], version_id)
    assert row["status"] == "completed"
    assert row["version_id"] == version_id
    assert row["content_hash"] == version.content_hash


async def test_pdf_detects_section_content_change(session, fake_store, fast_renderer):
    """The relaxed comparison still fails closed on a real edit."""
    ctx = make_ctx()
    paper, version_id = await _paper(session, ctx)
    question = (
        await session.execute(
            select(ExamPaperQuestion).where(
                ExamPaperQuestion.paper_version_id == version_id
            )
        )
    ).scalars().first()
    question.question_number = f"{question.question_number}+edited"
    await session.flush()

    with pytest.raises(ExamConflictError) as exc:
        await PdfService.generate(session, ctx, paper["id"], version_id)
    assert exc.value.code == "SNAPSHOT_HASH_MISMATCH"


async def test_pdf_new_version_gets_its_own_pdf(session, fake_store, fast_renderer):
    ctx = make_ctx()
    paper, v1 = await _paper(session, ctx)
    first = await PdfService.generate(session, ctx, paper["id"], v1)

    # Reopen the locked version and re-submit to create version 2.
    faculty = make_ctx("u-fac", role="faculty", permissions=FACULTY)
    await PaperService.reopen(session, faculty, paper["id"])
    await PaperService.save_draft(
        session,
        faculty,
        paper["id"],
        DraftSave(
            questions=[
                DraftQuestionIn(
                    question_type="descriptive", marks=10, prompt_text="Updated question"
                )
            ]
        ),
    )
    resubmitted = await PaperService.submit(session, faculty, paper["id"])
    v2 = resubmitted["version_id"]
    assert v2 != v1
    second = await PdfService.generate(session, ctx, paper["id"], v2)

    assert second["version_id"] == v2
    assert second["version_no"] == 2
    assert second["id"] != first["id"]
    assert second["revision"] == 1

    listed = await PdfService.list_for_paper(session, ctx, paper["id"])
    version_nos = {item["version_no"] for item in listed["items"]}
    assert version_nos == {1, 2}


# ── Security ──────────────────────────────────────────────────────────


async def test_pdf_faculty_cannot_generate(session, fake_store, fast_renderer):
    ctx = make_ctx()
    paper, version_id = await _paper(session, ctx)
    faculty = make_ctx("u-fac", role="faculty", permissions=FACULTY)
    with pytest.raises(ExamForbiddenError) as exc:
        await PdfService.generate(session, faculty, paper["id"], version_id)
    assert exc.value.code == "PDF_FORBIDDEN"


async def test_pdf_faculty_cannot_list_or_download(session, fake_store, fast_renderer):
    ctx = make_ctx()
    paper, version_id = await _paper(session, ctx)
    row = await PdfService.generate(session, ctx, paper["id"], version_id)
    faculty = make_ctx("u-fac", role="faculty", permissions=FACULTY)

    with pytest.raises(ExamForbiddenError):
        await PdfService.list_for_paper(session, faculty, paper["id"])
    with pytest.raises(ExamForbiddenError):
        await PdfService.download(session, faculty, paper["id"], row["id"])


async def test_pdf_cross_tenant_paper_is_not_found(session, fake_store, fast_renderer):
    ctx = make_ctx()
    paper, version_id = await _paper(session, ctx)

    set_tenant_context(
        TenantContext(tenant_id=OTHER_TENANT, user_id="u-2", role="admin")
    )
    other_ctx = make_ctx("u-2", institution_id=OTHER_TENANT)
    with pytest.raises(ExamNotFoundError) as exc:
        await PdfService.generate(session, other_ctx, paper["id"], version_id)
    assert exc.value.code == "PAPER_NOT_FOUND"


async def test_pdf_unknown_version_or_foreign_pdf_id_rejected(
    session, fake_store, fast_renderer
):
    ctx = make_ctx()
    paper, version_id = await _paper(session, ctx)
    with pytest.raises(ExamNotFoundError) as exc:
        await PdfService.generate(session, ctx, paper["id"], "does-not-exist")
    assert exc.value.code == "PAPER_VERSION_NOT_FOUND"

    await PdfService.generate(session, ctx, paper["id"], version_id)
    with pytest.raises(ExamNotFoundError) as exc:
        await PdfService.get(session, ctx, paper["id"], "other-pdf")
    assert exc.value.code == "PDF_NOT_FOUND"


async def test_pdf_failed_row_is_not_downloadable(session, fake_store, fast_renderer):
    ctx = make_ctx()
    paper, version_id = await _paper(session, ctx)
    failed = ExamPaperPdf(
        institution_id=TENANT,
        paper_id=paper["id"],
        version_id=version_id,
        version_no=1,
        revision=1,
        status="failed",
        is_current=False,
        error_code="PDF_RENDER_FAILED",
    )
    from app.core.tenancy.repository import stamp_instance

    stamp_instance(failed)
    session.add(failed)
    await session.flush()

    with pytest.raises(ExamConflictError) as exc:
        await PdfService.download(session, ctx, paper["id"], failed.id)
    assert exc.value.code == "PDF_NOT_READY"


# ── Storage ───────────────────────────────────────────────────────────


async def test_pdf_download_round_trips_stored_bytes(session, fake_store, fast_renderer):
    ctx = make_ctx()
    paper, version_id = await _paper(session, ctx)
    row = await PdfService.generate(session, ctx, paper["id"], version_id)

    data, file_name, mime = await PdfService.download(
        session, ctx, paper["id"], row["id"]
    )
    assert data == FAKE_PDF
    assert file_name.endswith(".pdf")
    assert mime == "application/pdf"


async def test_pdf_storage_failure_records_failed_generation(
    session, fake_store, fast_renderer
):
    fake_store.fail_put = True
    ctx = make_ctx()
    paper, version_id = await _paper(session, ctx)

    with pytest.raises(Exception) as exc:
        await PdfService.generate(session, ctx, paper["id"], version_id)
    assert getattr(exc.value, "code", "") in {"STORAGE_UNAVAILABLE", "PDF_STORAGE_UNAVAILABLE"}

    failed = (
        await session.execute(
            select(ExamPaperPdf).where(ExamPaperPdf.paper_id == paper["id"])
        )
    ).scalars().all()
    assert len(failed) == 1
    assert failed[0].status == "failed"
    assert failed[0].is_current is False


async def test_pdf_download_storage_failure_is_503(session, fake_store, fast_renderer):
    ctx = make_ctx()
    paper, version_id = await _paper(session, ctx)
    row = await PdfService.generate(session, ctx, paper["id"], version_id)
    fake_store.fail_get = True

    with pytest.raises(Exception) as exc:
        await PdfService.download(session, ctx, paper["id"], row["id"])
    assert getattr(exc.value, "code", "") == "PDF_STORAGE_UNAVAILABLE"


# ── Audit ─────────────────────────────────────────────────────────────


async def test_pdf_audit_trail_has_no_content_or_storage_urls(
    session, fake_store, fast_renderer
):
    ctx = make_ctx()
    paper, version_id = await _paper(session, ctx)
    row = await PdfService.generate(session, ctx, paper["id"], version_id)
    await PdfService.download(session, ctx, paper["id"], row["id"])

    events = (
        await session.execute(
            select(TenantAuditEvent).where(
                TenantAuditEvent.action.like("EXAM_PAPER_PDF_%")
            )
        )
    ).scalars().all()
    actions = {e.action for e in events}
    assert "EXAM_PAPER_PDF_GENERATION_REQUESTED" in actions
    assert "EXAM_PAPER_PDF_GENERATED" in actions
    assert "EXAM_PAPER_PDF_DOWNLOADED" in actions

    serialized = repr([e.detail for e in events])
    assert "Question one" not in serialized
    assert "storage_path" not in serialized
    assert "http" not in serialized
    for event in events:
        assert event.detail.get("paper_id") == paper["id"]
        assert event.detail.get("version_id") == version_id


# ── Design schema v4 and content node contract (Phase A) ──────────────


def test_normalise_design_preserves_v4_section_and_header_metadata():
    design = pdf_renderer.normalise_design(
        {
            "meta": {
                "name": "School paper",
                "audience": "school",
                "level": "primary",
                "language": "en",
                "tags": ["term-1", ""],
            },
            "header": {
                "rows": [
                    {"id": "r1", "left": "Class V", "center": "Catechism", "right": "2026"},
                ],
                "roll_no": {"rows": 2, "columns": 10, "show_index": True, "box_style": "underline"},
            },
            "body": {"question_gap_mm": 7, "keep_blocks_together": True},
            "exam": {
                "layout": "stacked",
                "extra_rows": [{"id": "x1", "label": "Semester", "value": "IV"}],
            },
            "sections": [
                {
                    "id": "s1",
                    "title": "Section A",
                    "marks_label": "Max. Marks",
                    "marks_alignment": "center",
                    "keep_together": True,
                }
            ],
        }
    )
    assert design["meta"]["audience"] == "school"
    assert design["meta"]["tags"] == ["term-1"]
    assert design["header"]["rows"][0]["left"] == "Class V"
    assert design["header"]["roll_no"]["rows"] == 2
    assert design["header"]["roll_no"]["show_index"] is True
    assert design["body"]["question_gap_mm"] == 7
    assert design["body"]["keep_blocks_together"] is True
    assert design["exam"]["layout"] == "stacked"
    assert design["exam"]["extra_rows"][0]["value"] == "IV"
    assert design["sections"][0]["marks_label"] == "Max. Marks"
    assert design["sections"][0]["keep_together"] is True


def test_normalise_design_clamps_and_defaults_v4_fields():
    design = pdf_renderer.normalise_design(
        {
            "header": {"roll_no": {"rows": 999, "box_style": "diagonal"}},
            "body": {"question_gap_mm": -5},
            "exam": {"layout": "magazine"},
            "sections": [{"id": "s1", "marks_alignment": "middle"}],
        }
    )
    assert design["header"]["roll_no"]["rows"] == 10
    assert design["header"]["roll_no"]["box_style"] == "box"
    assert design["body"]["question_gap_mm"] == 0
    assert design["exam"]["layout"] == "inline"
    assert design["sections"][0]["marks_alignment"] == "right"
    assert design["meta"]["language"] == "en"


def test_unknown_content_nodes_are_visible_not_dropped():
    html = pdf_renderer._render_node(
        {
            "type": "mysteryBlock",
            "content": [{"type": "text", "text": "still here"}],
        },
        {},
    )
    assert "Unsupported content: mysteryBlock" in html
    assert "still here" in html


def test_ia_image_resolves_by_artifact_id():
    html = pdf_renderer._render_node(
        {
            "type": "iaImage",
            "attrs": {"artifact_id": "artifact-1", "alt": "diagram"},
        },
        {"artifact-1": "data:image/png;base64,AAAA"},
    )
    assert 'src="data:image/png;base64,AAAA"' in html
    assert 'alt="diagram"' in html


def test_canvas_image_element_emits_an_img_tag():
    html = pdf_renderer._canvas_elements_html(
        [
            {
                "type": "image",
                "page": "first",
                "x": 10,
                "y": 10,
                "width": 30,
                "height": 20,
                "z": 1,
                "rotation": 0,
                "artifact_id": "artifact-1",
                "fill": "#ffffff",
                "fill_opacity": 0,
                "border": {"width": 0, "style": "solid", "color": "#cbd5e1"},
                "radius": 0,
                "fit": "contain",
            }
        ],
        {"top": 10, "right": 10, "bottom": 10, "left": 10},
        {"artifact-1": "data:image/png;base64,AAAA"},
    )
    assert "<img" in html
    assert "data:image/png;base64,AAAA" in html


@pytest.mark.skipif(
    not os.getenv("RUN_PDF_RENDER_TESTS"), reason="set RUN_PDF_RENDER_TESTS=1 to enable"
)
def test_real_chromium_renders_valid_pdf():
    html = _build()
    import asyncio

    data = asyncio.run(pdf_renderer.render_html_to_pdf(html))
    assert data.startswith(b"%PDF")
    assert pdf_renderer.count_pdf_pages(data) >= 1


# ── Real Chromium render of every Phase B node ────────────────────────

# A 1x1 transparent PNG. The HTML resolves artifact ids to data URIs, so the
# renderer embeds real images rather than placeholders.
_TINY_PNG = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def _phase_b_questions():
    return [
        {
            "id": "q1",
            "section_id": "s1",
            "question_number": "1",
            "question_order": 0,
            "question_type": "short_answer",
            "marks": 1,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": _doc(
                {
                    "type": "paragraph",
                    "content": [
                        {"type": "text", "text": "Water boils at "},
                        {
                            "type": "iaBlank",
                            "attrs": {
                                "id": "b1",
                                "style": "dots",
                                "width_mm": 30,
                                "hint": "CFBLANK",
                            },
                        },
                    ],
                }
            ),
        },
        {
            "id": "q2",
            "section_id": "s1",
            "question_number": "2",
            "question_order": 1,
            "question_type": "descriptive",
            "marks": 4,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": _doc(
                _p("Match the following:"),
                {
                    "type": "iaMatching",
                    "attrs": {
                        "id": "m1",
                        "left_heading": "Column A",
                        "right_heading": "Column B",
                        "show_letters": True,
                        "left": [{"id": "l1", "text": "CML1"}, {"id": "l2", "text": "CML2"}],
                        "right": [{"id": "r1", "text": "CMR1"}, {"id": "r2", "text": "CMR2"}],
                    },
                },
            ),
        },
        {
            "id": "q3",
            "section_id": "s1",
            "question_number": "3",
            "question_order": 2,
            "question_type": "descriptive",
            "marks": 4,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": _doc(
                _p("Arrange in order:"),
                {
                    "type": "iaOrdering",
                    "attrs": {
                        "id": "o1",
                        "style": "boxes",
                        "items": [{"id": "i1", "text": "COONE"}, {"id": "i2", "text": "COTWO"}],
                    },
                },
            ),
        },
        {
            "id": "q4",
            "section_id": "s1",
            "question_number": "4",
            "question_order": 3,
            "question_type": "descriptive",
            "marks": 4,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": _doc(
                _p("Look at the pictures:"),
                {
                    "type": "iaPictureGrid",
                    "attrs": {
                        "id": "pg1",
                        "columns": 2,
                        "item_height_mm": 28,
                        "items": [
                            {"id": "p1", "artifact_id": "cg-1", "caption": "CGCAP"},
                            {"id": "p2", "artifact_id": None, "caption": "CGCAPMISS"},
                        ],
                    },
                },
            ),
        },
        {
            "id": "q5",
            "section_id": "s1",
            "question_number": "5",
            "question_order": 4,
            "question_type": "descriptive",
            "marks": 4,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": _doc(
                _p("Label the diagram:"),
                {
                    "type": "iaLabelDiagram",
                    "attrs": {
                        "id": "ld1",
                        "artifact_id": "cl-1",
                        "show_bank": True,
                        "labels": [
                            {"id": "lb1", "x": 25, "y": 30, "text": "CLLAB"},
                        ],
                    },
                },
            ),
        },
        {
            "id": "q6",
            "section_id": "s1",
            "question_number": "6",
            "question_order": 5,
            "question_type": "descriptive",
            "marks": 1,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": _doc(
                _p("From a newer client:"),
                {
                    "type": "mysteryBlock",
                    "content": [{"type": "text", "text": "CUNKNOWNBODY"}],
                },
            ),
        },
        {
            "id": "q7",
            "section_id": "s1",
            "question_number": "7",
            "question_order": 6,
            "question_type": "descriptive",
            "marks": 1,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": _doc(
                _p("Inline picture:"),
                {"type": "iaImage", "attrs": {"artifact_id": "ci-1", "alt": "CINLINE"}},
            ),
        },
    ]


@pytest.mark.skipif(
    not os.getenv("RUN_PDF_RENDER_TESTS"), reason="set RUN_PDF_RENDER_TESTS=1 to enable"
)
def test_real_chromium_renders_every_phase_b_node():
    src_map = {
        "cg-1": _TINY_PNG,
        "cl-1": _TINY_PNG,
        "ci-1": _TINY_PNG,
    }
    html = pdf_renderer.build_pdf_html(
        design=_design(),
        paper={"paper_code": "PHASE-B", "title": "Phase B nodes"},
        version_no=1,
        sections=[{"id": "s1", "title": "Section A", "section_order": 0}],
        questions=_phase_b_questions(),
        src_map=src_map,
        left_logo=None,
        right_logo=None,
        paper_instructions="Every Phase B node.",
    )

    # The HTML resolves artifact ids and prints a visible marker for the
    # unknown node.
    assert 'class="ia-blank' in html
    assert 'class="ia-matching"' in html
    assert 'class="ia-ordering"' in html
    assert 'class="ia-picture-grid"' in html
    assert 'class="ia-label-diagram"' in html
    assert 'class="unknown-node"' in html
    assert html.count("data:image/png;base64") >= 3

    import asyncio
    import io
    import re

    from pypdf import PdfReader

    data = asyncio.run(pdf_renderer.render_html_to_pdf(html))
    assert data.startswith(b"%PDF")
    assert pdf_renderer.count_pdf_pages(data) >= 1

    reader = PdfReader(io.BytesIO(data))
    text = " ".join((page.extract_text() or "") for page in reader.pages)
    # Some embedded fonts make PDF text extraction insert spaces between
    # glyphs, so compare with whitespace removed rather than trusting spacing.
    compact = re.sub(r"\s+", "", text)
    for token in [
        "CFBLANK",
        "CML1",
        "CMR1",
        "COONE",
        "COTWO",
        "CGCAP",
        "CGCAPMISS",
        "CLLAB",
        "CUNKNOWNBODY",
        "[Unsupported content: mysteryBlock]",
        "[picture]",
    ]:
        assert re.sub(r"\s+", "", token) in compact, token
    assert compact.count("Unsupportedcontent:") == 1


def _phase_c_questions():
    stimulus_content = {
        **_doc(_p("CONCEUPON A time there was a river.")),
        "_ia": {"client_ref": "cq5", "kind": "comprehension"},
    }
    child_content = {
        **_doc(_p("CCHILD why did the river dry?")),
        "_ia": {"client_ref": "cq6", "parent_ref": "cq5", "kind": "short_answer"},
    }
    return [
        {
            "id": "q1",
            "section_id": "s1",
            "question_number": "1",
            "question_order": 0,
            "question_type": "descriptive",
            "marks": 2,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": _doc(
                _p("Trace and write:"),
                {"type": "iaTraceRow", "attrs": {"id": "t1", "text": "CTRACEA", "repeats": 3, "guide": "dotted", "baseline": True}},
            ),
        },
        {
            "id": "q2",
            "section_id": "s1",
            "question_number": "2",
            "question_order": 1,
            "question_type": "descriptive",
            "marks": 3,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": _doc(
                _p("Colour the picture:"),
                {"type": "iaDrawFrame", "attrs": {"id": "d1", "height_mm": 40, "background": "grid", "label": "CDRAW"}},
            ),
        },
        {
            "id": "q3",
            "section_id": "s1",
            "question_number": "3",
            "question_order": 2,
            "question_type": "descriptive",
            "marks": 5,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": _doc(
                _p("Write your answer:"),
                {"type": "iaAnswerLines", "attrs": {"lines": 4, "spacing_mm": 8, "ruled": True, "label": "CANSLINES"}},
            ),
        },
        {
            "id": "q4",
            "section_id": "s1",
            "question_number": "4",
            "question_order": 3,
            "question_type": "numerical",
            "marks": 4,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": _doc(
                _p("Show your working:"),
                {"type": "iaAnswerBox", "attrs": {"height_mm": 35, "guide": "dots", "border": True, "label": "CANBOX"}},
            ),
        },
        {
            "id": "q5",
            "section_id": "s1",
            "question_number": "5",
            "question_order": 4,
            "question_type": "descriptive",
            "marks": 0,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": stimulus_content,
        },
        {
            "id": "q6",
            "section_id": "s1",
            "question_number": "5(a)",
            "question_order": 5,
            "question_type": "short_answer",
            "marks": 2,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": child_content,
        },
        {
            "id": "q7",
            "section_id": "s1",
            "question_number": "6",
            "question_order": 6,
            "question_type": "descriptive",
            "marks": 2,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": _doc(
                _p("Before the break."),
                {"type": "iaPageBreak", "attrs": {}},
                _p("CAFTERBREAK on the next page."),
            ),
        },
    ]


@pytest.mark.skipif(
    not os.getenv("RUN_PDF_RENDER_TESTS"), reason="set RUN_PDF_RENDER_TESTS=1 to enable"
)
def test_real_chromium_renders_every_phase_c_node():
    html = pdf_renderer.build_pdf_html(
        design=_design(),
        paper={"paper_code": "PHASE-C", "title": "Phase C nodes"},
        version_no=1,
        sections=[{"id": "s1", "title": "Section A", "section_order": 0}],
        questions=_phase_c_questions(),
        src_map={},
        left_logo=None,
        right_logo=None,
        paper_instructions="Every Phase C node.",
    )

    assert "ia-trace-row" in html
    assert "ia-draw-frame" in html
    assert "ia-answer-lines" in html
    assert "ia-answer-box" in html
    assert "ia-stimulus" in html
    assert "ia-page-break" in html

    import asyncio
    import io
    import re

    from pypdf import PdfReader

    data = asyncio.run(pdf_renderer.render_html_to_pdf(html))
    assert data.startswith(b"%PDF")
    reader = PdfReader(io.BytesIO(data))
    # The forced page break guarantees more than one page.
    assert len(reader.pages) >= 2
    compact = re.sub(
        r"\s+",
        "",
        " ".join((page.extract_text() or "") for page in reader.pages),
    )
    for token in [
        "CTRACEA",
        "CDRAW",
        "CANSLINES",
        "CANBOX",
        "CONCEUPON",
        "CCHILD",
        "CAFTERBREAK",
    ]:
        assert token in compact, token
    assert "Unsupportedcontent:" not in compact


# ── Phase D: section marks, header rows, roll grid, extra rows ────────


def test_section_marks_formula_and_attempt_label_render():
    sections = [
        {
            "id": "s1",
            "title": "Section A",
            "section_order": 0,
            "instructions": "Answer any three.",
            "metadata_json": {
                "marks": {
                    "display": True,
                    "formula": "5 × 4 = 20",
                    "label": "Marks",
                    "alignment": "right",
                },
                "attempt": {"enabled": True, "answer_count": 3, "total_count": 4},
            },
        }
    ]
    html = pdf_renderer.build_pdf_html(
        design=_design(),
        paper={"paper_code": "PHASE-D"},
        version_no=1,
        sections=sections,
        questions=_questions(),
        src_map={},
        left_logo=None,
        right_logo=None,
    )
    assert "section-heading-row" in html
    assert "5 × 4 = 20" in html
    assert "section-marks" in html
    assert "section-attempt" in html
    assert "Answer any 3 of the following" in html


def test_header_rows_render_left_centre_right():
    design = _design()
    design["header"]["rows"] = [
        {
            "id": "r1",
            "left": "Code No: CS101",
            "center": "Regulation: R16",
            "right": "Time: 3 hours",
            "font_size": 10,
            "visible": True,
        },
        {
            "id": "r2",
            "left": "HIDDEN",
            "center": "",
            "right": "",
            "font_size": 10,
            "visible": False,
        },
    ]
    html = _build(design=design)
    assert "pheader-extra-row" in html
    assert "Code No: CS101" in html
    assert "Regulation: R16" in html
    assert "Time: 3 hours" in html
    assert "HIDDEN" not in html


def test_roll_grid_honours_rows_columns_index_and_style():
    design = _design()
    design["header"]["roll_no"] = {
        "enabled": True,
        "rows": 2,
        "columns": 5,
        "show_index": True,
        "box_style": "underline",
    }
    html = _build(design=design)
    assert 'class="rollno-cell' in html
    assert html.count('class="rollno-cell') == 10
    assert "rollno-underline" in html
    assert ">10<" in html


def test_exam_extra_rows_render_label_and_value():
    design = _design()
    design["exam"] = {
        "enabled": True,
        "extra_rows": [
            {"id": "e1", "label": "Semester", "value": "IV", "visible": True},
            {"id": "e2", "label": "Hidden", "value": "x", "visible": False},
        ],
    }
    html = _build(design=design)
    assert "Semester" in html
    assert "IV" in html
    assert "Hidden" not in html


def test_combined_marks_label_renders_for_a_parent():
    questions = [
        {
            "id": "p1",
            "section_id": "s1",
            "question_number": "1",
            "question_order": 0,
            "question_type": "descriptive",
            "marks": 0,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": {
                **_doc(_p("Read the passage.")),
                "_ia": {"client_ref": "p1", "marks_mode": "children_list"},
            },
        },
        {
            "id": "c1",
            "section_id": "s1",
            "question_number": "1(a)",
            "question_order": 1,
            "question_type": "short_answer",
            "marks": 5,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": {
                **_doc(_p("First part.")),
                "_ia": {"client_ref": "c1", "parent_ref": "p1"},
            },
        },
        {
            "id": "c2",
            "section_id": "s1",
            "question_number": "1(b)",
            "question_order": 2,
            "question_type": "short_answer",
            "marks": 5,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": {
                **_doc(_p("Second part.")),
                "_ia": {"client_ref": "c2", "parent_ref": "p1"},
            },
        },
    ]
    html = pdf_renderer.build_pdf_html(
        design=_design(),
        paper={"paper_code": "PHASE-D"},
        version_no=1,
        sections=[{"id": "s1", "title": "Section A", "section_order": 0}],
        questions=questions,
        src_map={},
        left_logo=None,
        right_logo=None,
    )
    assert "[5+5]" in html


def _phase_d_design():
    design = _design()
    design["header"]["rows"] = [
        {
            "id": "r1",
            "left": "DCODE",
            "center": "DREG",
            "right": "DTIME",
            "font_size": 10,
            "visible": True,
        }
    ]
    design["header"]["roll_no"] = {
        "enabled": True,
        "rows": 2,
        "columns": 5,
        "show_index": True,
        "box_style": "box",
    }
    design["exam"] = {
        "enabled": True,
        "extra_rows": [
            {"id": "e1", "label": "DCLASS", "value": "DVALUE", "visible": True},
        ],
    }
    return design


def _phase_d_questions():
    return [
        {
            "id": "q1",
            "section_id": "s1",
            "question_number": "1",
            "question_order": 0,
            "question_type": "descriptive",
            "marks": 5,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": _doc(_p("DATTEMPT1")),
        },
        {
            "id": "q2",
            "section_id": "s1",
            "question_number": "2",
            "question_order": 1,
            "question_type": "descriptive",
            "marks": 5,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": _doc(_p("DATTEMPT2")),
        },
        {
            "id": "p1",
            "section_id": "s2",
            "question_number": "3",
            "question_order": 2,
            "question_type": "descriptive",
            "marks": 0,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": {
                **_doc(_p("DPARENT")),
                "_ia": {"client_ref": "p1", "marks_mode": "children_list"},
            },
        },
        {
            "id": "c1",
            "section_id": "s2",
            "question_number": "3(a)",
            "question_order": 3,
            "question_type": "short_answer",
            "marks": 5,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": {
                **_doc(_p("DCHILDA")),
                "_ia": {"client_ref": "c1", "parent_ref": "p1"},
            },
        },
        {
            "id": "c2",
            "section_id": "s2",
            "question_number": "3(b)",
            "question_order": 4,
            "question_type": "short_answer",
            "marks": 5,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": {
                **_doc(_p("DCHILDB")),
                "_ia": {"client_ref": "c2", "parent_ref": "p1"},
            },
        },
    ]


@pytest.mark.skipif(
    not os.getenv("RUN_PDF_RENDER_TESTS"), reason="set RUN_PDF_RENDER_TESTS=1 to enable"
)
def test_real_chromium_renders_every_phase_d_element():
    sections = [
        {
            "id": "s1",
            "title": "PART - A",
            "section_order": 0,
            "metadata_json": {
                "marks": {"display": True, "formula": "2 × 5 = 10", "alignment": "right"},
                "attempt": {"enabled": True, "answer_count": 1, "total_count": 2},
            },
        },
        {
            "id": "s2",
            "title": "PART - B",
            "section_order": 1,
            "metadata_json": {
                "marks": {"display": True, "formula": "5 × 2 = 10", "alignment": "center"}
            },
        },
    ]
    html = pdf_renderer.build_pdf_html(
        design=_phase_d_design(),
        paper={"paper_code": "PHASE-D", "title": "Phase D"},
        version_no=1,
        sections=sections,
        questions=_phase_d_questions(),
        src_map={},
        left_logo=None,
        right_logo=None,
    )
    assert "section-heading-row" in html
    assert "section-marks" in html
    assert "section-attempt" in html
    assert html.count('class="pheader-extra-row') == 1
    assert html.count('class="rollno-cell') == 10
    assert "[5+5]" in html

    import asyncio
    import io
    import re

    from pypdf import PdfReader

    data = asyncio.run(pdf_renderer.render_html_to_pdf(html))
    assert data.startswith(b"%PDF")
    reader = PdfReader(io.BytesIO(data))
    compact = re.sub(
        r"\s+", "", " ".join((page.extract_text() or "") for page in reader.pages)
    ).lower()
    for token in [
        "PART-A",
        "PART-B",
        "2×5=10",
        "5×2=10",
        "Answer any 1 of the following",
        "DCODE",
        "DREG",
        "DTIME",
        "DCLASS",
        "DVALUE",
        "[5+5]",
        "DATTEMPT1",
        "DCHILDA",
        "DCHILDB",
    ]:
        assert re.sub(r"\s+", "", token).lower() in compact, token


# ── Phase E: seeded school and college templates ──────────────────────


def _phase_e_question(index, text, *, bcll=None, co=None):
    content = {
        **_doc(_p(text)),
        "_ia": {
            "client_ref": f"q{index}",
            **({"bcll": bcll} if bcll else {}),
            **({"co": co} if co else {}),
        },
    }
    return {
        "id": f"q{index}",
        "section_id": "s1",
        "question_number": str(index),
        "question_order": index - 1,
        "question_type": "descriptive",
        "marks": 5,
        "choice_group": None,
        "choice_label": None,
        "options_json": None,
        "content_json": content,
    }


@pytest.mark.skipif(
    not os.getenv("RUN_PDF_RENDER_TESTS"), reason="set RUN_PDF_RENDER_TESTS=1 to enable"
)
def test_real_chromium_renders_school_and_college_templates():
    from app.modules.exam_management.service import _DEFAULT_TEMPLATES

    templates = {spec["code"]: spec for spec in _DEFAULT_TEMPLATES}
    school_questions = [_phase_e_question(i, f"SCH{i} school question") for i in range(1, 4)]
    college_questions = [
        _phase_e_question(1, "COL1 define normalization", bcll="L1", co="CO1"),
        _phase_e_question(2, "COL2 explain indexing", bcll="L3", co="CO2"),
        _phase_e_question(3, "COL3 write a query", bcll="L4", co="CO3"),
    ]

    cases = [
        (
            "system_school_worksheet",
            school_questions,
            {
                "title": "Catechism Worksheet",
                "subject_name": "Catechism",
                "class": "V",
                "academic_year": "2026-27",
                "exam_date": "2026-12-10",
            },
            ["Class:V", "Catechism", "Academicyear", "2026-27", "SCH1"],
        ),
        (
            "system_school_term_exam",
            school_questions,
            {
                "title": "Term Examination",
                "subject_name": "Mathematics",
                "subject_code": "MTH05",
                "regulation": "R22",
                "class": "VIII",
                "academic_year": "2026-27",
                "exam_time": "10:00 AM",
                "max_marks": "100",
            },
            ["Class:VIII", "Regulation:R22", "Max.Marks:100", "RollNo", "SCH1"],
        ),
        (
            "system_college_semester",
            college_questions,
            {
                "title": "Semester Examination",
                "subject_name": "Data Structures",
                "subject_code": "CS301",
                "regulation": "R22",
                "semester": "IV",
                "program": "B.Tech",
                "department": "CSE",
                "exam_time": "10:00 AM",
                "max_marks": "100",
            },
            ["CodeNo:CS301", "R22", "RollNo", "COL1"],
        ),
        (
            "system_college_register",
            college_questions,
            {
                "title": "DBMS Register Paper",
                "subject_name": "DBMS",
                "subject_code": "CS402",
                "regulation": "R20",
                "program": "B.Tech",
                "exam_time": "9:00 AM",
                "max_marks": "100",
            },
            ["CodeNo:CS402", "BCLL", "CO(s)", "L1", "CO1", "COL1"],
        ),
    ]

    import asyncio
    import io
    import re

    from pypdf import PdfReader

    for code, questions, paper, tokens in cases:
        design = pdf_renderer.normalise_design(templates[code]["design"])
        html = pdf_renderer.build_pdf_html(
            design=design,
            paper={"paper_code": f"PHASE-E-{code}", **paper},
            version_no=1,
            sections=[{"id": "s1", "title": "Section A", "section_order": 0}],
            questions=questions,
            src_map={},
            left_logo=None,
            right_logo=None,
            paper_instructions="Phase E template",
        )
        # School starters keep their extra header rows; the corrected College
        # letterhead prints none, so only assert the row markup for school.
        if code.startswith("system_school_"):
            assert 'class="pheader-extra-row' in html, code
        data = asyncio.run(pdf_renderer.render_html_to_pdf(html))
        assert data.startswith(b"%PDF"), code
        compact = re.sub(
            r"\s+",
            "",
            " ".join(
                (page.extract_text() or "")
                for page in PdfReader(io.BytesIO(data)).pages
            ),
        )
        for token in tokens:
            assert re.sub(r"\s+", "", token) in compact, (code, token)


# ── Phase F: legacy design and content compatibility ───────────────────


def test_normalise_design_upgrades_v1_v2_v3_shapes():
    v1 = pdf_renderer.normalise_design(
        {
            "page": {"size": "A4", "orientation": "portrait", "margins": "20mm"},
            "header": {"logo_left": True, "institution_center": True, "logo_right": True},
        }
    )
    assert v1["meta"]["language"] == "en"
    assert v1["header"]["rows"] == []
    assert v1["body"]["layout"] == "flow"
    assert isinstance(v1["sections"], list)

    v2 = pdf_renderer.normalise_design(
        {
            "version": 2,
            "page": {"size": "A3", "orientation": "landscape", "margins": "15mm"},
            "body": {"font_size": 12, "layout": "tabular", "element_spacing": 5},
            "exam": {
                "enabled": True,
                "layout": "stacked",
                "extra_rows": [{"id": "e1", "label": "Class", "value": "V"}],
            },
            "header": {
                "rows": [
                    {
                        "id": "r1",
                        "left": "Code",
                        "center": "",
                        "right": "Time",
                        "font_size": 10,
                        "visible": True,
                    }
                ]
            },
        }
    )
    assert v2["page"]["size"] == "A3"
    assert v2["body"]["layout"] == "tabular"
    assert v2["exam"]["layout"] == "stacked"
    assert v2["exam"]["extra_rows"][0]["value"] == "V"
    assert v2["header"]["rows"][0]["left"] == "Code"
    assert v2["header"]["roll_no"]["rows"] >= 1

    v3 = pdf_renderer.normalise_design(
        {
            "version": 3,
            "sections": [{"id": "s1", "title": "Section A", "marks_display": True}],
            "elements": [
                {"id": "el-1", "type": "text", "x": 10, "y": 20, "text": "Legacy", "font_size": 12}
            ],
        }
    )
    assert v3["elements"][0]["type"] == "text"
    assert v3["sections"][0]["title"] == "Section A"


def test_legacy_content_without_ia_renders_options_and_text():
    html = pdf_renderer.build_pdf_html(
        design={
            "page": {"size": "A4", "orientation": "portrait", "margins": "20mm"},
            "header": {"logo_left": True, "institution_center": True, "logo_right": True},
        },
        paper={"paper_code": "LEGACY-1"},
        version_no=1,
        sections=[{"id": "s1", "title": "Section A", "section_order": 0}],
        questions=[
            {
                "id": "q1",
                "section_id": "s1",
                "question_number": "1",
                "question_order": 0,
                "question_type": "mcq",
                "marks": 1,
                "choice_group": None,
                "choice_label": None,
                "options_json": [
                    {"id": "o1", "text": "Legacy option A", "is_correct": True},
                    {"id": "o2", "text": "Legacy option B", "is_correct": False},
                ],
                "content_json": _doc(_p("Legacy question without _ia metadata")),
            }
        ],
        src_map={},
        left_logo=None,
        right_logo=None,
    )
    assert "Legacy question without _ia metadata" in html
    assert "Legacy option A" in html
    assert "mcq-option" in html
    assert "Unsupported content" not in html


# ── Phase F: every registered kind and content node in one paper ──────

_TINY_IMAGE_URI = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def _marker(kind: str) -> str:
    return "KIND" + kind.replace("_", "").upper()


def _kind_content(entry: dict) -> dict:
    kind = entry["id"]
    features = entry.get("features") or {}
    nodes = [_p(f"{_marker(kind)} prompt")]
    if features.get("blanks"):
        nodes.append(
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": f"{_marker(kind)} FILLTEXT "},
                    {"type": "iaBlank", "attrs": {"id": f"b-{kind}", "style": "dots", "hint": "H"}},
                ],
            }
        )
    if features.get("pairs") and not features.get("pictureGrid"):
        nodes.append(
            {
                "type": "iaMatching",
                "attrs": {
                    "left": [{"id": "l1", "text": f"{_marker(kind)} PAIRLEFT"}, {"id": "l2", "text": "L2"}],
                    "right": [{"id": "r1", "text": f"{_marker(kind)} PAIRRIGHT"}, {"id": "r2", "text": "R2"}],
                },
            }
        )
    if features.get("ordering"):
        nodes.append(
            {
                "type": "iaOrdering",
                "attrs": {
                    "items": [
                        {"id": "i1", "text": f"{_marker(kind)} ORDONE"},
                        {"id": "i2", "text": "TWO"},
                    ]
                },
            }
        )
    if features.get("pictureGrid"):
        nodes.append(
            {
                "type": "iaPictureGrid",
                "attrs": {
                    "columns": 2,
                    "items": [
                        {"id": "p1", "artifact_id": "img-1", "caption": f"{_marker(kind)} PICTURECAP"},
                        {"id": "p2", "artifact_id": None, "caption": "MISS"},
                    ],
                },
            }
        )
    if features.get("pairs") and features.get("pictureGrid"):
        nodes.append(
            {
                "type": "iaMatching",
                "attrs": {
                    "left": [{"id": "l1", "text": f"{_marker(kind)} PAIRLEFT"}, {"id": "l2", "text": "L2"}],
                    "right": [{"id": "r1", "text": f"{_marker(kind)} PAIRRIGHT"}, {"id": "r2", "text": "R2"}],
                },
            }
        )
    if features.get("labels"):
        nodes.append(
            {
                "type": "iaLabelDiagram",
                "attrs": {
                    "artifact_id": "img-1",
                    "labels": [{"id": "l1", "x": 25, "y": 30, "text": f"{_marker(kind)} LABELTEXT"}],
                    "show_bank": True,
                },
            }
        )
    if features.get("trace"):
        nodes.append(
            {
                "type": "iaTraceRow",
                "attrs": {
                    "text": f"{_marker(kind)} TRACETEXT",
                    "repeats": 2,
                    "guide": "dotted",
                    "baseline": True,
                },
            }
        )
    if features.get("draw"):
        nodes.append(
            {
                "type": "iaDrawFrame",
                "attrs": {
                    "height_mm": 25,
                    "background": "grid",
                    "label": f"{_marker(kind)} DRAWTEXT",
                },
            }
        )
    if features.get("stimulus"):
        nodes.append(
            {
                "type": "iaStimulus",
                "attrs": {"title": f"{_marker(kind)} STIMTITLE", "columns": 1},
                "content": [_p(f"{_marker(kind)} STIMBODY")],
            }
        )
    return {"type": "doc", "content": nodes}


def test_every_registered_kind_and_node_has_a_renderer():
    from app.modules.exam_management.question_types import CATALOGUE

    design = pdf_renderer.normalise_design({})
    questions = []
    for index, entry in enumerate(CATALOGUE, start=1):
        features = entry.get("features") or {}
        options = None
        if features.get("options"):
            options = [
                {"id": f"o-{index}-1", "text": f"{entry['id']} OPT1", "is_correct": True},
                {"id": f"o-{index}-2", "text": f"{entry['id']} OPT2", "is_correct": False},
            ]
        questions.append(
            {
                "id": f"kind-{index}",
                "section_id": "s1",
                "question_number": str(index),
                "question_order": index - 1,
                "question_type": entry["apiType"],
                "marks": 1,
                "choice_group": None,
                "choice_label": None,
                "options_json": options,
                "content_json": _kind_content(entry),
            }
        )

    # One extra question covers the Phase A inline nodes, the image node and a
    # forced page break; it deliberately contains no unknown node.
    questions.append(
        {
            "id": "extras",
            "section_id": "s1",
            "question_number": str(len(questions) + 1),
            "question_order": len(questions),
            "question_type": "descriptive",
            "marks": 1,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": _doc(
                _p("Extras prompt"),
                {"type": "paragraph", "content": [
                    {"type": "text", "text": "Inline "},
                    {"type": "iaImage", "attrs": {"artifact_id": "img-1", "alt": "E"}},
                    {"type": "iaField", "attrs": {"label": "FIELD"}},
                    {"type": "iaMarks", "attrs": {"marks": "2"}},
                ]},
                {"type": "iaAnswerLines", "attrs": {"lines": 2, "label": "LINES"}},
                {"type": "iaAnswerBox", "attrs": {"height_mm": 20, "label": "BOX"}},
                {"type": "iaPageBreak", "attrs": {}},
                _p("After the break"),
            ),
        }
    )

    html = pdf_renderer.build_pdf_html(
        design=design,
        paper={"paper_code": "ALL-KINDS", "title": "All Kinds"},
        version_no=1,
        sections=[{"id": "s1", "title": "Section A", "section_order": 0}],
        questions=questions,
        src_map={"img-1": _TINY_IMAGE_URI},
        left_logo=None,
        right_logo=None,
    )
    assert "Unsupported content" not in html
    for node_class in [
        "ia-blank",
        "ia-matching",
        "ia-ordering",
        "ia-picture-grid",
        "ia-label-diagram",
        "ia-trace-row",
        "ia-draw-frame",
        "ia-stimulus",
        "ia-answer-lines",
        "ia-answer-box",
        "ia-page-break",
    ]:
        assert node_class in html, node_class
    assert 'src="data:image/png;base64' in html


@pytest.mark.skipif(
    not os.getenv("RUN_PDF_RENDER_TESTS"), reason="set RUN_PDF_RENDER_TESTS=1 to enable"
)
def test_real_chromium_renders_every_registered_kind():
    from app.modules.exam_management.question_types import CATALOGUE

    questions = []
    for index, entry in enumerate(CATALOGUE, start=1):
        features = entry.get("features") or {}
        options = None
        if features.get("options"):
            options = [
                {"id": f"o{index}1", "text": f"OPT{index}A", "is_correct": True},
                {"id": f"o{index}2", "text": f"OPT{index}B", "is_correct": False},
            ]
        questions.append(
            {
                "id": f"k{index}",
                "section_id": "s1",
                "question_number": str(index),
                "question_order": index - 1,
                "question_type": entry["apiType"],
                "marks": 1,
                "choice_group": None,
                "choice_label": None,
                "options_json": options,
                "content_json": _kind_content(entry),
            }
        )

    html = pdf_renderer.build_pdf_html(
        design=pdf_renderer.normalise_design({}),
        paper={"paper_code": "ALL-KINDS"},
        version_no=1,
        sections=[{"id": "s1", "title": "Section A", "section_order": 0}],
        questions=questions,
        src_map={},
        left_logo=None,
        right_logo=None,
    )

    import asyncio
    import io
    import re

    from pypdf import PdfReader

    data = asyncio.run(pdf_renderer.render_html_to_pdf(html))
    assert data.startswith(b"%PDF")
    compact = re.sub(
        r"\s+",
        "",
        " ".join(
            (page.extract_text() or "") for page in PdfReader(io.BytesIO(data)).pages
        ),
    ).lower()
    node_tokens = {
        "blanks": "filltext",
        "pairs": "pairleft",
        "ordering": "ordone",
        "pictureGrid": "picturecap",
        "labels": "labeltext",
        "trace": "tracetext",
        "draw": "drawtext",
        "stimulus": "stimtitle",
    }
    for index, entry in enumerate(CATALOGUE, start=1):
        marker = _marker(entry["id"]).lower()
        assert marker in compact, entry["id"]
        features = entry.get("features") or {}
        for feature, token in node_tokens.items():
            if features.get(feature):
                assert token in compact, (entry["id"], token)
        if features.get("options"):
            assert f"opt{index}a" in compact, entry["id"]
    assert "unsupportedcontent:" not in compact


def test_large_paper_html_builds_without_content_loss():
    import time

    questions = [
        {
            "id": f"big-{index}",
            "section_id": "s1",
            "question_number": str(index),
            "question_order": index - 1,
            "question_type": "descriptive",
            "marks": 1,
            "choice_group": None,
            "choice_label": None,
            "options_json": None,
            "content_json": _doc(_p(f"BIGQ{index} question text")),
        }
        for index in range(1, 401)
    ]
    started = time.monotonic()
    html = pdf_renderer.build_pdf_html(
        design=pdf_renderer.normalise_design({}),
        paper={"paper_code": "BIG"},
        version_no=1,
        sections=[{"id": "s1", "title": "Section A", "section_order": 0}],
        questions=questions,
        src_map={},
        left_logo=None,
        right_logo=None,
    )
    elapsed = time.monotonic() - started

    assert elapsed < 5.0, f"400-question HTML took {elapsed:.2f}s"
    for index in range(1, 401):
        assert f"BIGQ{index}" in html
    assert "Unsupported content" not in html


# ── Phase F: batched, tenant-scoped image resolution ──────────────────


def _seed_artifact(institution_id, artifact_id, storage_path, mime="image/png"):
    from app.models.artifact import Artifact

    return Artifact(
        id=artifact_id,
        institution_id=institution_id,
        owner_id="u-1",
        entity_type="exam_paper_question",
        entity_id=None,
        kind="image",
        storage_path=storage_path,
        sha256="0" * 64,
        mime=mime,
        size_bytes=4,
        security_status="clean",
        is_active=True,
    )


async def test_image_uri_map_is_batched_and_tenant_scoped(session, monkeypatch):
    import app.services.storage.object_store as object_store

    class FakeStore:
        def __init__(self):
            self.calls = 0

        async def get(self, path):
            self.calls += 1
            return b"IMG:" + path.encode(), "image/png"

    store = FakeStore()
    monkeypatch.setattr(object_store, "get_object_store", lambda: store)

    A_ID = "11111111-1111-1111-1111-111111111111"
    B_ID = "22222222-2222-2222-2222-222222222222"
    MISSING_ID = "33333333-3333-3333-3333-333333333333"
    SIGNED_URL = f"https://api.example.test/api/v1/artifacts/{A_ID}/content?token=x"

    session.add(_seed_artifact("tenant_a", A_ID, "tenant_a/artifacts/a.png"))
    session.add(_seed_artifact("tenant_b", B_ID, "tenant_b/artifacts/b.png"))
    await session.commit()

    data_uri = "data:image/png;base64,AAAA"
    questions = [
        {
            "content_json": {
                "type": "doc",
                "content": [
                    {"type": "iaImage", "attrs": {"artifact_id": A_ID}},
                    {"type": "iaImage", "attrs": {"src": SIGNED_URL}},
                    {"type": "iaImage", "attrs": {"artifact_id": B_ID}},
                    {"type": "iaImage", "attrs": {"artifact_id": MISSING_ID}},
                    {"type": "iaImage", "attrs": {"src": data_uri}},
                    {
                        "type": "iaPictureGrid",
                        "attrs": {"items": [{"artifact_id": A_ID}]},
                    },
                ],
            }
        }
    ]

    resolved = await PdfService._image_uri_map(session, "tenant_a", questions)

    # The tenant's own artifact resolves through every reference shape.
    assert resolved[A_ID].startswith("data:image/png;base64,")
    assert resolved[SIGNED_URL].startswith("data:image/png;base64,")
    # A data URI is passed through unchanged.
    assert resolved[data_uri] == data_uri
    # A foreign tenant's artifact and an unknown id never resolve.
    assert B_ID not in resolved
    assert MISSING_ID not in resolved
    # Distinct storage objects are read once even though they are referenced
    # several times.
    assert store.calls == 1
