"""Request contracts for the examination paper management API.

Response bodies are assembled by the service layer as plain dicts, matching
the rest of the module (see ``app/modules/exams``). These models validate
what a caller may send.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.exam_management import (
    EXAM_CATEGORIES,
    PAPER_ORIENTATIONS,
    PAPER_PRINT_SIDES,
    PAPER_SIZES,
    QUESTION_TYPES,
    RETENTION_DAY_OPTIONS,
)

_MAX_DESIGN_BYTES = 512 * 1024
_MAX_SECTION_METADATA_BYTES = 32 * 1024
_MAX_CONTENT_BYTES = 512 * 1024
_MAX_CONTENT_DEPTH = 40


def _node_depth(value: Any, depth: int = 0) -> int:
    """Deepest node nesting in a TipTap document (guards pathological input)."""
    if depth > _MAX_CONTENT_DEPTH:
        return depth
    if not isinstance(value, dict):
        return depth
    deepest = depth
    children = value.get("content")
    if isinstance(children, list):
        for child in children:
            deepest = max(deepest, _node_depth(child, depth + 1))
    return deepest

#: Section metadata is deliberately a small, open document. Known keys are
#: validated; unknown keys are preserved so a newer client is never rewritten
#: by an older server.
_SECTION_MARKS_ALIGNMENTS = ("left", "center", "right")
_SECTION_LIMIT_UNITS = ("page", "pages", "word", "words")


def _validate_section_metadata(value: dict[str, Any] | None) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("section metadata must be an object")
    from json import dumps

    encoded = dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    if len(encoded.encode("utf-8")) > _MAX_SECTION_METADATA_BYTES:
        raise ValueError(
            f"section metadata exceeds {_MAX_SECTION_METADATA_BYTES} bytes"
        )

    marks = value.get("marks")
    if marks is not None:
        if not isinstance(marks, dict):
            raise ValueError("section metadata.marks must be an object")
        if "display" in marks and not isinstance(marks["display"], bool):
            raise ValueError("section metadata.marks.display must be a boolean")
        total = marks.get("total")
        if total is not None and (
            isinstance(total, bool) or not isinstance(total, int) or not 0 <= total <= 10000
        ):
            raise ValueError("section metadata.marks.total must be an integer 0-10000")
        formula = marks.get("formula")
        if formula is not None and (
            not isinstance(formula, str) or len(formula) > 40
        ):
            raise ValueError("section metadata.marks.formula must be <= 40 characters")
        label = marks.get("label")
        if label is not None and (not isinstance(label, str) or len(label) > 120):
            raise ValueError("section metadata.marks.label must be <= 120 characters")
        alignment = marks.get("alignment")
        if alignment is not None and alignment not in _SECTION_MARKS_ALIGNMENTS:
            raise ValueError(
                "section metadata.marks.alignment must be left, center or right"
            )

    attempt = value.get("attempt")
    if attempt is not None:
        if not isinstance(attempt, dict):
            raise ValueError("section metadata.attempt must be an object")
        if "enabled" in attempt and not isinstance(attempt["enabled"], bool):
            raise ValueError("section metadata.attempt.enabled must be a boolean")
        answer_count = attempt.get("answer_count")
        total_count = attempt.get("total_count")
        for name, count in (("answer_count", answer_count), ("total_count", total_count)):
            if count is not None and (
                isinstance(count, bool)
                or not isinstance(count, int)
                or not 1 <= count <= 500
            ):
                raise ValueError(
                    f"section metadata.attempt.{name} must be an integer 1-500"
                )
        if (
            isinstance(answer_count, int)
            and isinstance(total_count, int)
            and answer_count > total_count
        ):
            raise ValueError(
                "section metadata.attempt.answer_count cannot exceed total_count"
            )
        awarded = attempt.get("marks_awarded")
        if awarded is not None and (
            isinstance(awarded, bool)
            or not isinstance(awarded, int)
            or not 0 <= awarded <= 10000
        ):
            raise ValueError(
                "section metadata.attempt.marks_awarded must be an integer 0-10000"
            )
        label = attempt.get("label")
        if label is not None and (not isinstance(label, str) or len(label) > 160):
            raise ValueError(
                "section metadata.attempt.label must be <= 160 characters"
            )

    page_limit = value.get("page_limit")
    if page_limit is not None:
        if not isinstance(page_limit, dict):
            raise ValueError("section metadata.page_limit must be an object")
        limit = page_limit.get("value")
        if limit is not None and (
            isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100
        ):
            raise ValueError(
                "section metadata.page_limit.value must be an integer 1-100"
            )
        unit = page_limit.get("unit")
        if unit is not None and unit not in _SECTION_LIMIT_UNITS:
            raise ValueError(
                "section metadata.page_limit.unit must be page(s) or word(s)"
            )

    return value


# ── Templates ──────────────────────────────────────────────────────────


class TemplateCreate(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    code: str = Field(min_length=1, max_length=40)
    description: str | None = Field(default=None, max_length=4000)
    design_json: dict[str, Any] = Field(default_factory=dict)
    schema_version: int = Field(default=1, ge=1, le=1000)
    branding_locked: bool = True

    @field_validator("design_json")
    @classmethod
    def _design_size(cls, value: dict[str, Any]) -> dict[str, Any]:
        import json

        if len(json.dumps(value, default=str).encode("utf-8")) > _MAX_DESIGN_BYTES:
            raise ValueError("design_json is too large")
        return value


class TemplateUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=4000)
    design_json: dict[str, Any] | None = None
    schema_version: int | None = Field(default=None, ge=1, le=1000)
    branding_locked: bool | None = None
    expected_updated_at: str | None = None

    @field_validator("design_json")
    @classmethod
    def _design_size(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        import json

        if value is not None and len(json.dumps(value, default=str).encode("utf-8")) > _MAX_DESIGN_BYTES:
            raise ValueError("design_json is too large")
        return value


class TemplateDuplicate(BaseModel):
    name: str | None = Field(default=None, max_length=150)
    code: str | None = Field(default=None, max_length=40)


class TrashRequest(BaseModel):
    """Move a template/paper to Trash with a chosen retention period.

    Permanent removal only becomes eligible after ``retention_days`` (15 or 30).
    ``force`` acknowledges the extra protection on a submitted paper.
    """

    retention_days: int = Field(default=30)
    force: bool = False

    @field_validator("retention_days")
    @classmethod
    def _retention(cls, value: int) -> int:
        if value not in RETENTION_DAY_OPTIONS:
            raise ValueError(f"retention_days must be one of {list(RETENTION_DAY_OPTIONS)}")
        return value


class TemplateAssetCreate(BaseModel):
    asset_kind: str = Field(default="image", max_length=32)
    label: str | None = Field(default=None, max_length=120)
    metadata_json: dict[str, Any] = Field(default_factory=dict)

    @field_validator("asset_kind")
    @classmethod
    def _kind(cls, value: str) -> str:
        allowed = {"college_logo", "intelliattend_logo", "image", "other"}
        if value not in allowed:
            raise ValueError(f"asset_kind must be one of {sorted(allowed)}")
        return value


# ── Examinations ───────────────────────────────────────────────────────


class ExaminationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    code: str | None = Field(default=None, max_length=40)
    category: str = Field(default="semester_end", max_length=30)
    academic_year: str = Field(min_length=1, max_length=20)
    semester: str | None = Field(default=None, max_length=20)
    department_id: str | None = Field(default=None, max_length=20)
    program_id: str | None = Field(default=None, max_length=20)
    section_id: str | None = Field(default=None, max_length=50)
    course_code: str | None = Field(default=None, max_length=20)
    exam_series_id: int | None = None
    exam_session_id: int | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    settings_json: dict[str, Any] = Field(default_factory=dict)

    @field_validator("category")
    @classmethod
    def _category(cls, value: str) -> str:
        if value not in EXAM_CATEGORIES:
            raise ValueError(f"category must be one of {list(EXAM_CATEGORIES)}")
        return value


class ExaminationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    code: str | None = Field(default=None, max_length=40)
    category: str | None = Field(default=None, max_length=30)
    academic_year: str | None = Field(default=None, max_length=20)
    semester: str | None = Field(default=None, max_length=20)
    department_id: str | None = Field(default=None, max_length=20)
    program_id: str | None = Field(default=None, max_length=20)
    section_id: str | None = Field(default=None, max_length=50)
    course_code: str | None = Field(default=None, max_length=20)
    exam_series_id: int | None = None
    exam_session_id: int | None = None
    starts_on: date | None = None
    ends_on: date | None = None
    settings_json: dict[str, Any] | None = None

    @field_validator("category")
    @classmethod
    def _category(cls, value: str | None) -> str | None:
        if value is not None and value not in EXAM_CATEGORIES:
            raise ValueError(f"category must be one of {list(EXAM_CATEGORIES)}")
        return value


# ── Papers ─────────────────────────────────────────────────────────────


class PaperCreate(BaseModel):
    examination_id: str = Field(min_length=1, max_length=36)
    template_id: str = Field(min_length=1, max_length=36)
    title: str = Field(min_length=1, max_length=250)
    subject_name: str = Field(min_length=1, max_length=200)
    subject_code: str | None = Field(default=None, max_length=40)
    paper_size: str = Field(default="A4", max_length=10)
    orientation: str = Field(default="portrait", max_length=10)
    print_sides: str = Field(default="single", max_length=10)

    @field_validator("paper_size")
    @classmethod
    def _size(cls, value: str) -> str:
        if value not in PAPER_SIZES:
            raise ValueError(f"paper_size must be one of {list(PAPER_SIZES)}")
        return value

    @field_validator("orientation")
    @classmethod
    def _orientation(cls, value: str) -> str:
        if value not in PAPER_ORIENTATIONS:
            raise ValueError(f"orientation must be one of {list(PAPER_ORIENTATIONS)}")
        return value

    @field_validator("print_sides")
    @classmethod
    def _sides(cls, value: str) -> str:
        if value not in PAPER_PRINT_SIDES:
            raise ValueError(f"print_sides must be one of {list(PAPER_PRINT_SIDES)}")
        return value


class PaperUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=250)
    subject_name: str | None = Field(default=None, min_length=1, max_length=200)
    subject_code: str | None = Field(default=None, max_length=40)
    template_id: str | None = Field(default=None, min_length=1, max_length=36)
    paper_size: str | None = Field(default=None, max_length=10)
    orientation: str | None = Field(default=None, max_length=10)
    print_sides: str | None = Field(default=None, max_length=10)
    expected_updated_at: str | None = None

    @field_validator("paper_size")
    @classmethod
    def _size(cls, value: str | None) -> str | None:
        if value is not None and value not in PAPER_SIZES:
            raise ValueError(f"paper_size must be one of {list(PAPER_SIZES)}")
        return value

    @field_validator("orientation")
    @classmethod
    def _orientation(cls, value: str | None) -> str | None:
        if value is not None and value not in PAPER_ORIENTATIONS:
            raise ValueError(f"orientation must be one of {list(PAPER_ORIENTATIONS)}")
        return value

    @field_validator("print_sides")
    @classmethod
    def _sides(cls, value: str | None) -> str | None:
        if value is not None and value not in PAPER_PRINT_SIDES:
            raise ValueError(f"print_sides must be one of {list(PAPER_PRINT_SIDES)}")
        return value


class DraftSectionIn(BaseModel):
    ref: str | None = Field(default=None, max_length=64)
    parent_ref: str | None = Field(default=None, max_length=64)
    title: str = Field(min_length=1, max_length=200)
    instructions: str | None = Field(default=None, max_length=8000)
    section_order: int = Field(default=0, ge=0)
    marks_total: int | None = Field(default=None, ge=0)
    #: Attempt policy, mark formula and page limit. Optional; older clients
    #: omit it and existing papers keep ``{}``.
    metadata_json: dict[str, Any] | None = None

    @field_validator("metadata_json")
    @classmethod
    def _metadata(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        return _validate_section_metadata(value)


class DraftQuestionIn(BaseModel):
    section_ref: str | None = Field(default=None, max_length=64)
    question_order: int = Field(default=0, ge=0)
    question_number: str | None = Field(default=None, max_length=20)
    question_type: str = Field(default="descriptive", max_length=20)
    content_json: dict[str, Any] = Field(default_factory=dict)
    prompt_text: str | None = Field(default=None, max_length=20000)
    options_json: list[Any] | None = None
    answer_json: dict[str, Any] | None = None
    marks: int = Field(default=0, ge=0, le=1000)
    difficulty: str | None = Field(default=None, max_length=10)
    choice_group: str | None = Field(default=None, max_length=36)
    choice_label: str | None = Field(default=None, max_length=20)
    syllabus_unit_id: str | None = Field(default=None, max_length=36)
    course_outcome_id: str | None = Field(default=None, max_length=36)

    @field_validator("question_type")
    @classmethod
    def _type(cls, value: str) -> str:
        if value not in QUESTION_TYPES:
            raise ValueError(f"question_type must be one of {list(QUESTION_TYPES)}")
        return value

    @field_validator("difficulty")
    @classmethod
    def _difficulty(cls, value: str | None) -> str | None:
        if value is not None and value not in {"easy", "medium", "hard"}:
            raise ValueError("difficulty must be easy, medium or hard")
        return value

    @model_validator(mode="after")
    def _content_guard(self) -> DraftQuestionIn:
        import json

        encoded = json.dumps(
            self.content_json, sort_keys=True, separators=(",", ":"), default=str
        )
        if len(encoded.encode("utf-8")) > _MAX_CONTENT_BYTES:
            raise ValueError(
                f"content_json exceeds {_MAX_CONTENT_BYTES} bytes"
            )
        if _node_depth(self.content_json) > _MAX_CONTENT_DEPTH:
            raise ValueError(
                f"content_json exceeds {_MAX_CONTENT_DEPTH} levels of nesting"
            )
        return self


class DraftSave(BaseModel):
    sections: list[DraftSectionIn] = Field(default_factory=list, max_length=200)
    questions: list[DraftQuestionIn] = Field(default_factory=list, max_length=2000)
    change_summary: str | None = Field(default=None, max_length=2000)
    #: Optimistic concurrency token: the content_hash returned by the last
    #: successful save/preview. A mismatch means someone else saved first.
    expected_content_hash: str | None = Field(default=None, max_length=64)


# ── Assignments ────────────────────────────────────────────────────────


class AssignmentCreate(BaseModel):
    faculty_user_id: str = Field(min_length=1, max_length=128)
    deadline_at: datetime | None = None
    token_expires_at: datetime | None = None
    instructions: str | None = Field(default=None, max_length=4000)


class AssignmentAccept(BaseModel):
    token: str | None = Field(default=None, max_length=256)


class AssignmentReissue(BaseModel):
    """Rotate an assignment's shareable link without changing the assignee."""

    token_expires_at: datetime | None = None


# ── Review ─────────────────────────────────────────────────────────────


class ReviewCommentCreate(BaseModel):
    """A review comment, optionally anchored to a section or question."""

    body: str = Field(min_length=1, max_length=4000)
    section_id: str | None = Field(default=None, max_length=36)
    question_id: str | None = Field(default=None, max_length=36)


class ReviewStatusUpdate(BaseModel):
    """Record review progress or return the paper for correction."""

    status: str = Field(max_length=20)
    overall_comment: str | None = Field(default=None, max_length=8000)

    @field_validator("status")
    @classmethod
    def _status(cls, value: str) -> str:
        allowed = {"in_review", "reviewed", "changes_requested"}
        if value not in allowed:
            raise ValueError(f"status must be one of {sorted(allowed)}")
        return value


# ── Candidate groups and final selection ───────────────────────────────


class GroupCreate(BaseModel):
    """Ensure a candidate group exists for one examination subject.

    A group is unique per institution + examination + normalised subject, so
    the same request twice returns the existing group rather than a duplicate.
    """

    examination_id: str = Field(min_length=1, max_length=36)
    subject_name: str = Field(min_length=1, max_length=200)
    subject_code: str | None = Field(default=None, max_length=40)
    template_id: str | None = Field(default=None, max_length=36)


class GroupPaperAttach(BaseModel):
    """Attach an existing paper to a candidate group."""

    paper_id: str = Field(min_length=1, max_length=36)


class CandidateCreate(BaseModel):
    """Create one independent faculty candidate paper inside a group.

    The candidate starts from a fresh empty draft. Another faculty member's
    draft, submission or review is never copied.
    """

    faculty_user_id: str = Field(min_length=1, max_length=128)
    deadline_at: datetime | None = None
    token_expires_at: datetime | None = None
    instructions: str | None = Field(default=None, max_length=4000)


class FinalSelectionCreate(BaseModel):
    """Choose one submitted faculty submission as the group's final paper.

    ``paper_id`` and ``version_id`` identify the exact immutable submission;
    the service derives the submission, assignment and faculty from it and
    rejects any combination that does not belong together.
    """

    paper_id: str = Field(min_length=1, max_length=36)
    version_id: str = Field(min_length=1, max_length=36)
    note: str | None = Field(default=None, max_length=2000)


# ── PDF generation ─────────────────────────────────────────────────────


class PdfGenerateRequest(BaseModel):
    """Generate (or explicitly regenerate) the official PDF for a version."""

    version_id: str = Field(min_length=1, max_length=36)
    regenerate: bool = False


# ── Institution preferences ────────────────────────────────────────────


class ExamPreferencesUpdate(BaseModel):
    """Partial update of the institution's examination preferences.

    Only the fields present are written; validation of the value itself lives
    in the settings registry so the API, admin console and tests share one
    definition of what is acceptable.
    """

    default_audience: str | None = None
    default_level: str | None = None
    field_schema: dict[str, Any] | None = None
    hidden_question_types: list[str] | None = None


_MAX_DESIGN_BLOCK_BYTES = 128 * 1024


class DesignBlockIn(BaseModel):
    """A reusable, institution-level design fragment."""

    name: str = Field(min_length=1, max_length=80)
    category: str | None = Field(default=None, max_length=40)
    payload: dict[str, Any] = Field(default_factory=dict)

    @field_validator("payload")
    @classmethod
    def _payload_size(cls, value: dict[str, Any]) -> dict[str, Any]:
        from json import dumps

        encoded = dumps(value, sort_keys=True, separators=(",", ":"), default=str)
        if len(encoded.encode("utf-8")) > _MAX_DESIGN_BLOCK_BYTES:
            raise ValueError(
                f"design block payload exceeds {_MAX_DESIGN_BLOCK_BYTES} bytes"
            )
        return value
