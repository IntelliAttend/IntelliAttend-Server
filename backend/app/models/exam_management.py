"""Examination paper management — templates, papers, revisions, assignments.

This is the authoring half of the examination domain. The existing
``exam_cycles`` / ``exam_series`` / ``exam_sessions`` tables answer *when* an
exam happens and *who* writes it; the tables here answer *what the question
paper says* and *who is allowed to change it*.

Three invariants shape the schema:

* **The paper is permanent, the version is disposable.** ``exam_papers.id`` and
  ``exam_papers.paper_code`` never change across revisions. Every revision is a
  new ``exam_paper_versions`` row, so a submitted paper is never rewritten in
  place.
* **A submitted version is immutable.** Sections and questions belong to a
  version, and a locked/submitted version is never edited. Reopening copies it
  into a new draft version.
* **The assignment is not the credential.** ``exam_paper_assignments`` stores
  only ``sha256(raw_token)``; possession of a link never grants access without
  an authenticated user whose id matches ``faculty_user_id``.

Every table carries ``institution_id`` and is covered by the same
``tenant_isolation`` row-level-security policy as the rest of the platform.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.exam_categories import EXAM_CATEGORY_VALUES
from app.models.base import Base

_JSON = JSONB().with_variant(JSON, "sqlite")

TEMPLATE_STATUSES = ("active", "archived")
TEMPLATE_ASSET_KINDS = ("college_logo", "intelliattend_logo", "image", "other")
PDF_STATUSES = ("completed", "failed")

#: Grace periods (in days) offered when moving a template or paper to Trash.
#: Permanent removal only becomes eligible once ``purge_after`` has passed.
RETENTION_DAY_OPTIONS = (15, 30)
DEFAULT_RETENTION_DAYS = 30

#: Every value ``examinations.category`` may hold. Sourced from the canonical
#: catalogue in ``app.core.exam_categories`` so the CHECK, the API validators
#: and the setup dropdown cannot drift apart.
EXAM_CATEGORIES = EXAM_CATEGORY_VALUES
EXAMINATION_STATUSES = ("draft", "published", "archived")

PAPER_STATUSES = ("draft", "assigned", "in_progress", "submitted", "locked", "archived")
PAPER_SIZES = ("A4", "A3", "LEGAL")
PAPER_ORIENTATIONS = ("portrait", "landscape")
PAPER_PRINT_SIDES = ("single", "double")

VERSION_STATUSES = ("draft", "submitted", "locked", "superseded")

QUESTION_TYPES = (
    "descriptive",
    "short_answer",
    "long_answer",
    "mcq",
    "numerical",
    "internal_choice",
)
DIFFICULTY_LEVELS = ("easy", "medium", "hard")

ASSIGNMENT_STATUSES = ("pending", "accepted", "revoked", "completed", "expired")

SUBMISSION_STATUSES = ("submitted", "locked")

#: Exam-branch review state for a submitted version. ``pending`` is the
#: implicit state before the branch records anything; ``changes_requested``
#: is a *request* the faculty must act on — it never unlocks the version.
REVIEW_STATUSES = ("pending", "in_review", "reviewed", "changes_requested")


def new_paper_code() -> str:
    """Return a permanent human-readable Paper ID, e.g. ``EXM-7F29A81C``.

    Eight hex characters come from ``secrets`` so the identifier is not
    guessable and does not leak creation order. Uniqueness is enforced by
    ``uq_exam_papers_institution_code``; the service retries on the
    vanishingly unlikely collision.
    """

    return f"EXM-{secrets.token_hex(4).upper()}"


def normalise_subject_key(subject_name: str | None, subject_code: str | None) -> str:
    """Stable grouping key for one examination subject.

    A subject code is the strongest identifier because it survives title
    edits; when it is absent (or blank) the subject name is trimmed,
    whitespace-collapsed and lower-cased. The same helper must be used by
    the assignment service and the later backfill so a group can never be
    duplicated by two different normalisations.
    """

    code = (subject_code or "").strip().lower()
    if code:
        return code
    name = " ".join((subject_name or "").split()).lower()
    if not name:
        raise ValueError("subject_name or subject_code is required to build a group key")
    return name


def _uuid() -> str:
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    return datetime.now(UTC)


class ExamTemplate(Base):
    """A reusable paper design: header, footer, typography and page format.

    ``design_json`` is the document layout (a JSONB document, versioned by
    ``schema_version``). Central templates are materialised per institution as
    ``is_system=True`` rows so tenant isolation stays a single-column rule.
    """

    __tablename__ = "exam_templates"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )

    name: Mapped[str] = mapped_column(String(150), nullable=False)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    design_json: Mapped[dict] = mapped_column(_JSON, nullable=False, default=dict)
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    branding_locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")

    # Soft-delete ("Trash") bookkeeping. ``deleted_at`` marks a row as trashed;
    # ``purge_after`` is when it becomes eligible for permanent removal and
    # ``retention_days`` records the chosen grace period (15 or 30). A trashed
    # row is never removed automatically before ``purge_after``.
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    purge_after: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    retention_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    deleted_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    duplicated_from_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("exam_templates.id", ondelete="SET NULL"), nullable=True
    )
    created_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    assets: Mapped[list[ExamTemplateAsset]] = relationship(
        "ExamTemplateAsset", back_populates="template", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "code", name="uq_exam_templates_institution_code"),
        UniqueConstraint("institution_id", "id", name="uq_exam_templates_institution_id"),
        CheckConstraint(
            "status IN ('active', 'archived')", name="ck_exam_templates_status"
        ),
        CheckConstraint("schema_version >= 1", name="ck_exam_templates_schema_version"),
        Index("ix_exam_templates_tenant_status", "institution_id", "status"),
        Index("ix_exam_templates_tenant_system", "institution_id", "is_system"),
        Index("ix_exam_templates_tenant_deleted", "institution_id", "deleted_at"),
    )


class ExamTemplateAsset(Base):
    """A logo or image bound to a template through the artifact ledger.

    The binary lives in object storage; this row is the tenant-scoped
    reference. ``artifact_id`` is nullable so deleting an artifact does not
    destroy the template layout.
    """

    __tablename__ = "exam_template_assets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    template_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exam_templates.id", ondelete="CASCADE"), nullable=False
    )
    artifact_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("artifacts.id", ondelete="SET NULL"), nullable=True
    )

    asset_kind: Mapped[str] = mapped_column(String(32), nullable=False, default="image")
    label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    metadata_json: Mapped[dict] = mapped_column(_JSON, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    template: Mapped[ExamTemplate] = relationship(
        "ExamTemplate", back_populates="assets"
    )

    __table_args__ = (
        CheckConstraint(
            "asset_kind IN ('college_logo', 'intelliattend_logo', 'image', 'other')",
            name="ck_exam_template_assets_kind",
        ),
        Index("ix_exam_template_assets_template", "institution_id", "template_id"),
        Index("ix_exam_template_assets_kind", "institution_id", "asset_kind"),
    )


class Examination(Base):
    """The examination a paper belongs to: category, academic context, dates."""

    __tablename__ = "examinations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    category: Mapped[str] = mapped_column(String(30), nullable=False, default="semester_end")
    academic_year: Mapped[str] = mapped_column(String(20), nullable=False)
    semester: Mapped[str | None] = mapped_column(String(20), nullable=True)

    department_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("departments.id", ondelete="SET NULL"), nullable=True
    )
    program_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("programs.id", ondelete="SET NULL"), nullable=True
    )
    section_id: Mapped[str | None] = mapped_column(
        String(50), ForeignKey("sections.id", ondelete="SET NULL"), nullable=True
    )
    course_code: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("courses.code", ondelete="SET NULL"), nullable=True
    )

    exam_series_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("exam_series.id", ondelete="SET NULL"), nullable=True
    )
    # Soft reference: the exam_sessions model is not registered in the ORM
    # metadata package (it pulls in a partial calendar-declaration chain), so
    # this stays an unconstrained integer rather than a broken FK.
    exam_session_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    starts_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    ends_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    settings_json: Mapped[dict] = mapped_column(_JSON, nullable=False, default=dict)

    created_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    papers: Mapped[list[ExamPaper]] = relationship(
        "ExamPaper",
        back_populates="examination",
        foreign_keys="ExamPaper.examination_id",
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "code", name="uq_examinations_institution_code"),
        UniqueConstraint("institution_id", "id", name="uq_examinations_institution_id"),
        CheckConstraint(
            "category IN ("
            + ", ".join(f"'{value}'" for value in EXAM_CATEGORY_VALUES)
            + ")",
            name="ck_examinations_category",
        ),
        CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name="ck_examinations_status",
        ),
        CheckConstraint(
            "ends_on IS NULL OR starts_on IS NULL OR ends_on >= starts_on",
            name="ck_examinations_date_bounds",
        ),
        Index("ix_examinations_tenant_status", "institution_id", "status"),
        Index("ix_examinations_tenant_year", "institution_id", "academic_year"),
    )


class ExamPaperGroup(Base):
    """All faculty candidates preparing one examination subject.

    A group is unique per institution + examination + normalized subject.
    Each candidate is a permanent ``ExamPaper`` row linked through
    ``ExamPaper.group_id`` so the existing paper/version/submission/review
    machinery can be reused unchanged. Grouping by subject code first keeps
    a code stable across title edits; the normalized name is the fallback.
    """

    __tablename__ = "exam_paper_groups"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    examination_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("examinations.id", ondelete="CASCADE"), nullable=False
    )

    subject_name: Mapped[str] = mapped_column(String(200), nullable=False)
    subject_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    #: ``normalise_subject_key()`` result. Never empty; unique per exam.
    subject_key: Mapped[str] = mapped_column(String(200), nullable=False)

    template_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("exam_templates.id", ondelete="SET NULL"), nullable=True
    )
    created_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    papers: Mapped[list[ExamPaper]] = relationship(
        "ExamPaper",
        back_populates="group",
        foreign_keys="ExamPaper.group_id",
    )
    selections: Mapped[list[ExamFinalPaperSelection]] = relationship(
        "ExamFinalPaperSelection",
        back_populates="group",
        foreign_keys="ExamFinalPaperSelection.group_id",
    )

    __table_args__ = (
        UniqueConstraint(
            "institution_id",
            "examination_id",
            "subject_key",
            name="uq_exam_paper_groups_institution_examination_subject",
        ),
        UniqueConstraint(
            "institution_id", "id", name="uq_exam_paper_groups_institution_id"
        ),
        UniqueConstraint(
            "institution_id",
            "id",
            "examination_id",
            name="uq_exam_paper_groups_institution_id_examination_id",
        ),
        ForeignKeyConstraint(
            ["institution_id", "examination_id"],
            ["examinations.institution_id", "examinations.id"],
            name="fk_exam_paper_groups_institution_examination",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "length(trim(subject_key)) > 0",
            name="ck_exam_paper_groups_subject_key",
        ),
        Index(
            "ix_exam_paper_groups_tenant_examination",
            "institution_id",
            "examination_id",
        ),
        Index("ix_exam_paper_groups_tenant_subject", "institution_id", "subject_key"),
    )


class ExamPaper(Base):
    """Permanent paper identity — the id and Paper ID survive every revision."""

    __tablename__ = "exam_papers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    examination_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("examinations.id", ondelete="RESTRICT"), nullable=False
    )
    template_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exam_templates.id", ondelete="RESTRICT"), nullable=False
    )
    #: Candidate group (examination + subject). Nullable for legacy papers and
    #: for a paper that has not yet been assigned to more than one faculty.
    #: Tenant integrity is enforced by the composite
    #: ``fk_exam_papers_institution_group`` foreign key below, not by a
    #: single-column FK, so a paper can never join another tenant's group.
    group_id: Mapped[str | None] = mapped_column(String(36), nullable=True)

    paper_code: Mapped[str] = mapped_column(
        String(32), nullable=False, default=new_paper_code
    )
    title: Mapped[str] = mapped_column(String(250), nullable=False)
    subject_name: Mapped[str] = mapped_column(String(200), nullable=False)
    subject_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    current_version_no: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Soft-delete ("Trash") bookkeeping — see ExamTemplate for the lifecycle.
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    purge_after: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    retention_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    deleted_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    paper_size: Mapped[str] = mapped_column(String(10), nullable=False, default="A4")
    orientation: Mapped[str] = mapped_column(
        String(10), nullable=False, default="portrait"
    )
    print_sides: Mapped[str] = mapped_column(String(10), nullable=False, default="single")
    branding_locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    created_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    examination: Mapped[Examination] = relationship(
        "Examination",
        back_populates="papers",
        foreign_keys="ExamPaper.examination_id",
    )
    group: Mapped[ExamPaperGroup | None] = relationship(
        "ExamPaperGroup", back_populates="papers", foreign_keys="ExamPaper.group_id"
    )
    template: Mapped[ExamTemplate] = relationship(
        "ExamTemplate", foreign_keys="ExamPaper.template_id"
    )
    versions: Mapped[list[ExamPaperVersion]] = relationship(
        "ExamPaperVersion",
        back_populates="paper",
        cascade="all, delete-orphan",
        order_by="ExamPaperVersion.version_no",
    )
    assignments: Mapped[list[ExamPaperAssignment]] = relationship(
        "ExamPaperAssignment", back_populates="paper", cascade="all, delete-orphan"
    )
    submissions: Mapped[list[ExamPaperSubmission]] = relationship(
        "ExamPaperSubmission", back_populates="paper"
    )

    __table_args__ = (
        UniqueConstraint(
            "institution_id", "paper_code", name="uq_exam_papers_institution_code"
        ),
        UniqueConstraint(
            "institution_id", "id", name="uq_exam_papers_institution_id"
        ),
        ForeignKeyConstraint(
            ["institution_id", "examination_id"],
            ["examinations.institution_id", "examinations.id"],
            name="fk_exam_papers_institution_examination",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["institution_id", "template_id"],
            ["exam_templates.institution_id", "exam_templates.id"],
            name="fk_exam_papers_institution_template",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["institution_id", "group_id"],
            ["exam_paper_groups.institution_id", "exam_paper_groups.id"],
            name="fk_exam_papers_institution_group",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('draft', 'assigned', 'in_progress', 'submitted', 'locked',"
            " 'archived')",
            name="ck_exam_papers_status",
        ),
        CheckConstraint(
            "paper_size IN ('A4', 'A3', 'LEGAL')", name="ck_exam_papers_size"
        ),
        CheckConstraint(
            "orientation IN ('portrait', 'landscape')",
            name="ck_exam_papers_orientation",
        ),
        CheckConstraint(
            "print_sides IN ('single', 'double')", name="ck_exam_papers_print_sides"
        ),
        CheckConstraint("current_version_no >= 0", name="ck_exam_papers_version_no"),
        Index("ix_exam_papers_tenant_status", "institution_id", "status"),
        Index("ix_exam_papers_tenant_examination", "institution_id", "examination_id"),
        Index("ix_exam_papers_tenant_group", "institution_id", "group_id"),
        Index("ix_exam_papers_tenant_deleted", "institution_id", "deleted_at"),
    )


class ExamPaperVersion(Base):
    """One immutable revision of a paper.

    ``draft`` is the only editable state. Submitting moves it to
    ``submitted``/``locked`` and the content snapshot is retained. Reopening
    creates a new row with ``previous_version_id`` pointing at the locked one.
    """

    __tablename__ = "exam_paper_versions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    paper_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exam_papers.id", ondelete="CASCADE"), nullable=False
    )
    previous_version_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("exam_paper_versions.id", ondelete="SET NULL"), nullable=True
    )

    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    version_label: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    change_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_snapshot: Mapped[dict | None] = mapped_column(_JSON, nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)

    created_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    submitted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    locked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    paper: Mapped[ExamPaper] = relationship("ExamPaper", back_populates="versions")
    sections: Mapped[list[ExamPaperSection]] = relationship(
        "ExamPaperSection",
        back_populates="version",
        cascade="all, delete-orphan",
        order_by="ExamPaperSection.section_order",
    )
    questions: Mapped[list[ExamPaperQuestion]] = relationship(
        "ExamPaperQuestion",
        back_populates="version",
        cascade="all, delete-orphan",
        order_by="ExamPaperQuestion.question_order",
    )

    __table_args__ = (
        UniqueConstraint("paper_id", "version_no", name="uq_exam_paper_versions_paper_no"),
        UniqueConstraint(
            "institution_id",
            "paper_id",
            "id",
            name="uq_exam_paper_versions_institution_paper_id_id",
        ),
        CheckConstraint(
            "status IN ('draft', 'submitted', 'locked', 'superseded')",
            name="ck_exam_paper_versions_status",
        ),
        CheckConstraint("version_no >= 1", name="ck_exam_paper_versions_no"),
        Index("ix_exam_paper_versions_tenant_paper", "institution_id", "paper_id"),
        Index("ix_exam_paper_versions_tenant_status", "institution_id", "status"),
        Index("ix_exam_paper_versions_current", "paper_id", "is_current"),
    )


class ExamPaperSection(Base):
    """A section or subsection of one paper version.

    Tables are stored as JSONB on the version/section; questions are normalised
    so marks totals and numbering can be validated server-side.
    """

    __tablename__ = "exam_paper_sections"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    paper_version_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exam_paper_versions.id", ondelete="CASCADE"), nullable=False
    )
    parent_section_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("exam_paper_sections.id", ondelete="CASCADE"), nullable=True
    )

    section_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    marks_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    #: Section-level rules that are not derivable from title/instructions:
    #: attempt policies ("answer any 5 of 7"), mark formulas ("5x4=20") and
    #: page limits. Optional and additive; existing rows read as ``{}``.
    metadata_json: Mapped[dict] = mapped_column(
        _JSON, nullable=False, default=dict, server_default="{}"
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    version: Mapped[ExamPaperVersion] = relationship(
        "ExamPaperVersion", back_populates="sections"
    )
    questions: Mapped[list[ExamPaperQuestion]] = relationship(
        "ExamPaperQuestion",
        back_populates="section",
        order_by="ExamPaperQuestion.question_order",
    )

    __table_args__ = (
        CheckConstraint("section_order >= 0", name="ck_exam_paper_sections_order"),
        Index(
            "ix_exam_paper_sections_version_order",
            "paper_version_id",
            "section_order",
        ),
        Index("ix_exam_paper_sections_tenant", "institution_id", "paper_version_id"),
    )


class ExamPaperQuestion(Base):
    """A question inside a paper version.

    ``content_json`` holds the authored rich content (text, equations as SVG,
    images, tables, special characters). ``prompt_text`` is a plain-text
    projection for search and accessibility. MCQ choices live in
    ``options_json``; internal choices share a ``choice_group``.
    """

    __tablename__ = "exam_paper_questions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    paper_version_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exam_paper_versions.id", ondelete="CASCADE"), nullable=False
    )
    section_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("exam_paper_sections.id", ondelete="SET NULL"), nullable=True
    )

    question_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    question_number: Mapped[str | None] = mapped_column(String(20), nullable=True)
    question_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="descriptive"
    )

    content_json: Mapped[dict] = mapped_column(_JSON, nullable=False, default=dict)
    prompt_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    options_json: Mapped[list | None] = mapped_column(_JSON, nullable=True)
    answer_json: Mapped[dict | None] = mapped_column(_JSON, nullable=True)

    marks: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    difficulty: Mapped[str | None] = mapped_column(String(10), nullable=True)
    choice_group: Mapped[str | None] = mapped_column(String(36), nullable=True)
    choice_label: Mapped[str | None] = mapped_column(String(20), nullable=True)

    syllabus_unit_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("syllabus_units.id", ondelete="SET NULL"), nullable=True
    )
    course_outcome_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("course_outcomes.id", ondelete="SET NULL"), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    version: Mapped[ExamPaperVersion] = relationship(
        "ExamPaperVersion", back_populates="questions"
    )
    section: Mapped[ExamPaperSection | None] = relationship(
        "ExamPaperSection", back_populates="questions"
    )

    __table_args__ = (
        CheckConstraint(
            "question_type IN ('descriptive', 'short_answer', 'long_answer', 'mcq',"
            " 'numerical', 'internal_choice')",
            name="ck_exam_paper_questions_type",
        ),
        CheckConstraint(
            "difficulty IS NULL OR difficulty IN ('easy', 'medium', 'hard')",
            name="ck_exam_paper_questions_difficulty",
        ),
        CheckConstraint("marks >= 0", name="ck_exam_paper_questions_marks"),
        CheckConstraint("question_order >= 0", name="ck_exam_paper_questions_order"),
        Index(
            "ix_exam_paper_questions_version_order",
            "paper_version_id",
            "question_order",
        ),
        Index(
            "ix_exam_paper_questions_section_order", "section_id", "question_order"
        ),
        Index("ix_exam_paper_questions_tenant", "institution_id", "paper_version_id"),
        Index("ix_exam_paper_questions_choice", "choice_group"),
    )


class ExamPaperAssignment(Base):
    """A faculty member's assignment to one paper, with a hashed link token."""

    __tablename__ = "exam_paper_assignments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    paper_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exam_papers.id", ondelete="CASCADE"), nullable=False
    )
    faculty_user_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    assigned_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    assignment_token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    token_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    deadline_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    instructions: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    paper: Mapped[ExamPaper] = relationship(
        "ExamPaper", back_populates="assignments"
    )

    __table_args__ = (
        UniqueConstraint(
            "paper_id", "faculty_user_id", name="uq_exam_paper_assignments_paper_faculty"
        ),
        UniqueConstraint(
            "institution_id",
            "paper_id",
            "id",
            "faculty_user_id",
            name="uq_exam_paper_assignments_institution_paper_id_id_faculty",
        ),
        CheckConstraint(
            "status IN ('pending', 'accepted', 'revoked', 'completed', 'expired')",
            name="ck_exam_paper_assignments_status",
        ),
        Index(
            "ix_exam_paper_assignments_tenant_faculty",
            "institution_id",
            "faculty_user_id",
            "status",
        ),
        Index(
            "ix_exam_paper_assignments_tenant_paper", "institution_id", "paper_id"
        ),
        Index(
            "uq_exam_paper_assignments_token",
            "assignment_token_hash",
            unique=True,
        ),
    )


class ExamPaperSubmission(Base):
    """Immutable record of a faculty submission for one locked version."""

    __tablename__ = "exam_paper_submissions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    paper_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exam_papers.id", ondelete="RESTRICT"), nullable=False
    )
    version_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exam_paper_versions.id", ondelete="RESTRICT"), nullable=False
    )
    assignment_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("exam_paper_assignments.id", ondelete="SET NULL"), nullable=True
    )
    submitted_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    submission_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="locked"
    )
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    content_snapshot: Mapped[dict] = mapped_column(_JSON, nullable=False, default=dict)
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)

    paper: Mapped[ExamPaper] = relationship(
        "ExamPaper", back_populates="submissions"
    )
    version: Mapped[ExamPaperVersion] = relationship("ExamPaperVersion")

    __table_args__ = (
        UniqueConstraint("version_id", name="uq_exam_paper_submissions_version"),
        UniqueConstraint(
            "institution_id",
            "paper_id",
            "id",
            name="uq_exam_paper_submissions_institution_paper_id_id",
        ),
        UniqueConstraint(
            "institution_id",
            "version_id",
            "id",
            name="uq_exam_paper_submissions_institution_version_id_id",
        ),
        UniqueConstraint(
            "institution_id",
            "assignment_id",
            "id",
            name="uq_exam_paper_submissions_institution_assignment_id_id",
        ),
        CheckConstraint(
            "submission_status IN ('submitted', 'locked')",
            name="ck_exam_paper_submissions_status",
        ),
        Index(
            "ix_exam_paper_submissions_tenant_paper",
            "institution_id",
            "paper_id",
            "submitted_at",
        ),
        Index("ix_exam_paper_submissions_tenant", "institution_id", "submitted_at"),
    )


class ExamPaperReview(Base):
    """Exam-branch review thread for one submitted paper version.

    A review is kept separate from the immutable submission snapshot: it only
    references ``version_id`` and stores review metadata plus a comment
    thread. Returning a paper for correction sets ``status`` to
    ``changes_requested``; it never mutates the version or its submission.
    """

    __tablename__ = "exam_paper_reviews"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    paper_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exam_papers.id", ondelete="CASCADE"), nullable=False
    )
    version_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exam_paper_versions.id", ondelete="CASCADE"), nullable=False
    )

    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    overall_comment: Mapped[str | None] = mapped_column(Text, nullable=True)

    reviewed_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    returned_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    comments: Mapped[list[ExamPaperReviewComment]] = relationship(
        "ExamPaperReviewComment",
        back_populates="review",
        cascade="all, delete-orphan",
        order_by="ExamPaperReviewComment.created_at",
    )

    __table_args__ = (
        UniqueConstraint("version_id", name="uq_exam_paper_reviews_version"),
        CheckConstraint(
            "status IN ('pending', 'in_review', 'reviewed', 'changes_requested')",
            name="ck_exam_paper_reviews_status",
        ),
        Index("ix_exam_paper_reviews_tenant_paper", "institution_id", "paper_id"),
        Index("ix_exam_paper_reviews_tenant_status", "institution_id", "status"),
    )


class ExamPaperReviewComment(Base):
    """A review comment, optionally anchored to a section or question.

    ``section_id``/``question_id`` are soft references to rows of the reviewed
    version (validated when the comment is written) so a comment never becomes
    a foreign-key blocker for history maintenance.
    """

    __tablename__ = "exam_paper_review_comments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    review_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exam_paper_reviews.id", ondelete="CASCADE"), nullable=False
    )
    section_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    question_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    author_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    review: Mapped[ExamPaperReview] = relationship(
        "ExamPaperReview", back_populates="comments"
    )

    __table_args__ = (
        Index("ix_exam_paper_review_comments_review", "review_id", "created_at"),
        Index("ix_exam_paper_review_comments_tenant", "institution_id"),
    )


class ExamPaperPdf(Base):
    """A generated PDF for one immutable submitted paper version.

    The PDF bytes live in the artifact ledger (``artifact_id``); this row is the
    version-specific metadata and generation history. A new submission creates a
    new version and therefore its own PDF; regeneration of the same version adds
    a ``revision`` and never overwrites an earlier artifact. ``is_current`` marks
    the latest successful generation per ``(paper_id, version_id)``.
    """

    __tablename__ = "exam_paper_pdfs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    paper_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exam_papers.id", ondelete="CASCADE"), nullable=False
    )
    version_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exam_paper_versions.id", ondelete="CASCADE"), nullable=False
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    artifact_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("artifacts.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="completed")
    is_current: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    file_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)

    generated_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    generated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    __table_args__ = (
        UniqueConstraint(
            "paper_id", "version_id", "revision", name="uq_exam_paper_pdfs_revision"
        ),
        CheckConstraint(
            "status IN ('completed', 'failed')", name="ck_exam_paper_pdfs_status"
        ),
        CheckConstraint("revision >= 1", name="ck_exam_paper_pdfs_revision_no"),
        Index("ix_exam_paper_pdfs_tenant_paper", "institution_id", "paper_id"),
        Index("ix_exam_paper_pdfs_tenant_version", "institution_id", "version_id"),
    )


class ExamFinalPaperSelection(Base):
    """The current and historical final-paper decisions for one group.

    A row points at the exact immutable submitted version, its submission and
    the faculty assignment that produced it. ``superseded_at`` keeps old
    decisions auditable while a partial unique index guarantees exactly one
    *active* selection per group. Composite foreign keys stop a selection
    from mixing a paper, version, submission and assignment that do not
    belong together.
    """

    __tablename__ = "exam_final_paper_selections"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    group_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("exam_paper_groups.id", ondelete="RESTRICT"),
        nullable=False,
    )
    examination_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("examinations.id", ondelete="RESTRICT"), nullable=False
    )

    #: Snapshots at selection time; the live paper/examination may change
    #: later but the final decision must stay legible.
    subject_name: Mapped[str] = mapped_column(String(200), nullable=False)
    subject_code: Mapped[str | None] = mapped_column(String(40), nullable=True)

    paper_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("exam_papers.id", ondelete="RESTRICT"), nullable=False
    )
    version_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("exam_paper_versions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    submission_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("exam_paper_submissions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    assignment_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("exam_paper_assignments.id", ondelete="RESTRICT"),
        nullable=False,
    )
    faculty_user_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )

    selected_by: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    selected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    superseded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    group: Mapped[ExamPaperGroup] = relationship(
        "ExamPaperGroup", back_populates="selections", foreign_keys=[group_id]
    )
    paper: Mapped[ExamPaper] = relationship("ExamPaper", foreign_keys=[paper_id])
    version: Mapped[ExamPaperVersion] = relationship(
        "ExamPaperVersion", foreign_keys=[version_id]
    )
    submission: Mapped[ExamPaperSubmission] = relationship(
        "ExamPaperSubmission", foreign_keys=[submission_id]
    )
    assignment: Mapped[ExamPaperAssignment] = relationship(
        "ExamPaperAssignment", foreign_keys=[assignment_id]
    )

    __table_args__ = (
        # The paper must belong to the same tenant as the selection.
        ForeignKeyConstraint(
            ["institution_id", "paper_id"],
            ["exam_papers.institution_id", "exam_papers.id"],
            name="fk_exam_final_selection_institution_paper",
            ondelete="RESTRICT",
        ),
        # The version must belong to the selected paper *and* tenant.
        ForeignKeyConstraint(
            ["institution_id", "paper_id", "version_id"],
            [
                "exam_paper_versions.institution_id",
                "exam_paper_versions.paper_id",
                "exam_paper_versions.id",
            ],
            name="fk_exam_final_selection_institution_paper_version",
            ondelete="RESTRICT",
        ),
        # The selection must belong to the group's tenant and examination.
        ForeignKeyConstraint(
            ["institution_id", "group_id", "examination_id"],
            [
                "exam_paper_groups.institution_id",
                "exam_paper_groups.id",
                "exam_paper_groups.examination_id",
            ],
            name="fk_exam_final_selection_institution_group_examination",
            ondelete="RESTRICT",
        ),
        # The submission must belong to the selected paper and tenant ...
        ForeignKeyConstraint(
            ["institution_id", "paper_id", "submission_id"],
            [
                "exam_paper_submissions.institution_id",
                "exam_paper_submissions.paper_id",
                "exam_paper_submissions.id",
            ],
            name="fk_exam_final_selection_institution_paper_submission",
            ondelete="RESTRICT",
        ),
        # ... and to the selected version.
        ForeignKeyConstraint(
            ["institution_id", "version_id", "submission_id"],
            [
                "exam_paper_submissions.institution_id",
                "exam_paper_submissions.version_id",
                "exam_paper_submissions.id",
            ],
            name="fk_exam_final_selection_institution_version_submission",
            ondelete="RESTRICT",
        ),
        # The assignment must be the selected faculty's assignment on this
        # paper, in the same tenant.
        ForeignKeyConstraint(
            ["institution_id", "paper_id", "assignment_id", "faculty_user_id"],
            [
                "exam_paper_assignments.institution_id",
                "exam_paper_assignments.paper_id",
                "exam_paper_assignments.id",
                "exam_paper_assignments.faculty_user_id",
            ],
            name="fk_exam_final_selection_institution_paper_assignment_faculty",
            ondelete="RESTRICT",
        ),
        # The submission must be the one produced by that assignment.
        ForeignKeyConstraint(
            ["institution_id", "assignment_id", "submission_id"],
            [
                "exam_paper_submissions.institution_id",
                "exam_paper_submissions.assignment_id",
                "exam_paper_submissions.id",
            ],
            name="fk_exam_final_selection_institution_assignment_submission",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "superseded_at IS NULL OR superseded_at >= selected_at",
            name="ck_exam_final_paper_selections_superseded_after_selected",
        ),
        Index(
            "ix_exam_final_paper_selections_tenant_examination",
            "institution_id",
            "examination_id",
        ),
        Index(
            "ix_exam_final_paper_selections_tenant_paper",
            "institution_id",
            "paper_id",
        ),
        Index(
            "ix_exam_final_paper_selections_tenant_faculty",
            "institution_id",
            "faculty_user_id",
        ),
        Index(
            "ix_exam_final_paper_selections_group_history",
            "group_id",
            "selected_at",
        ),
        # Exactly one active selection per group; history rows remain.
        Index(
            "uq_exam_final_paper_selections_current",
            "group_id",
            unique=True,
            postgresql_where=text("superseded_at IS NULL"),
            sqlite_where=text("superseded_at IS NULL"),
        ),
    )
