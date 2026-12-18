"""Business logic for examination templates, papers and faculty assignments.

Everything here is server-authoritative: state transitions, ownership,
tenant scope, marks validation and token hashing are decided in this module,
never by a client. The router only translates requests and maps errors.

No function logs or audits question text, tokens or credentials. Audit
details carry ids and statuses only.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.authorization import AuthContext
from app.core.exam_categories import (
    all_exam_category_options,
    categories_for_institution_type,
    exam_audience_for_institution_type,
)
from app.core.tenancy.repository import scope_select, stamp_instance
from app.models.department import Course, Department, Program, Section
from app.models.exam_management import (
    DEFAULT_RETENTION_DAYS,
    RETENTION_DAY_OPTIONS,
    ExamFinalPaperSelection,
    Examination,
    ExamPaper,
    ExamPaperAssignment,
    ExamPaperGroup,
    ExamPaperPdf,
    ExamPaperQuestion,
    ExamPaperReview,
    ExamPaperReviewComment,
    ExamPaperSection,
    ExamPaperSubmission,
    ExamPaperVersion,
    ExamTemplate,
    ExamTemplateAsset,
    new_paper_code,
    normalise_subject_key,
)
from app.models.institution import Institution
from app.modules.exam_management.errors import (
    ExamConflictError,
    ExamForbiddenError,
    ExamManagementError,
    ExamNotFoundError,
    ExamUnprocessableError,
    ExamValidationError,
)
from app.modules.exam_management.question_types import validate_content_kind

logger = logging.getLogger(__name__)

_PAPER_CODE_ATTEMPTS = 8

#: The platform's College standard templates. They all print one shared
#: letterhead so a college sees the same header whichever starter it picks.
_COLLEGE_STANDARD_CODES = (
    "system_college_semester",
    "system_college_register",
)


def _college_standard_header() -> dict[str, Any]:
    """The shared College letterhead, in one place.

    ``Code No`` sits on the left, a boxed ``Regulation`` on the right, then the
    logos flank the centred institution, followed by the Roll-No grid and the
    separator rule. Time, Date, Max. Marks and Program are deliberately absent.
    """

    return {
        "rows": [],
        "left_text": {"enabled": True, "text": "Code No: {subject_code}"},
        "right_text": {"enabled": True, "text": "{regulation}"},
        "roll_no": {
            "enabled": True,
            "label": "Roll No",
            "rows": 1,
            "columns": 12,
            "box_style": "box",
        },
    }


def _apply_college_standard_header(design: dict[str, Any]) -> bool:
    """Rewrite ``design`` in place with the shared College letterhead.

    Returns ``True`` when something changed, so callers only persist a real
    difference. Exam details rows (the old ``Program`` / ``Programme`` lines)
    are dropped because the corrected header shows no extra fields.
    """

    header = _college_standard_header()
    changed = design.get("header") != header
    design["header"] = header
    exam = design.get("exam")
    if isinstance(exam, dict) and exam.get("extra_rows"):
        exam = {key: value for key, value in exam.items() if key != "extra_rows"}
        design["exam"] = exam
        changed = True
    return changed


_DEFAULT_TEMPLATES = (
    {
        "code": "system_a4_portrait",
        "name": "Standard A4 (Portrait)",
        "design": {
            "page": {"size": "A4", "orientation": "portrait", "margins": "20mm"},
            "header": {"logo_left": True, "institution_center": True, "logo_right": True},
        },
    },
    {
        "code": "system_a3_landscape",
        "name": "Standard A3 (Landscape)",
        "design": {
            "page": {"size": "A3", "orientation": "landscape", "margins": "15mm"},
            "header": {"logo_left": True, "institution_center": True, "logo_right": True},
        },
    },
    {
        "code": "system_school_worksheet",
        "name": "School Worksheet (Primary)",
        "design": {
            "meta": {
                "name": "School Worksheet (Primary)",
                "description": "Friendly activity worksheet for pre-primary and primary classes.",
                "audience": "school",
                "level": "primary",
                "language": "en",
                "tags": ["worksheet", "primary", "activity"],
            },
            "page": {"size": "A4", "orientation": "portrait", "margins": "16mm"},
            "header": {
                "height": 28,
                "rows": [
                    {
                        "id": "school_ws_r1",
                        "left": "Class: {class}",
                        "center": "{subject_name}",
                        "right": "Date: {date}",
                        "font_size": 11,
                        "visible": True,
                    }
                ],
            },
            "body": {"font_size": 13, "line_height": 1.7, "element_spacing": 9},
            "exam": {
                "enabled": True,
                "layout": "inline",
                "extra_rows": [
                    {
                        "id": "school_ws_e1",
                        "label": "Academic year",
                        "value": "{academic_year}",
                        "visible": True,
                    }
                ],
            },
        },
    },
    {
        "code": "system_school_term_exam",
        "name": "School Term Examination",
        "design": {
            "meta": {
                "name": "School Term Examination",
                "description": "Standard term-end paper for middle and secondary classes.",
                "audience": "school",
                "level": "secondary",
                "language": "en",
                "tags": ["school", "term", "secondary"],
            },
            "page": {"size": "A4", "orientation": "portrait", "margins": "18mm"},
            "header": {
                "rows": [
                    {
                        "id": "school_term_r1",
                        "left": "Class: {class}",
                        "center": "Regulation: {regulation}",
                        "right": "Time: {time}",
                        "font_size": 10,
                        "visible": True,
                    },
                    {
                        "id": "school_term_r2",
                        "left": "Max. Marks: {max_marks}",
                        "center": "Academic Year: {academic_year}",
                        "right": "Date: {date}",
                        "font_size": 10,
                        "visible": True,
                    },
                ],
                "roll_no": {
                    "enabled": True,
                    "label": "Roll No",
                    "rows": 1,
                    "columns": 10,
                    "box_style": "box",
                },
            },
            "body": {"font_size": 11, "element_spacing": 6},
            "exam": {"enabled": True, "layout": "inline"},
        },
    },
    {
        "code": "system_school_board_exam",
        "name": "School Board Examination",
        "design": {
            "meta": {
                "name": "School Board Examination",
                "description": "Register-style paper for senior secondary board examinations.",
                "audience": "school",
                "level": "senior",
                "language": "en",
                "tags": ["school", "board", "senior"],
            },
            "page": {"size": "A4", "orientation": "portrait", "margins": "18mm"},
            "header": {
                "rows": [
                    {
                        "id": "school_board_r1",
                        "left": "Code No: {subject_code}",
                        "center": "Regulation: {regulation}",
                        "right": "Time: {time}",
                        "font_size": 10,
                        "visible": True,
                    },
                    {
                        "id": "school_board_r2",
                        "left": "Max. Marks: {max_marks}",
                        "center": "Academic Year: {academic_year}",
                        "right": "Date: {date}",
                        "font_size": 10,
                        "visible": True,
                    },
                ],
                "roll_no": {
                    "enabled": True,
                    "label": "Roll No",
                    "rows": 2,
                    "columns": 10,
                    "show_index": True,
                    "box_style": "box",
                },
            },
            "body": {"font_size": 11, "element_spacing": 6},
            "exam": {"enabled": True, "layout": "inline"},
        },
    },
    {
        "code": "system_college_semester",
        "name": "College Semester Examination",
        "design": {
            "meta": {
                "name": "College Semester Examination",
                "description": "Flow-style semester paper for undergraduate programmes.",
                "audience": "college",
                "level": "undergrad",
                "language": "en",
                "tags": ["college", "semester", "undergrad"],
            },
            "page": {"size": "A4", "orientation": "portrait", "margins": "18mm"},
            "header": _college_standard_header(),
            "body": {"font_size": 11, "element_spacing": 6},
            "exam": {"enabled": True, "layout": "inline"},
        },
    },
    {
        "code": "system_college_register",
        "name": "College Register Paper (CO / BTL)",
        "design": {
            "meta": {
                "name": "College Register Paper (CO / BTL)",
                "description": "Tabular engineering paper with Course Outcome and Bloom's level columns.",
                "audience": "college",
                "level": "engineering",
                "language": "en",
                "tags": ["college", "engineering", "register", "co", "btl"],
            },
            "page": {"size": "A4", "orientation": "portrait", "margins": "16mm"},
            "header": _college_standard_header(),
            "body": {
                "font_size": 10,
                "element_spacing": 4,
                "layout": "tabular",
                "choice_numbering": "sequential",
                "outcome_columns": {"bcll": True, "co": True, "marks": True},
            },
            "exam": {"enabled": True, "layout": "inline"},
        },
    },
)


def _now() -> datetime:
    return datetime.now(UTC)


def _as_aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


#: How recent a Firebase authentication must be to reopen a submitted paper.
REAUTH_WINDOW_SECONDS = 300
#: Small allowance for clock skew before an ``auth_time`` counts as "future".
REAUTH_FUTURE_TOLERANCE_SECONDS = 60


def assert_recent_auth(ctx: AuthContext, *, now: datetime | None = None) -> None:
    """Require a verified Firebase ``auth_time`` within the reopen window.

    The value comes from the backend-verified ID token (``AuthContext.auth_time``)
    — never a client-provided boolean or timestamp, and never ``iat``.
    """

    auth_time = getattr(ctx, "auth_time", None)
    if auth_time is None:
        raise ExamForbiddenError(
            "RECENT_AUTH_REQUIRED",
            "Re-authenticate before reopening this paper",
        )
    reference = now or _now()
    age = reference.timestamp() - float(auth_time)
    if age < -REAUTH_FUTURE_TOLERANCE_SECONDS:
        raise ExamForbiddenError(
            "RECENT_AUTH_REQUIRED",
            "The authentication timestamp is in the future",
        )
    if age > REAUTH_WINDOW_SECONDS:
        raise ExamForbiddenError(
            "RECENT_AUTH_REQUIRED",
            "Re-authenticate before reopening this paper",
        )


def canonical_hash(payload: Any) -> str:
    """A stable hash of authored content, used as the concurrency token."""
    encoded = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def hash_assignment_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _version_label(paper_code: str, version_no: int) -> str:
    return f"{paper_code}-V{version_no}"


#: Lifecycle buckets a template/paper list can be filtered by. ``active`` and
#: ``archived`` are the two visible states; ``trash`` is the soft-deleted set
#: awaiting permanent removal; ``all`` returns everything in scope.
LIFECYCLE_FILTERS = ("active", "archived", "trash", "all")


def normalise_retention(days: int | None) -> int:
    """Validate the Trash grace period against the offered 15/30-day options."""
    if days is None:
        return DEFAULT_RETENTION_DAYS
    if days not in RETENTION_DAY_OPTIONS:
        raise ExamValidationError(
            "INVALID_RETENTION",
            f"retention_days must be one of {list(RETENTION_DAY_OPTIONS)}",
        )
    return days


def apply_lifecycle(
    stmt: Any,
    model: Any,
    lifecycle: str | None,
    *,
    active_status: str | None = "active",
) -> Any:
    """Constrain a template/paper statement to one lifecycle bucket.

    Tenant scoping is applied separately by ``scope_select``; this only adds the
    archive/trash predicates. ``None`` (the legacy default) hides trashed rows
    so existing callers keep working unchanged.

    ``active_status`` names the status value that means "active" (templates use
    ``"active"``); pass ``None`` for models whose non-archived rows carry richer
    statuses (papers: draft/assigned/in_progress/submitted/locked), where the
    active bucket is simply everything that is not archived.
    """
    if lifecycle == "all":
        return stmt
    if lifecycle == "trash":
        return stmt.where(model.deleted_at.is_not(None))
    if lifecycle in (None, "active", "archived"):
        stmt = stmt.where(model.deleted_at.is_(None))
        if lifecycle == "archived":
            stmt = stmt.where(model.status == "archived")
        elif lifecycle == "active":
            stmt = (
                stmt.where(model.status == active_status)
                if active_status is not None
                else stmt.where(model.status != "archived")
            )
        return stmt
    raise ExamValidationError("INVALID_LIFECYCLE", "Unknown lifecycle filter")


def lifecycle_of(row: Any) -> str:
    if row.deleted_at is not None:
        return "trash"
    return "archived" if row.status == "archived" else "active"


async def _audit(
    session: AsyncSession,
    *,
    institution_id: str,
    actor_id: str,
    action: str,
    target_id: str | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    from app.core.tenancy.audit import record_tenant_audit

    await record_tenant_audit(
        session,
        institution_id=institution_id,
        actor_id=actor_id,
        action=action,
        target_id=target_id,
        detail=detail or {},
    )


def _assert_exam_branch(ctx: AuthContext) -> None:
    """Only the examination branch may group, split or select papers."""

    from app.modules.exam_management.permissions import is_branch

    if not is_branch(ctx):
        raise ExamForbiddenError(
            "CANDIDATE_FORBIDDEN",
            "Only the examination branch can manage candidates and final selection",
        )


async def _active_selection_for_paper(
    session: AsyncSession, paper_id: str
) -> ExamFinalPaperSelection | None:
    """The live final-selection row pointing at this paper, if any.

    Used to protect a selected final paper from archiving, trashing or being
    detached. ``superseded_at`` history rows are deliberately ignored.
    """

    return (
        await session.execute(
            scope_select(select(ExamFinalPaperSelection), ExamFinalPaperSelection).where(
                ExamFinalPaperSelection.paper_id == paper_id,
                ExamFinalPaperSelection.superseded_at.is_(None),
            )
        )
    ).scalars().first()


# ══════════════════════════════════════════════════════════════════════
# Templates
# ══════════════════════════════════════════════════════════════════════


class TemplateService:
    @staticmethod
    async def ensure_system_templates(
        session: AsyncSession, *, institution_id: str
    ) -> None:
        """Materialise the platform's standard templates for this institution.

        Idempotent. Central templates are per-institution rows flagged
        ``is_system`` so tenant isolation stays a single-column rule; they
        cannot be edited or archived, only duplicated.
        """
        existing = set(
            (
                await session.execute(
                    scope_select(select(ExamTemplate.code), ExamTemplate).where(
                        ExamTemplate.is_system.is_(True)
                    )
                )
            ).scalars().all()
        )
        created = False
        for spec in _DEFAULT_TEMPLATES:
            if spec["code"] in existing:
                continue
            session.add(
                ExamTemplate(
                    id=str(uuid.uuid4()),
                    institution_id=institution_id,
                    name=spec["name"],
                    code=spec["code"],
                    design_json=spec["design"],
                    schema_version=1,
                    is_system=True,
                    branding_locked=True,
                    status="active",
                )
            )
            created = True
        if created:
            await session.flush()

        # Re-assert the shared College letterhead on every materialised College
        # standard row, so institutions seeded before the header changed render
        # the same corrected header. System templates are immutable, so this
        # only ever rewrites the platform's own defaults — never a custom copy.
        reconciled = False
        rows = (
            await session.execute(
                scope_select(select(ExamTemplate), ExamTemplate).where(
                    ExamTemplate.is_system.is_(True),
                    ExamTemplate.code.in_(_COLLEGE_STANDARD_CODES),
                )
            )
        ).scalars().all()
        for row in rows:
            design = json.loads(json.dumps(row.design_json or {}))
            if not _apply_college_standard_header(design):
                continue
            row.design_json = design
            row.updated_at = _now()
            reconciled = True

        if created or reconciled:
            # Persist the materialised rows: list() and its callers build the
            # response from this session, but a later request (detail, preview,
            # duplicate) runs in a new session. Without the commit the rows are
            # rolled back and every returned id is a 404 on the next call.
            await session.commit()

    @staticmethod
    async def _get(
        session: AsyncSession, template_id: str, *, include_deleted: bool = False
    ) -> ExamTemplate:
        stmt = scope_select(select(ExamTemplate), ExamTemplate).where(
            ExamTemplate.id == template_id
        )
        if not include_deleted:
            stmt = stmt.where(ExamTemplate.deleted_at.is_(None))
        row = (await session.execute(stmt)).scalar_one_or_none()
        if row is None:
            raise ExamNotFoundError("TEMPLATE_NOT_FOUND", "Template not found")
        return row

    @staticmethod
    async def list(
        session: AsyncSession,
        *,
        institution_id: str,
        status: str | None = None,
        lifecycle: str | None = None,
        include_system: bool = True,
    ) -> list[dict[str, Any]]:
        await TemplateService.ensure_system_templates(
            session, institution_id=institution_id
        )
        stmt = apply_lifecycle(
            scope_select(select(ExamTemplate), ExamTemplate), ExamTemplate, lifecycle
        )
        # ``status`` is the legacy filter; ``lifecycle`` (when given) wins.
        if lifecycle is None and status:
            stmt = stmt.where(ExamTemplate.status == status)
        if not include_system:
            stmt = stmt.where(ExamTemplate.is_system.is_(False))
        rows = (
            await session.execute(stmt.order_by(ExamTemplate.is_system.desc(), ExamTemplate.name))
        ).scalars().all()
        return [_template_out(r) for r in rows]

    @staticmethod
    async def get(session: AsyncSession, template_id: str) -> dict[str, Any]:
        row = await TemplateService._get(session, template_id)
        return _template_out(row)

    @staticmethod
    async def create(
        session: AsyncSession,
        ctx: AuthContext,
        *,
        name: str,
        code: str,
        description: str | None,
        design_json: dict[str, Any],
        schema_version: int,
        branding_locked: bool,
    ) -> dict[str, Any]:
        dup = (
            await session.execute(
                scope_select(select(ExamTemplate.id), ExamTemplate).where(
                    ExamTemplate.code == code
                )
            )
        ).first()
        if dup is not None:
            raise ExamConflictError("TEMPLATE_CODE_EXISTS", "A template with this code exists")
        row = ExamTemplate(
            institution_id=ctx.institution_id or "",
            name=name,
            code=code,
            description=description,
            design_json=design_json,
            schema_version=schema_version,
            branding_locked=branding_locked,
            is_system=False,
            status="active",
            created_by=ctx.user_id,
        )
        stamp_instance(row)
        session.add(row)
        await session.flush()
        await _audit(
            session,
            institution_id=row.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_TEMPLATE_CREATED",
            target_id=row.id,
            detail={"code": code},
        )
        await session.commit()
        return _template_out(row)

    @staticmethod
    async def update(
        session: AsyncSession,
        ctx: AuthContext,
        template_id: str,
        *,
        fields: dict[str, Any],
        expected_updated_at: str | None = None,
    ) -> dict[str, Any]:
        row = await TemplateService._get(session, template_id)
        if row.is_system:
            raise ExamForbiddenError(
                "SYSTEM_TEMPLATE_IMMUTABLE",
                "Centrally provided templates cannot be modified; duplicate it instead",
            )
        if expected_updated_at and not _timestamps_match(row.updated_at, expected_updated_at):
            raise ExamConflictError("STALE_TEMPLATE", "Template was modified by someone else")
        for key, value in fields.items():
            if value is not None:
                setattr(row, key, value)
        row.updated_at = _now()
        await session.flush()
        await _audit(
            session,
            institution_id=row.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_TEMPLATE_UPDATED",
            target_id=row.id,
            detail={"fields": sorted(k for k, v in fields.items() if v is not None)},
        )
        await session.commit()
        return _template_out(row)

    @staticmethod
    async def duplicate(
        session: AsyncSession,
        ctx: AuthContext,
        template_id: str,
        *,
        name: str | None,
        code: str | None,
    ) -> dict[str, Any]:
        source = await TemplateService._get(session, template_id)
        new_code = code or f"{source.code}_copy_{secrets.token_hex(2)}"
        dup = (
            await session.execute(
                scope_select(select(ExamTemplate.id), ExamTemplate).where(
                    ExamTemplate.code == new_code
                )
            )
        ).first()
        if dup is not None:
            raise ExamConflictError("TEMPLATE_CODE_EXISTS", "A template with this code exists")
        row = ExamTemplate(
            institution_id=source.institution_id,
            name=name or f"{source.name} (copy)",
            code=new_code,
            description=source.description,
            design_json=json.loads(json.dumps(source.design_json)),
            schema_version=source.schema_version,
            branding_locked=source.branding_locked,
            is_system=False,
            status="active",
            duplicated_from_id=source.id,
            created_by=ctx.user_id,
        )
        stamp_instance(row)
        session.add(row)
        await session.flush()
        await _audit(
            session,
            institution_id=row.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_TEMPLATE_DUPLICATED",
            target_id=row.id,
            detail={"source_id": source.id},
        )
        await session.commit()
        return _template_out(row)

    @staticmethod
    async def archive(
        session: AsyncSession, ctx: AuthContext, template_id: str
    ) -> dict[str, Any]:
        row = await TemplateService._get(session, template_id)
        if row.is_system:
            raise ExamForbiddenError(
                "SYSTEM_TEMPLATE_IMMUTABLE", "Centrally provided templates cannot be archived"
            )
        if row.status == "archived":
            return _template_out(row)
        row.status = "archived"
        row.updated_at = _now()
        await session.flush()
        await _audit(
            session,
            institution_id=row.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_TEMPLATE_ARCHIVED",
            target_id=row.id,
        )
        await session.commit()
        return _template_out(row)

    @staticmethod
    async def restore(session: AsyncSession, ctx: AuthContext, template_id: str) -> dict[str, Any]:
        """Un-archive a template so it is offered for new papers again."""
        row = await TemplateService._get(session, template_id)
        if row.is_system:
            raise ExamForbiddenError(
                "SYSTEM_TEMPLATE_IMMUTABLE", "Centrally provided templates cannot be restored"
            )
        if row.status != "archived":
            return _template_out(row)
        row.status = "active"
        row.updated_at = _now()
        await session.flush()
        await _audit(
            session,
            institution_id=row.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_TEMPLATE_RESTORED",
            target_id=row.id,
        )
        await session.commit()
        return _template_out(row)

    @staticmethod
    async def trash(
        session: AsyncSession,
        ctx: AuthContext,
        template_id: str,
        *,
        retention_days: int | None = None,
    ) -> dict[str, Any]:
        """Soft-delete: hide the template and schedule permanent removal.

        The row is never hard-deleted here; it moves to Trash and becomes
        eligible for purge only after ``retention_days`` (15 or 30).
        """
        row = await TemplateService._get(session, template_id)
        if row.is_system:
            raise ExamForbiddenError(
                "SYSTEM_TEMPLATE_IMMUTABLE",
                "Centrally provided templates cannot be deleted",
            )
        if row.deleted_at is not None:
            return _template_out(row)
        days = normalise_retention(retention_days)
        now = _now()
        row.deleted_at = now
        row.purge_after = now + timedelta(days=days)
        row.retention_days = days
        row.deleted_by = ctx.user_id
        row.updated_at = now
        await session.flush()
        await _audit(
            session,
            institution_id=row.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_TEMPLATE_TRASHED",
            target_id=row.id,
            detail={"retention_days": days},
        )
        await session.commit()
        return _template_out(row)

    @staticmethod
    async def restore_from_trash(
        session: AsyncSession, ctx: AuthContext, template_id: str
    ) -> dict[str, Any]:
        row = await TemplateService._get(session, template_id, include_deleted=True)
        if row.deleted_at is None:
            return _template_out(row)
        row.deleted_at = None
        row.purge_after = None
        row.retention_days = None
        row.deleted_by = None
        row.updated_at = _now()
        await session.flush()
        await _audit(
            session,
            institution_id=row.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_TEMPLATE_TRASH_RESTORED",
            target_id=row.id,
        )
        await session.commit()
        return _template_out(row)

    @staticmethod
    async def purge_expired(
        session: AsyncSession, *, now: datetime | None = None
    ) -> int:
        """Permanently remove trashed templates past their retention date.

        Only rows that are (a) trashed, (b) past ``purge_after``, (c) not
        system-provided and (d) no longer referenced by any paper are removed.
        A template still referenced by a paper is skipped, never orphaned.
        Returns the number of rows removed.
        """
        moment = now or _now()
        rows = (
            await session.execute(
                scope_select(select(ExamTemplate), ExamTemplate).where(
                    ExamTemplate.deleted_at.is_not(None),
                    ExamTemplate.purge_after.is_not(None),
                    ExamTemplate.purge_after <= moment,
                    ExamTemplate.is_system.is_(False),
                )
            )
        ).scalars().all()
        removed = 0
        for row in rows:
            referenced = (
                await session.execute(
                    scope_select(select(ExamPaper.id), ExamPaper).where(
                        ExamPaper.template_id == row.id
                    )
                )
            ).first()
            if referenced is not None:
                continue
            await session.delete(row)
            removed += 1
        if removed:
            await session.commit()
        return removed

    @staticmethod
    async def list_assets(
        session: AsyncSession, template_id: str
    ) -> list[dict[str, Any]]:
        await TemplateService._get(session, template_id)
        rows = (
            await session.execute(
                scope_select(select(ExamTemplateAsset), ExamTemplateAsset).where(
                    ExamTemplateAsset.template_id == template_id,
                    ExamTemplateAsset.is_active.is_(True),
                )
            )
        ).scalars().all()
        return [_asset_out(r) for r in rows]

    @staticmethod
    async def add_asset(
        session: AsyncSession,
        ctx: AuthContext,
        template_id: str,
        *,
        data: bytes,
        file_name: str,
        mime_type: str,
        asset_kind: str,
        label: str | None,
        metadata_json: dict[str, Any],
    ) -> dict[str, Any]:
        from app.services.storage.artifact_service import ArtifactService, ArtifactServiceError

        template = await TemplateService._get(session, template_id)
        if template.is_system:
            raise ExamForbiddenError(
                "SYSTEM_TEMPLATE_IMMUTABLE",
                "Centrally provided templates cannot take new assets; duplicate it instead",
            )
        try:
            artifact = await ArtifactService.upload(
                session,
                data=data,
                file_name=file_name,
                mime_type=mime_type,
                kind="exam_asset",
                entity_type="exam_template",
                owner_id=ctx.user_id,
                actor_id=ctx.user_id,
                entity_id=template.id,
            )
        except ArtifactServiceError as exc:
            raise ExamValidationError(exc.code, exc.message) from exc

        row = ExamTemplateAsset(
            institution_id=template.institution_id,
            template_id=template.id,
            artifact_id=artifact.id,
            asset_kind=asset_kind,
            label=label,
            metadata_json=metadata_json,
        )
        stamp_instance(row)
        session.add(row)
        await session.flush()
        await _audit(
            session,
            institution_id=template.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_TEMPLATE_ASSET_ADDED",
            target_id=row.id,
            detail={"template_id": template.id, "asset_kind": asset_kind},
        )
        await session.commit()
        return _asset_out(row)

    @staticmethod
    async def delete_asset(
        session: AsyncSession, ctx: AuthContext, template_id: str, asset_id: str
    ) -> None:
        await TemplateService._get(session, template_id)
        row = (
            await session.execute(
                scope_select(select(ExamTemplateAsset), ExamTemplateAsset).where(
                    ExamTemplateAsset.id == asset_id,
                    ExamTemplateAsset.template_id == template_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise ExamNotFoundError("ASSET_NOT_FOUND", "Asset not found")
        row.is_active = False
        await session.flush()
        await _audit(
            session,
            institution_id=row.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_TEMPLATE_ASSET_REMOVED",
            target_id=row.id,
            detail={"template_id": template_id},
        )
        await session.commit()

    @staticmethod
    async def preview(session: AsyncSession, template_id: str) -> dict[str, Any]:
        row = await TemplateService._get(session, template_id)
        assets = (
            await session.execute(
                scope_select(select(ExamTemplateAsset), ExamTemplateAsset).where(
                    ExamTemplateAsset.template_id == template_id,
                    ExamTemplateAsset.is_active.is_(True),
                )
            )
        ).scalars().all()
        return {
            "template": _template_out(row),
            "assets": [_asset_out(a) for a in assets],
        }


# ══════════════════════════════════════════════════════════════════════
# Examinations
# ══════════════════════════════════════════════════════════════════════


class ExaminationService:
    #: Optional columns on ``examinations`` that reference tenant-owned rows.
    #: Each one is checked before the write so a typo becomes a 400 that names
    #: the field, instead of a foreign-key IntegrityError surfacing as a 500.
    _REFERENCE_FIELDS: tuple[tuple[str, Any, Any, str, str], ...] = (
        ("department_id", Department, Department.id, "DEPARTMENT_NOT_FOUND", "Department"),
        ("program_id", Program, Program.id, "PROGRAM_NOT_FOUND", "Program"),
        ("section_id", Section, Section.id, "SECTION_NOT_FOUND", "Section"),
        ("course_code", Course, Course.code, "COURSE_CODE_NOT_FOUND", "Course code"),
    )

    @staticmethod
    async def _validate_references(
        session: AsyncSession, fields: dict[str, Any]
    ) -> dict[str, Any]:
        """Normalise and validate tenant-owned references before a write.

        An unknown ``course_code`` used to reach PostgreSQL and fail as an FK
        violation, which the global handler reported as an opaque 500. Checking
        the references here keeps the database constraint intact while telling
        the caller exactly which field is wrong. Blank references are stored as
        NULL because the columns are nullable.
        """
        cleaned = dict(fields)
        for key, model, column, code, label in ExaminationService._REFERENCE_FIELDS:
            value = cleaned.get(key)
            if value is None:
                continue
            value = str(value).strip()
            if not value:
                cleaned[key] = None
                continue
            cleaned[key] = value
            stmt = scope_select(select(column), model).where(column == value)
            if model is Course:
                stmt = stmt.where(Course.deleted_at.is_(None))
            if (await session.execute(stmt)).first() is None:
                raise ExamValidationError(
                    code, f"{label} '{value}' does not exist in this institution."
                )
        return cleaned

    @staticmethod
    async def _get(session: AsyncSession, examination_id: str) -> Examination:
        row = (
            await session.execute(
                scope_select(select(Examination), Examination).where(
                    Examination.id == examination_id
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise ExamNotFoundError("EXAMINATION_NOT_FOUND", "Examination not found")
        return row

    @staticmethod
    async def list(
        session: AsyncSession,
        *,
        status: str | None = None,
        academic_year: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        stmt = scope_select(select(Examination), Examination)
        if status:
            stmt = stmt.where(Examination.status == status)
        if academic_year:
            stmt = stmt.where(Examination.academic_year == academic_year)
        total = (
            await session.execute(
                scope_select(select(func.count()).select_from(Examination), Examination).where(
                    *([Examination.status == status] if status else [])
                    + ([Examination.academic_year == academic_year] if academic_year else [])
                )
            )
        ).scalar_one()
        rows = (
            await session.execute(
                stmt.order_by(Examination.created_at.desc()).limit(limit).offset(offset)
            )
        ).scalars().all()
        return {
            "items": [_examination_out(r) for r in rows],
            "total": int(total),
            "limit": limit,
            "offset": offset,
        }

    @staticmethod
    async def create(
        session: AsyncSession, ctx: AuthContext, *, fields: dict[str, Any]
    ) -> dict[str, Any]:
        fields = await ExaminationService._validate_references(session, fields)
        code = fields.get("code")
        if code:
            dup = (
                await session.execute(
                    scope_select(select(Examination.id), Examination).where(
                        Examination.code == code
                    )
                )
            ).first()
            if dup is not None:
                raise ExamConflictError(
                    "EXAMINATION_CODE_EXISTS", "An examination with this code exists"
                )
        row = Examination(
            institution_id=ctx.institution_id or "",
            name=fields["name"],
            code=code,
            category=fields.get("category", "semester_end"),
            academic_year=fields["academic_year"],
            semester=fields.get("semester"),
            department_id=fields.get("department_id"),
            program_id=fields.get("program_id"),
            section_id=fields.get("section_id"),
            course_code=fields.get("course_code"),
            exam_series_id=fields.get("exam_series_id"),
            exam_session_id=fields.get("exam_session_id"),
            starts_on=fields.get("starts_on"),
            ends_on=fields.get("ends_on"),
            settings_json=fields.get("settings_json") or {},
            created_by=ctx.user_id,
        )
        stamp_instance(row)
        _validate_exam_dates(row.starts_on, row.ends_on)
        session.add(row)
        await session.flush()
        await _audit(
            session,
            institution_id=row.institution_id,
            actor_id=ctx.user_id,
            action="EXAMINATION_CREATED",
            target_id=row.id,
            detail={"category": row.category, "academic_year": row.academic_year},
        )
        await session.commit()
        return _examination_out(row)

    @staticmethod
    async def update(
        session: AsyncSession, ctx: AuthContext, examination_id: str, *, fields: dict[str, Any]
    ) -> dict[str, Any]:
        fields = await ExaminationService._validate_references(session, fields)
        row = await ExaminationService._get(session, examination_id)
        for key, value in fields.items():
            if value is not None:
                setattr(row, key, value)
        _validate_exam_dates(row.starts_on, row.ends_on)
        row.updated_at = _now()
        await session.flush()
        await _audit(
            session,
            institution_id=row.institution_id,
            actor_id=ctx.user_id,
            action="EXAMINATION_UPDATED",
            target_id=row.id,
            detail={"fields": sorted(k for k, v in fields.items() if v is not None)},
        )
        await session.commit()
        return _examination_out(row)

    @staticmethod
    async def archive(
        session: AsyncSession, ctx: AuthContext, examination_id: str
    ) -> dict[str, Any]:
        row = await ExaminationService._get(session, examination_id)
        row.status = "archived"
        row.updated_at = _now()
        await session.flush()
        await _audit(
            session,
            institution_id=row.institution_id,
            actor_id=ctx.user_id,
            action="EXAMINATION_ARCHIVED",
            target_id=row.id,
        )
        await session.commit()
        return _examination_out(row)

    @staticmethod
    async def get(
        session: AsyncSession, examination_id: str
    ) -> dict[str, Any]:
        row = await ExaminationService._get(session, examination_id)
        return _examination_out(row)

    @staticmethod
    async def list_papers(
        session: AsyncSession, examination_id: str, *, lifecycle: str | None = None
    ) -> dict[str, Any]:
        await ExaminationService._get(session, examination_id)
        stmt = apply_lifecycle(
            scope_select(select(ExamPaper), ExamPaper),
            ExamPaper,
            lifecycle,
            active_status=None,
        ).where(ExamPaper.examination_id == examination_id)
        rows = (
            await session.execute(stmt.order_by(ExamPaper.created_at.desc()))
        ).scalars().all()
        return {"items": [_paper_summary(r) for r in rows]}


# ══════════════════════════════════════════════════════════════════════
# Papers
# ══════════════════════════════════════════════════════════════════════


class PaperService:
    @staticmethod
    async def _get(
        session: AsyncSession, paper_id: str, *, include_deleted: bool = False
    ) -> ExamPaper:
        stmt = scope_select(select(ExamPaper), ExamPaper).where(ExamPaper.id == paper_id)
        if not include_deleted:
            stmt = stmt.where(ExamPaper.deleted_at.is_(None))
        row = (await session.execute(stmt)).scalar_one_or_none()
        if row is None:
            raise ExamNotFoundError("PAPER_NOT_FOUND", "Paper not found")
        return row

    @staticmethod
    async def _current_version(
        session: AsyncSession, paper_id: str
    ) -> ExamPaperVersion:
        row = (
            await session.execute(
                scope_select(select(ExamPaperVersion), ExamPaperVersion)
                .where(ExamPaperVersion.paper_id == paper_id, ExamPaperVersion.is_current.is_(True))
                .order_by(ExamPaperVersion.version_no.desc())
            )
        ).scalars().first()
        if row is None:
            raise ExamNotFoundError("PAPER_VERSION_NOT_FOUND", "Paper has no current version")
        return row

    @staticmethod
    async def create(
        session: AsyncSession, ctx: AuthContext, *, fields: dict[str, Any]
    ) -> dict[str, Any]:
        examination = await ExaminationService._get(session, fields["examination_id"])
        template = await TemplateService._get(session, fields["template_id"])
        if template.status != "active":
            raise ExamValidationError("TEMPLATE_ARCHIVED", "The selected template is archived")

        code = await PaperService._allocate_code(session)
        paper = ExamPaper(
            institution_id=ctx.institution_id or "",
            examination_id=examination.id,
            template_id=template.id,
            paper_code=code,
            title=fields["title"],
            subject_name=fields["subject_name"],
            subject_code=fields.get("subject_code"),
            paper_size=fields.get("paper_size", "A4"),
            orientation=fields.get("orientation", "portrait"),
            print_sides=fields.get("print_sides", "single"),
            branding_locked=True,
            status="draft",
            current_version_no=1,
            created_by=ctx.user_id,
        )
        stamp_instance(paper)
        session.add(paper)
        await session.flush()

        version = ExamPaperVersion(
            institution_id=paper.institution_id,
            paper_id=paper.id,
            version_no=1,
            version_label=_version_label(paper.paper_code, 1),
            status="draft",
            is_current=True,
            created_by=ctx.user_id,
        )
        stamp_instance(version)
        session.add(version)
        await session.flush()

        await _audit(
            session,
            institution_id=paper.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_PAPER_CREATED",
            target_id=paper.id,
            detail={"paper_code": paper.paper_code, "examination_id": examination.id},
        )
        await session.commit()
        return _paper_out(paper, version)

    @staticmethod
    async def _allocate_code(session: AsyncSession) -> str:
        """Generate a unique Paper ID, retrying on the (rare) collision."""
        for _ in range(_PAPER_CODE_ATTEMPTS):
            candidate = new_paper_code()
            exists = (
                await session.execute(
                    scope_select(select(ExamPaper.id), ExamPaper).where(
                        ExamPaper.paper_code == candidate
                    )
                )
            ).first()
            if exists is None:
                return candidate
        raise ExamConflictError("PAPER_CODE_COLLISION", "Could not allocate a unique Paper ID")

    @staticmethod
    async def list(
        session: AsyncSession,
        ctx: AuthContext,
        *,
        status: str | None = None,
        lifecycle: str | None = None,
        examination_id: str | None = None,
        faculty_only: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        stmt = apply_lifecycle(
            scope_select(select(ExamPaper), ExamPaper),
            ExamPaper,
            lifecycle,
            active_status=None,
        )
        count_stmt = apply_lifecycle(
            scope_select(select(func.count()).select_from(ExamPaper), ExamPaper),
            ExamPaper,
            lifecycle,
            active_status=None,
        )
        if lifecycle is None and status:
            stmt = stmt.where(ExamPaper.status == status)
            count_stmt = count_stmt.where(ExamPaper.status == status)
        if examination_id:
            stmt = stmt.where(ExamPaper.examination_id == examination_id)
            count_stmt = count_stmt.where(ExamPaper.examination_id == examination_id)
        if faculty_only:
            assigned = scope_select(
                select(ExamPaperAssignment.paper_id), ExamPaperAssignment
            ).where(
                ExamPaperAssignment.faculty_user_id == ctx.user_id,
                ExamPaperAssignment.status != "revoked",
            )
            stmt = stmt.where(ExamPaper.id.in_(assigned))
            count_stmt = count_stmt.where(ExamPaper.id.in_(assigned))
        total = (await session.execute(count_stmt)).scalar_one()
        rows = (
            await session.execute(
                stmt.order_by(ExamPaper.created_at.desc()).limit(limit).offset(offset)
            )
        ).scalars().all()
        return {
            "items": [_paper_summary(r) for r in rows],
            "total": int(total),
            "limit": limit,
            "offset": offset,
        }

    @staticmethod
    async def get(session: AsyncSession, ctx: AuthContext, paper_id: str) -> dict[str, Any]:
        from app.modules.exam_management.permissions import is_branch

        paper = await PaperService._get(session, paper_id)
        await PaperService._assert_access(session, ctx, paper)
        version = await PaperService._current_version(session, paper_id)
        # Once a paper is submitted its content is frozen. Faculty see metadata
        # only; branch users may still read the frozen content for review.
        include_content = is_branch(ctx) or version.status == "draft"
        result = await PaperService._assembled(
            session, paper, version, include_content=include_content
        )
        submission = await PaperService._submission_for_version(session, paper.id, version.id)
        result["submission"] = _submission_out(submission) if submission else None
        # A reopened draft keeps its prior submission as read-only history.
        result["previous_submission"] = None
        result["reopened_from_version_no"] = None
        result["previous_review"] = None
        if version.status == "draft" and version.previous_version_id:
            previous = (
                await session.execute(
                    scope_select(select(ExamPaperVersion), ExamPaperVersion).where(
                        ExamPaperVersion.id == version.previous_version_id,
                        ExamPaperVersion.paper_id == paper.id,
                    )
                )
            ).scalar_one_or_none()
            if previous is not None:
                prior = await PaperService._submission_for_version(
                    session, paper.id, previous.id
                )
                if prior is not None:
                    history = _submission_out(prior)
                    history["version_no"] = previous.version_no
                    result["previous_submission"] = history
                    result["reopened_from_version_no"] = previous.version_no
                prior_review = await ReviewService._review_for_version(
                    session, paper.id, previous.id
                )
                if prior_review is not None:
                    result["previous_review"] = await ReviewService._review_out(
                        session, prior_review, previous.version_no
                    )
        # The review thread for the version being shown (faculty see their own
        # paper only; branch see everything).
        result["review"] = None
        current_review = await ReviewService._review_for_version(session, paper.id, version.id)
        if current_review is not None:
            result["review"] = await ReviewService._review_out(
                session, current_review, version.version_no
            )
        return result

    @staticmethod
    async def _assembled(
        session: AsyncSession,
        paper: ExamPaper,
        version: ExamPaperVersion,
        *,
        include_content: bool = True,
    ) -> dict[str, Any]:
        examination = await ExaminationService._get(session, paper.examination_id)
        # A paper keeps rendering even if its template was later archived or
        # moved to Trash, so its design is still resolvable here.
        template = await TemplateService._get(
            session, paper.template_id, include_deleted=True
        )
        sections: list[ExamPaperSection] = []
        questions = list(
            (
                await session.execute(
                    scope_select(select(ExamPaperQuestion), ExamPaperQuestion)
                    .where(ExamPaperQuestion.paper_version_id == version.id)
                    .order_by(ExamPaperQuestion.question_order)
                )
            ).scalars().all()
        )
        # Sections are always loaded for the authoritative marks calculation;
        # `include_content` only controls whether they are returned to the
        # caller.
        sections = list(
            (
                await session.execute(
                    scope_select(select(ExamPaperSection), ExamPaperSection)
                    .where(ExamPaperSection.paper_version_id == version.id)
                    .order_by(ExamPaperSection.section_order)
                )
            ).scalars().all()
        )
        awards, marks_total = section_marks_map(sections, questions)
        return {
            "paper": _paper_out(paper, version),
            "examination": _examination_out(examination),
            "template": _template_out(template),
            "version": _version_out(version),
            "content_available": include_content,
            "sections": (
                [_section_out(s, marks_total=awards.get(s.id)) for s in sections]
                if include_content
                else []
            ),
            "questions": [_question_out(q) for q in questions] if include_content else [],
            "marks_total": marks_total,
            "question_count": len(questions),
        }

    @staticmethod
    async def _assert_access(
        session: AsyncSession, ctx: AuthContext, paper: ExamPaper
    ) -> None:
        """Faculty may reach only a paper assigned to them; branch reaches all.

        A missing assignment is reported as 404, never 403, so the endpoint
        does not confirm that another faculty member's paper exists.
        """
        from app.modules.exam_management.permissions import is_branch

        if is_branch(ctx):
            return
        now = _now()
        owns = (
            await session.execute(
                scope_select(select(ExamPaperAssignment.id), ExamPaperAssignment).where(
                    ExamPaperAssignment.paper_id == paper.id,
                    ExamPaperAssignment.faculty_user_id == ctx.user_id,
                    ExamPaperAssignment.status != "revoked",
                    or_(
                        ExamPaperAssignment.token_expires_at.is_(None),
                        ExamPaperAssignment.token_expires_at > now,
                    ),
                )
            )
        ).first()
        if owns is None:
            raise ExamNotFoundError("PAPER_NOT_FOUND", "Paper not found")

    @staticmethod
    async def archive(session: AsyncSession, ctx: AuthContext, paper_id: str) -> dict[str, Any]:
        """Archive a paper: hidden from the active list, restorable."""
        paper = await PaperService._get(session, paper_id)
        await PaperService._assert_access(session, ctx, paper)
        if paper.status == "archived":
            return _paper_summary(paper)
        if await _active_selection_for_paper(session, paper.id):
            raise ExamConflictError(
                "PAPER_FINAL_SELECTED",
                "The selected final paper cannot be archived; replace the final selection first",
            )
        paper.status = "archived"
        paper.updated_at = _now()
        await session.flush()
        await _audit(
            session,
            institution_id=paper.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_PAPER_ARCHIVED",
            target_id=paper.id,
        )
        await session.commit()
        return _paper_summary(paper)

    @staticmethod
    async def restore(session: AsyncSession, ctx: AuthContext, paper_id: str) -> dict[str, Any]:
        paper = await PaperService._get(session, paper_id)
        await PaperService._assert_access(session, ctx, paper)
        if paper.status != "archived":
            return _paper_summary(paper)
        version = await PaperService._current_version(session, paper_id)
        paper.status = {
            "draft": "draft",
            "submitted": "submitted",
            "locked": "locked",
        }.get(version.status, "in_progress")
        paper.updated_at = _now()
        await session.flush()
        await _audit(
            session,
            institution_id=paper.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_PAPER_RESTORED",
            target_id=paper.id,
        )
        await session.commit()
        return _paper_summary(paper)

    @staticmethod
    async def _has_submitted_content(session: AsyncSession, paper_id: str) -> bool:
        """True when the paper has a frozen (submitted/locked) version or a submission."""
        locked = (
            await session.execute(
                scope_select(select(ExamPaperVersion.id), ExamPaperVersion).where(
                    ExamPaperVersion.paper_id == paper_id,
                    ExamPaperVersion.status.in_(("submitted", "locked")),
                )
            )
        ).first()
        if locked is not None:
            return True
        submission = (
            await session.execute(
                scope_select(select(ExamPaperSubmission.id), ExamPaperSubmission).where(
                    ExamPaperSubmission.paper_id == paper_id
                )
            )
        ).first()
        return submission is not None

    @staticmethod
    async def trash(
        session: AsyncSession,
        ctx: AuthContext,
        paper_id: str,
        *,
        retention_days: int | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Soft-delete a paper and schedule its permanent removal.

        A paper with frozen (submitted/locked) content is protected: it can only
        be trashed with an explicit ``force`` so an accidental click can never
        discard a submitted examination paper.
        """
        paper = await PaperService._get(session, paper_id)
        await PaperService._assert_access(session, ctx, paper)
        if paper.deleted_at is not None:
            return _paper_summary(paper)
        if await _active_selection_for_paper(session, paper.id):
            raise ExamConflictError(
                "PAPER_FINAL_SELECTED",
                "The selected final paper cannot be moved to Trash; replace the final selection first",
            )
        if not force and await PaperService._has_submitted_content(session, paper.id):
            raise ExamConflictError(
                "PAPER_SUBMITTED_PROTECTED",
                "This paper has submitted content. Confirm to move it to Trash.",
            )
        days = normalise_retention(retention_days)
        now = _now()
        paper.deleted_at = now
        paper.purge_after = now + timedelta(days=days)
        paper.retention_days = days
        paper.deleted_by = ctx.user_id
        paper.updated_at = now
        await session.flush()
        await _audit(
            session,
            institution_id=paper.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_PAPER_TRASHED",
            target_id=paper.id,
            detail={"retention_days": days},
        )
        await session.commit()
        return _paper_summary(paper)

    @staticmethod
    async def restore_from_trash(
        session: AsyncSession, ctx: AuthContext, paper_id: str
    ) -> dict[str, Any]:
        paper = await PaperService._get(session, paper_id, include_deleted=True)
        await PaperService._assert_access(session, ctx, paper)
        if paper.deleted_at is None:
            return _paper_summary(paper)
        paper.deleted_at = None
        paper.purge_after = None
        paper.retention_days = None
        paper.deleted_by = None
        paper.updated_at = _now()
        await session.flush()
        await _audit(
            session,
            institution_id=paper.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_PAPER_TRASH_RESTORED",
            target_id=paper.id,
        )
        await session.commit()
        return _paper_summary(paper)

    @staticmethod
    async def purge_expired(session: AsyncSession, *, now: datetime | None = None) -> int:
        """Permanently remove trashed papers past retention.

        A paper that still has frozen (submitted/locked) content or a submission
        record is protected and skipped, preserving audit history. Everything
        else cascades through the paper's versions, sections, questions,
        assignments, reviews and PDFs.
        """
        moment = now or _now()
        rows = (
            await session.execute(
                scope_select(select(ExamPaper), ExamPaper).where(
                    ExamPaper.deleted_at.is_not(None),
                    ExamPaper.purge_after.is_not(None),
                    ExamPaper.purge_after <= moment,
                )
            )
        ).scalars().all()
        removed = 0
        for row in rows:
            if await _active_selection_for_paper(session, row.id):
                continue
            if await PaperService._has_submitted_content(session, row.id):
                continue
            await session.delete(row)
            removed += 1
        if removed:
            await session.commit()
        return removed

    @staticmethod
    async def update(
        session: AsyncSession,
        ctx: AuthContext,
        paper_id: str,
        *,
        fields: dict[str, Any],
        expected_updated_at: str | None = None,
    ) -> dict[str, Any]:
        from app.modules.exam_management.permissions import is_branch

        paper = await PaperService._get(session, paper_id)
        await PaperService._assert_access(session, ctx, paper)
        if paper.status not in ("draft", "assigned", "in_progress"):
            raise ExamConflictError("PAPER_NOT_EDITABLE", "Only a draft paper can be edited")
        if expected_updated_at and not _timestamps_match(paper.updated_at, expected_updated_at):
            raise ExamConflictError("STALE_PAPER", "Paper was modified by someone else")
        # Page format and the official template are branch-owned; faculty may
        # not change them. The template is resolved here so a caller cannot
        # point a paper at an archived or unknown design.
        format_fields = {"paper_size", "orientation", "print_sides", "template_id"}
        if not is_branch(ctx) and format_fields & set(fields):
            raise ExamForbiddenError(
                "LAYOUT_LOCKED", "Faculty cannot change the paper layout or template"
            )
        if fields.get("template_id"):
            template = await TemplateService._get(session, fields["template_id"])
            if template.status != "active":
                raise ExamValidationError(
                    "TEMPLATE_ARCHIVED", "The selected template is archived"
                )
        for key, value in fields.items():
            if value is not None:
                setattr(paper, key, value)
        paper.updated_at = _now()
        await session.flush()
        await _audit(
            session,
            institution_id=paper.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_PAPER_UPDATED",
            target_id=paper.id,
            detail={"fields": sorted(k for k, v in fields.items() if v is not None)},
        )
        await session.commit()
        version = await PaperService._current_version(session, paper_id)
        return _paper_out(paper, version)

    @staticmethod
    async def save_draft(
        session: AsyncSession, ctx: AuthContext, paper_id: str, payload: Any
    ) -> dict[str, Any]:
        paper = await PaperService._get(session, paper_id)
        await PaperService._assert_access(session, ctx, paper)
        version = await PaperService._current_version(session, paper_id)
        if version.status != "draft":
            raise ExamConflictError(
                "VERSION_NOT_EDITABLE", "A submitted or locked version cannot be edited"
            )
        if payload.expected_content_hash and version.content_hash:
            if payload.expected_content_hash != version.content_hash:
                raise ExamConflictError(
                    "STALE_DRAFT",
                    "The draft changed since it was loaded; reload before saving",
                )

        # Semantic question kinds are additive: content from before the registry
        # (no `_ia.kind`) is accepted, but an explicit unknown kind is refused
        # rather than stored where no renderer could show it correctly.
        for index, question_in in enumerate(payload.questions):
            unknown = validate_content_kind(question_in.content_json)
            if unknown is not None:
                raise ExamUnprocessableError(
                    "UNKNOWN_QUESTION_KIND",
                    f"Question {index + 1} uses unknown question kind {unknown!r}",
                )

        examination = await ExaminationService._get(session, paper.examination_id)
        max_marks = None
        if isinstance(examination.settings_json, dict):
            raw = examination.settings_json.get("max_marks")
            if isinstance(raw, (int, float)):
                max_marks = int(raw)

        # Replace the version's authoring content atomically.
        await session.execute(
            delete(ExamPaperQuestion).where(
                ExamPaperQuestion.paper_version_id == version.id
            )
        )
        await session.execute(
            delete(ExamPaperSection).where(ExamPaperSection.paper_version_id == version.id)
        )
        await session.flush()

        ref_to_section: dict[str, str] = {}
        created_sections: list[tuple[Any, ExamPaperSection]] = []
        section_rows: list[ExamPaperSection] = []
        for idx, section in enumerate(payload.sections):
            row = ExamPaperSection(
                institution_id=paper.institution_id,
                paper_version_id=version.id,
                section_order=section.section_order if section.section_order else idx,
                title=section.title,
                instructions=section.instructions,
                marks_total=section.marks_total,
                metadata_json=section.metadata_json or {},
            )
            stamp_instance(row)
            session.add(row)
            created_sections.append((section, row))
            section_rows.append(row)
        await session.flush()
        for section_in, row in created_sections:
            if section_in.ref:
                ref_to_section[section_in.ref] = row.id
        for section_in, row in created_sections:
            if section_in.parent_ref and section_in.parent_ref in ref_to_section:
                row.parent_section_id = ref_to_section[section_in.parent_ref]
        await session.flush()

        created_questions: list[ExamPaperQuestion] = []
        running_number: dict[str | None, int] = {}
        for idx, q in enumerate(payload.questions):
            section_id = ref_to_section.get(q.section_ref) if q.section_ref else None
            if q.section_ref and section_id is None:
                raise ExamValidationError(
                    "UNKNOWN_SECTION_REF", f"Unknown section ref {q.section_ref!r}"
                )
            running_number[section_id] = running_number.get(section_id, 0) + 1
            number = q.question_number or str(running_number[section_id])
            row = ExamPaperQuestion(
                institution_id=paper.institution_id,
                paper_version_id=version.id,
                section_id=section_id,
                question_order=q.question_order if q.question_order else idx,
                question_number=number,
                question_type=q.question_type,
                content_json=q.content_json,
                prompt_text=q.prompt_text,
                options_json=q.options_json,
                answer_json=q.answer_json,
                marks=q.marks,
                difficulty=q.difficulty,
                choice_group=q.choice_group,
                choice_label=q.choice_label,
                syllabus_unit_id=q.syllabus_unit_id,
                course_outcome_id=q.course_outcome_id,
            )
            stamp_instance(row)
            session.add(row)
            created_questions.append(row)
        await session.flush()

        # Authoritative marks: recompute each section's award from its stored
        # questions and attempt policy, then set section.marks_total. The
        # server never trusts the client's marks maths.
        awards, total_marks = section_marks_map(
            section_rows, created_questions, strict=True
        )
        for row in section_rows:
            row.marks_total = awards.get(row.id, 0)
        if max_marks is not None and total_marks > max_marks:
            raise ExamValidationError(
                "MARKS_EXCEEDED",
                f"Total marks {total_marks} exceed the examination maximum of {max_marks}",
            )

        snapshot = _content_snapshot(section_rows, created_questions)
        version.content_hash = canonical_hash(snapshot)
        version.change_summary = payload.change_summary
        version.updated_at = _now()
        if paper.status == "draft":
            paper.status = "in_progress"
            paper.updated_at = _now()
        await session.flush()
        await _audit(
            session,
            institution_id=paper.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_PAPER_DRAFT_SAVED",
            target_id=paper.id,
            detail={
                "version_no": version.version_no,
                "sections": len(created_sections),
                "questions": len(created_questions),
                "marks_total": total_marks,
            },
        )
        await session.commit()
        return {
            "paper_id": paper.id,
            "paper_code": paper.paper_code,
            "version_no": version.version_no,
            "content_hash": version.content_hash,
            "marks_total": total_marks,
            "sections": len(created_sections),
            "questions": len(created_questions),
        }

    @staticmethod
    async def preview(session: AsyncSession, ctx: AuthContext, paper_id: str) -> dict[str, Any]:
        return await PaperService.get(session, ctx, paper_id)

    @staticmethod
    async def versions(
        session: AsyncSession, ctx: AuthContext, paper_id: str
    ) -> dict[str, Any]:
        paper = await PaperService._get(session, paper_id)
        await PaperService._assert_access(session, ctx, paper)
        rows = (
            await session.execute(
                scope_select(select(ExamPaperVersion), ExamPaperVersion)
                .where(ExamPaperVersion.paper_id == paper_id)
                .order_by(ExamPaperVersion.version_no.desc())
            )
        ).scalars().all()
        return {"paper_id": paper_id, "items": [_version_out(v) for v in rows]}

    @staticmethod
    async def version_detail(
        session: AsyncSession, ctx: AuthContext, paper_id: str, version_id: str
    ) -> dict[str, Any]:
        paper = await PaperService._get(session, paper_id)
        await PaperService._assert_access(session, ctx, paper)
        version = (
            await session.execute(
                scope_select(select(ExamPaperVersion), ExamPaperVersion).where(
                    ExamPaperVersion.id == version_id,
                    ExamPaperVersion.paper_id == paper_id,
                )
            )
        ).scalar_one_or_none()
        if version is None:
            raise ExamNotFoundError("PAPER_VERSION_NOT_FOUND", "Version not found")
        from app.modules.exam_management.permissions import is_branch

        include_content = is_branch(ctx) or version.status == "draft"
        out = await PaperService._assembled(
            session, paper, version, include_content=include_content
        )
        submission = await PaperService._submission_for_version(
            session, paper.id, version.id
        )
        out["submission"] = _submission_out(submission) if submission else None
        review = await ReviewService._review_for_version(session, paper.id, version.id)
        out["review"] = (
            await ReviewService._review_out(session, review, version.version_no)
            if review is not None
            else None
        )
        out["previous_review"] = None
        return out

    @staticmethod
    async def _submission_for_version(
        session: AsyncSession, paper_id: str, version_id: str
    ) -> ExamPaperSubmission | None:
        return (
            await session.execute(
                scope_select(select(ExamPaperSubmission), ExamPaperSubmission).where(
                    ExamPaperSubmission.paper_id == paper_id,
                    ExamPaperSubmission.version_id == version_id,
                )
            )
        ).scalars().first()

    @staticmethod
    async def submission(
        session: AsyncSession, ctx: AuthContext, paper_id: str
    ) -> dict[str, Any]:
        """Submission metadata only — never the frozen question content."""

        paper = await PaperService._get(session, paper_id)
        await PaperService._assert_access(session, ctx, paper)
        version = await PaperService._current_version(session, paper_id)
        row = await PaperService._submission_for_version(session, paper.id, version.id)
        return {
            "paper_id": paper.id,
            "paper_code": paper.paper_code,
            "submitted": row is not None,
            "submission": _submission_out(row) if row else None,
        }

    # ── submission / locking foundations (no route in this phase) ─────

    @staticmethod
    async def submit(session: AsyncSession, ctx: AuthContext, paper_id: str) -> dict[str, Any]:
        """Finalize the current draft: one atomic, server-validated submit.

        The operation is idempotent (a second call for the same version is
        rejected), takes a row lock on the paper so concurrent submits cannot
        both pass the draft check, recomputes section and paper totals from the
        stored questions rather than trusting any client value, and freezes the
        version. Faculty content is served as metadata only afterwards.
        """
        from app.modules.exam_management.permissions import is_branch

        paper = await PaperService._get(session, paper_id)
        await PaperService._assert_access(session, ctx, paper)
        if not is_branch(ctx):
            assignment = await PaperService._active_assignment(session, ctx, paper.id)
            if assignment is None:
                raise ExamForbiddenError(
                    "ASSIGNMENT_INVALID",
                    "Your assignment for this paper is no longer valid",
                )

        # Serialise concurrent submissions on this paper. SQLite ignores the
        # lock (tests); PostgreSQL takes it, so the second writer re-reads the
        # committed locked version and is rejected.
        await session.execute(
            scope_select(select(ExamPaper.id), ExamPaper)
            .where(ExamPaper.id == paper.id)
            .with_for_update()
        )
        version = await PaperService._current_version(session, paper_id)
        if version.status != "draft" or paper.status in ("locked", "archived"):
            raise ExamConflictError(
                "PAPER_ALREADY_SUBMITTED", "This paper has already been submitted"
            )
        if await PaperService._submission_for_version(session, paper.id, version.id):
            raise ExamConflictError(
                "PAPER_ALREADY_SUBMITTED", "This paper has already been submitted"
            )

        questions = list(
            (
                await session.execute(
                    scope_select(select(ExamPaperQuestion), ExamPaperQuestion).where(
                        ExamPaperQuestion.paper_version_id == version.id
                    )
                )
            ).scalars().all()
        )
        if not questions:
            raise ExamValidationError("EMPTY_PAPER", "A paper with no questions cannot be submitted")
        parent_refs = _parent_refs(questions)
        for question in questions:
            if int(question.marks or 0) < 0:
                raise ExamValidationError(
                    "INVALID_MARKS", "Question marks cannot be negative"
                )
            # An option-bearing question may carry its content in the options
            # (the editor seeds True/False and MCQ presets without a statement
            # prompt), so a question with real options is not "empty". Blank
            # placeholder options do not count.
            options = getattr(question, "options_json", None)
            has_options = isinstance(options, list) and any(
                isinstance(option, dict)
                and str(option.get("text") or "").strip()
                for option in options
            )
            if (
                not question_text(question)
                and not has_options
                and _question_ref(question) not in parent_refs
            ):
                label = question.question_number or "?"
                raise ExamValidationError(
                    "QUESTION_CONTENT_REQUIRED",
                    f"Question {label} has no content",
                )

        examination = await ExaminationService._get(session, paper.examination_id)
        max_marks = None
        if isinstance(examination.settings_json, dict):
            raw = examination.settings_json.get("max_marks")
            if isinstance(raw, (int, float)):
                max_marks = int(raw)

        sections = list(
            (
                await session.execute(
                    scope_select(select(ExamPaperSection), ExamPaperSection).where(
                        ExamPaperSection.paper_version_id == version.id
                    )
                )
            ).scalars().all()
        )
        # Submission uses the same authoritative marks engine as save/read,
        # including attempt policies and children roll-up.
        awards, total_marks = section_marks_map(sections, questions, strict=True)
        for section in sections:
            section.marks_total = awards.get(section.id, 0)

        if max_marks is not None and total_marks != max_marks:
            raise ExamValidationError(
                "MARKS_MISMATCH",
                f"Paper total {total_marks} does not equal the examination maximum of {max_marks}",
            )

        now = _now()
        snapshot = _content_snapshot(sections, questions)
        content_hash = canonical_hash(snapshot)
        version.status = "locked"
        version.submitted_at = now
        version.locked_at = now
        version.content_snapshot = snapshot
        version.content_hash = content_hash
        paper.status = "locked"
        paper.current_version_no = version.version_no
        paper.updated_at = now

        assignment = await PaperService._active_assignment(session, ctx, paper.id)
        submission = ExamPaperSubmission(
            institution_id=paper.institution_id,
            paper_id=paper.id,
            version_id=version.id,
            assignment_id=assignment.id if assignment else None,
            submitted_by=ctx.user_id,
            submission_status="submitted",
            content_hash=content_hash,
            content_snapshot=snapshot,
            submitted_at=now,
        )
        stamp_instance(submission)
        session.add(submission)
        if assignment is not None:
            assignment.status = "completed"
            assignment.updated_at = now
        await session.flush()
        await _audit(
            session,
            institution_id=paper.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_PAPER_SUBMITTED",
            target_id=paper.id,
            detail={
                "version_no": version.version_no,
                "questions": len(questions),
                "marks_total": total_marks,
            },
        )
        await session.commit()
        out = _submission_out(submission)
        out.update(
            {
                "paper_code": paper.paper_code,
                "version_no": version.version_no,
                "marks_total": total_marks,
                "question_count": len(questions),
                "status": version.status,
            }
        )
        return out

    @staticmethod
    async def _active_assignment(
        session: AsyncSession, ctx: AuthContext, paper_id: str
    ) -> ExamPaperAssignment | None:
        """The caller's active (non-revoked, non-expired) assignment, if any."""

        now = _now()
        return (
            await session.execute(
                scope_select(select(ExamPaperAssignment), ExamPaperAssignment).where(
                    ExamPaperAssignment.paper_id == paper_id,
                    ExamPaperAssignment.faculty_user_id == ctx.user_id,
                    ExamPaperAssignment.status != "revoked",
                    or_(
                        ExamPaperAssignment.token_expires_at.is_(None),
                        ExamPaperAssignment.token_expires_at > now,
                    ),
                )
            )
        ).scalars().first()


    @staticmethod
    async def reopen(
        session: AsyncSession,
        ctx: AuthContext,
        paper_id: str,
    ) -> dict[str, Any]:
        """Open a new editable draft from the submitted (locked) version.

        Requires a Firebase ``auth_time`` within the last five minutes, verified
        independently here from the token context — never a client flag. The
        submitted version and its submission record are left untouched; the new
        draft only becomes the current version for editing.
        """
        from app.modules.exam_management.permissions import is_branch

        assert_recent_auth(ctx)
        paper = await PaperService._get(session, paper_id)
        await PaperService._assert_access(session, ctx, paper)
        if not is_branch(ctx):
            assignment = await PaperService._active_assignment(session, ctx, paper.id)
            if assignment is None:
                raise ExamForbiddenError(
                    "ASSIGNMENT_INVALID",
                    "Your assignment for this paper is no longer valid",
                )

        # Serialise concurrent reopen requests on this paper.
        await session.execute(
            scope_select(select(ExamPaper.id), ExamPaper)
            .where(ExamPaper.id == paper.id)
            .with_for_update()
        )

        previous = await PaperService._current_version(session, paper_id)
        if previous.status == "draft":
            raise ExamConflictError(
                "PAPER_ALREADY_DRAFT",
                "This paper already has an editable draft; open it instead",
            )
        if paper.status != "locked" or previous.status != "locked":
            raise ExamConflictError("PAPER_NOT_LOCKED", "Only a submitted paper can be reopened")
        submission = await PaperService._submission_for_version(
            session, paper.id, previous.id
        )
        if submission is None:
            raise ExamConflictError(
                "SUBMISSION_NOT_FOUND", "There is no submitted version to reopen"
            )

        previous.is_current = False
        new_no = (paper.current_version_no or previous.version_no) + 1
        new_version = ExamPaperVersion(
            institution_id=paper.institution_id,
            paper_id=paper.id,
            previous_version_id=previous.id,
            version_no=new_no,
            version_label=_version_label(paper.paper_code, new_no),
            status="draft",
            is_current=True,
            created_by=ctx.user_id,
        )
        stamp_instance(new_version)
        session.add(new_version)
        await session.flush()

        # Copy the previous authoring content into the new draft, preserving the
        # subsection hierarchy. The previous rows are never modified.
        sections = (
            await session.execute(
                scope_select(select(ExamPaperSection), ExamPaperSection).where(
                    ExamPaperSection.paper_version_id == previous.id
                )
            )
        ).scalars().all()
        section_map: dict[str, str] = {}
        parents: list[tuple[ExamPaperSection, str | None]] = []
        for section in sections:
            clone = ExamPaperSection(
                institution_id=paper.institution_id,
                paper_version_id=new_version.id,
                section_order=section.section_order,
                title=section.title,
                instructions=section.instructions,
                marks_total=section.marks_total,
                metadata_json=section.metadata_json or {},
            )
            stamp_instance(clone)
            session.add(clone)
            await session.flush()
            section_map[section.id] = clone.id
            parents.append((clone, section.parent_section_id))
        for clone, parent_id in parents:
            if parent_id and parent_id in section_map:
                clone.parent_section_id = section_map[parent_id]
        await session.flush()

        questions = (
            await session.execute(
                scope_select(select(ExamPaperQuestion), ExamPaperQuestion).where(
                    ExamPaperQuestion.paper_version_id == previous.id
                )
            )
        ).scalars().all()
        for question in questions:
            clone = ExamPaperQuestion(
                institution_id=paper.institution_id,
                paper_version_id=new_version.id,
                section_id=section_map.get(question.section_id) if question.section_id else None,
                question_order=question.question_order,
                question_number=question.question_number,
                question_type=question.question_type,
                content_json=question.content_json,
                prompt_text=question.prompt_text,
                options_json=question.options_json,
                answer_json=question.answer_json,
                marks=question.marks,
                difficulty=question.difficulty,
                choice_group=question.choice_group,
                choice_label=question.choice_label,
                syllabus_unit_id=question.syllabus_unit_id,
                course_outcome_id=question.course_outcome_id,
            )
            stamp_instance(clone)
            session.add(clone)

        paper.status = "in_progress"
        paper.current_version_no = new_no
        paper.updated_at = _now()
        await session.flush()
        await _audit(
            session,
            institution_id=paper.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_PAPER_REOPENED",
            target_id=paper.id,
            detail={
                "new_version_no": new_no,
                "previous_version_no": previous.version_no,
                "submission_id": submission.id,
            },
        )
        await session.commit()
        out = _paper_out(paper, new_version)
        out["reopened_from_version_no"] = previous.version_no
        out["previous_submission"] = _submission_out(submission)
        return out


# ══════════════════════════════════════════════════════════════════════
# Review
# ══════════════════════════════════════════════════════════════════════

_REVIEW_ACTIONS = {
    "in_review": "EXAM_PAPER_REVIEW_STARTED",
    "reviewed": "EXAM_PAPER_REVIEW_COMPLETED",
    "changes_requested": "EXAM_PAPER_RETURNED_FOR_CORRECTION",
}


class ReviewService:
    """Exam-branch review threads for submitted paper versions.

    Review state is stored apart from the immutable submission snapshot. The
    service only reads version content to validate an optional anchor; it never
    writes sections, questions, versions or submissions.
    """

    @staticmethod
    def _assert_branch(ctx: AuthContext) -> None:
        from app.modules.exam_management.permissions import is_branch

        if not is_branch(ctx):
            raise ExamForbiddenError(
                "REVIEW_FORBIDDEN", "Only the examination branch can review papers"
            )

    @staticmethod
    async def _version(
        session: AsyncSession, paper_id: str, version_id: str
    ) -> ExamPaperVersion:
        row = (
            await session.execute(
                scope_select(select(ExamPaperVersion), ExamPaperVersion).where(
                    ExamPaperVersion.id == version_id,
                    ExamPaperVersion.paper_id == paper_id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise ExamNotFoundError("PAPER_VERSION_NOT_FOUND", "Version not found")
        return row

    @staticmethod
    async def _review_for_version(
        session: AsyncSession, paper_id: str, version_id: str
    ) -> ExamPaperReview | None:
        return (
            await session.execute(
                scope_select(select(ExamPaperReview), ExamPaperReview).where(
                    ExamPaperReview.paper_id == paper_id,
                    ExamPaperReview.version_id == version_id,
                )
            )
        ).scalars().first()

    @staticmethod
    async def _comments(
        session: AsyncSession, review_id: str
    ) -> list[ExamPaperReviewComment]:
        return list(
            (
                await session.execute(
                    scope_select(
                        select(ExamPaperReviewComment), ExamPaperReviewComment
                    )
                    .where(ExamPaperReviewComment.review_id == review_id)
                    .order_by(ExamPaperReviewComment.created_at)
                )
            ).scalars().all()
        )

    @staticmethod
    async def _review_out(
        session: AsyncSession, review: ExamPaperReview, version_no: int
    ) -> dict[str, Any]:
        comments = await ReviewService._comments(session, review.id)
        return {
            "id": review.id,
            "paper_id": review.paper_id,
            "version_id": review.version_id,
            "version_no": version_no,
            "status": review.status,
            "overall_comment": review.overall_comment,
            "reviewed_by": review.reviewed_by,
            "reviewed_at": review.reviewed_at.isoformat() if review.reviewed_at else None,
            "returned_at": review.returned_at.isoformat() if review.returned_at else None,
            "created_at": review.created_at.isoformat() if review.created_at else None,
            "updated_at": review.updated_at.isoformat() if review.updated_at else None,
            "comments": [
                {
                    "id": comment.id,
                    "review_id": comment.review_id,
                    "author_id": comment.author_id,
                    "section_id": comment.section_id,
                    "question_id": comment.question_id,
                    "body": comment.body,
                    "created_at": comment.created_at.isoformat()
                    if comment.created_at
                    else None,
                }
                for comment in comments
            ],
        }

    @staticmethod
    async def _assert_reviewable(
        session: AsyncSession, paper_id: str, version: ExamPaperVersion
    ) -> ExamPaperSubmission:
        if version.status == "draft":
            raise ExamConflictError(
                "VERSION_NOT_SUBMITTED", "Only a submitted version can be reviewed"
            )
        submission = await PaperService._submission_for_version(
            session, paper_id, version.id
        )
        if submission is None:
            raise ExamNotFoundError(
                "SUBMISSION_NOT_FOUND", "There is no submission for this version"
            )
        return submission

    @staticmethod
    async def _validate_anchor(
        session: AsyncSession,
        version_id: str,
        section_id: str | None,
        question_id: str | None,
    ) -> None:
        if section_id:
            found = (
                await session.execute(
                    scope_select(select(ExamPaperSection.id), ExamPaperSection).where(
                        ExamPaperSection.id == section_id,
                        ExamPaperSection.paper_version_id == version_id,
                    )
                )
            ).first()
            if found is None:
                raise ExamValidationError(
                    "REVIEW_ANCHOR_INVALID", "The section does not belong to this version"
                )
        if question_id:
            found = (
                await session.execute(
                    scope_select(select(ExamPaperQuestion.id), ExamPaperQuestion).where(
                        ExamPaperQuestion.id == question_id,
                        ExamPaperQuestion.paper_version_id == version_id,
                    )
                )
            ).first()
            if found is None:
                raise ExamValidationError(
                    "REVIEW_ANCHOR_INVALID", "The question does not belong to this version"
                )

    @staticmethod
    async def list_reviews(
        session: AsyncSession, ctx: AuthContext, paper_id: str
    ) -> dict[str, Any]:
        paper = await PaperService._get(session, paper_id)
        await PaperService._assert_access(session, ctx, paper)

        versions = list(
            (
                await session.execute(
                    scope_select(select(ExamPaperVersion), ExamPaperVersion)
                    .where(ExamPaperVersion.paper_id == paper_id)
                    .order_by(ExamPaperVersion.version_no.desc())
                )
            ).scalars().all()
        )
        reviews = list(
            (
                await session.execute(
                    scope_select(select(ExamPaperReview), ExamPaperReview).where(
                        ExamPaperReview.paper_id == paper_id
                    )
                )
            ).scalars().all()
        )
        by_version = {review.version_id: review for review in reviews}

        items: list[dict[str, Any]] = []
        for version in versions:
            review = by_version.get(version.id)
            if review is not None:
                review_out = await ReviewService._review_out(
                    session, review, version.version_no
                )
                review_status = review.status
            else:
                review_out = None
                review_status = "pending" if version.status != "draft" else None
            items.append(
                {
                    "paper_id": paper_id,
                    "version_id": version.id,
                    "version_no": version.version_no,
                    "version_status": version.status,
                    "is_current": bool(version.is_current),
                    "submitted_at": version.submitted_at.isoformat()
                    if version.submitted_at
                    else None,
                    "created_at": version.created_at.isoformat()
                    if version.created_at
                    else None,
                    "review_status": review_status,
                    "review": review_out,
                }
            )
        return {"paper_id": paper_id, "items": items}

    @staticmethod
    async def add_comment(
        session: AsyncSession,
        ctx: AuthContext,
        paper_id: str,
        version_id: str,
        *,
        body: str,
        section_id: str | None = None,
        question_id: str | None = None,
    ) -> dict[str, Any]:
        ReviewService._assert_branch(ctx)
        text = (body or "").strip()
        if not text:
            raise ExamValidationError("REVIEW_COMMENT_REQUIRED", "Comment cannot be empty")

        paper = await PaperService._get(session, paper_id)
        version = await ReviewService._version(session, paper_id, version_id)
        await ReviewService._assert_reviewable(session, paper_id, version)
        await ReviewService._validate_anchor(session, version_id, section_id, question_id)

        review = await ReviewService._review_for_version(session, paper_id, version_id)
        if review is None:
            review = ExamPaperReview(
                institution_id=paper.institution_id,
                paper_id=paper_id,
                version_id=version_id,
                status="in_review",
            )
            stamp_instance(review)
            session.add(review)
            await session.flush()
        elif review.status == "pending":
            review.status = "in_review"

        comment = ExamPaperReviewComment(
            institution_id=paper.institution_id,
            review_id=review.id,
            section_id=section_id,
            question_id=question_id,
            author_id=ctx.user_id,
            body=text,
        )
        session.add(comment)
        review.updated_at = _now()
        await session.flush()
        await _audit(
            session,
            institution_id=paper.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_PAPER_REVIEW_COMMENT_ADDED",
            target_id=paper.id,
            detail={
                "version_no": version.version_no,
                "has_section": bool(section_id),
                "has_question": bool(question_id),
            },
        )
        await session.commit()
        return await ReviewService._review_out(session, review, version.version_no)

    @staticmethod
    async def set_status(
        session: AsyncSession,
        ctx: AuthContext,
        paper_id: str,
        version_id: str,
        *,
        status: str,
        overall_comment: str | None = None,
    ) -> dict[str, Any]:
        ReviewService._assert_branch(ctx)
        if status not in _REVIEW_ACTIONS:
            raise ExamValidationError(
                "INVALID_REVIEW_STATUS", "Unsupported review status"
            )
        comment = (overall_comment or "").strip()
        if status == "changes_requested" and not comment:
            raise ExamValidationError(
                "REVIEW_COMMENT_REQUIRED",
                "Explain what the faculty must correct before returning the paper",
            )

        paper = await PaperService._get(session, paper_id)
        version = await ReviewService._version(session, paper_id, version_id)
        await ReviewService._assert_reviewable(session, paper_id, version)

        review = await ReviewService._review_for_version(session, paper_id, version_id)
        if review is None:
            review = ExamPaperReview(
                institution_id=paper.institution_id,
                paper_id=paper_id,
                version_id=version_id,
                status="pending",
            )
            stamp_instance(review)
            session.add(review)
            await session.flush()

        now = _now()
        review.status = status
        if overall_comment is not None:
            review.overall_comment = comment or None
        review.updated_at = now
        if status == "reviewed":
            review.reviewed_by = ctx.user_id
            review.reviewed_at = now
        if status == "changes_requested":
            review.reviewed_by = ctx.user_id
            review.returned_at = now
        await session.flush()
        await _audit(
            session,
            institution_id=paper.institution_id,
            actor_id=ctx.user_id,
            action=_REVIEW_ACTIONS[status],
            target_id=paper.id,
            detail={"version_no": version.version_no, "status": status},
        )
        await session.commit()
        return await ReviewService._review_out(session, review, version.version_no)

    @staticmethod
    async def workspace(
        session: AsyncSession,
        ctx: AuthContext,
        *,
        examination_id: str | None = None,
        academic_year: str | None = None,
        department_id: str | None = None,
        subject: str | None = None,
        faculty_user_id: str | None = None,
        paper_status: str | None = None,
        submission_status: str | None = None,
        review_status: str | None = None,
    ) -> dict[str, Any]:
        """Branch dashboard data: summary counts plus one row per paper."""

        ReviewService._assert_branch(ctx)
        from app.models.user import User

        papers = list(
            (
                await session.execute(
                    scope_select(select(ExamPaper), ExamPaper)
                    .where(ExamPaper.deleted_at.is_(None))
                    .order_by(ExamPaper.updated_at.desc())
                )
            ).scalars().all()
        )
        examinations = {
            exam.id: exam
            for exam in (
                await session.execute(scope_select(select(Examination), Examination))
            ).scalars().all()
        }
        from app.models.department import Department

        department_ids = {
            exam.department_id for exam in examinations.values() if exam.department_id
        }
        department_names: dict[str, str] = {}
        if department_ids:
            departments = (
                await session.execute(
                    select(Department).where(Department.id.in_(department_ids))
                )
            ).scalars().all()
            department_names = {department.id: department.name for department in departments}
        assignments = list(
            (
                await session.execute(scope_select(select(ExamPaperAssignment), ExamPaperAssignment))
            ).scalars().all()
        )
        versions = list(
            (
                await session.execute(scope_select(select(ExamPaperVersion), ExamPaperVersion))
            ).scalars().all()
        )
        submissions = list(
            (
                await session.execute(scope_select(select(ExamPaperSubmission), ExamPaperSubmission))
            ).scalars().all()
        )
        reviews = list(
            (
                await session.execute(scope_select(select(ExamPaperReview), ExamPaperReview))
            ).scalars().all()
        )

        versions_by_id = {version.id: version for version in versions}
        versions_by_paper: dict[str, list[ExamPaperVersion]] = {}
        for version in versions:
            versions_by_paper.setdefault(version.paper_id, []).append(version)
        current_by_paper = {
            paper_id: next((v for v in items if v.is_current), None)
            for paper_id, items in versions_by_paper.items()
        }
        review_by_version = {review.version_id: review for review in reviews}

        latest_submission: dict[str, ExamPaperSubmission] = {}
        for submission in submissions:
            version = versions_by_id.get(submission.version_id)
            if version is None:
                continue
            current = latest_submission.get(submission.paper_id)
            if current is None:
                latest_submission[submission.paper_id] = submission
                continue
            current_version = versions_by_id.get(current.version_id)
            if current_version is None or version.version_no > current_version.version_no:
                latest_submission[submission.paper_id] = submission

        active_assignment: dict[str, ExamPaperAssignment] = {}
        for assignment in assignments:
            if assignment.status == "revoked":
                continue
            current = active_assignment.get(assignment.paper_id)
            if current is None or (assignment.created_at or _now()) > (
                current.created_at or _now()
            ):
                active_assignment[assignment.paper_id] = assignment

        faculty_ids = {
            assignment.faculty_user_id for assignment in active_assignment.values()
        }
        faculty_names: dict[str, str] = {}
        if faculty_ids:
            users = (
                await session.execute(select(User).where(User.id.in_(faculty_ids)))
            ).scalars().all()
            for user in users:
                faculty_names[user.id] = user.name or user.email

        rows: list[dict[str, Any]] = []
        for paper in papers:
            exam = examinations.get(paper.examination_id)
            assignment = active_assignment.get(paper.id)
            submission = latest_submission.get(paper.id)
            submitted_version = (
                versions_by_id.get(submission.version_id) if submission else None
            )
            review = (
                review_by_version.get(submission.version_id) if submission else None
            )
            current_version = current_by_paper.get(paper.id)
            reopened = bool(
                current_version
                and current_version.status == "draft"
                and current_version.previous_version_id
            )
            row = {
                "paper_id": paper.id,
                "paper_code": paper.paper_code,
                "title": paper.title,
                "subject_name": paper.subject_name,
                "subject_code": paper.subject_code,
                "examination_id": paper.examination_id,
                "examination_name": exam.name if exam else None,
                "academic_year": exam.academic_year if exam else None,
                "department_id": exam.department_id if exam else None,
                "department_name": (
                    department_names.get(exam.department_id)
                    if exam and exam.department_id
                    else None
                ),
                "category": exam.category if exam else None,
                "paper_status": paper.status,
                "current_version_no": paper.current_version_no,
                "current_version_status": current_version.status
                if current_version
                else None,
                "assignment_id": assignment.id if assignment else None,
                "assignment_status": assignment.status if assignment else None,
                "faculty_user_id": assignment.faculty_user_id if assignment else None,
                "faculty_name": faculty_names.get(assignment.faculty_user_id)
                if assignment
                else None,
                "submitted": submission is not None,
                "submitted_version_no": submitted_version.version_no
                if submitted_version
                else None,
                "submitted_at": submission.submitted_at.isoformat()
                if submission and submission.submitted_at
                else None,
                "submission_status": "submitted" if submission else "pending",
                "review_status": review.status
                if review
                else ("pending" if submission else None),
                "review_version_no": submitted_version.version_no
                if submitted_version
                else None,
                "reviewed_at": review.reviewed_at.isoformat()
                if review and review.reviewed_at
                else None,
                "returned_at": review.returned_at.isoformat()
                if review and review.returned_at
                else None,
                "is_reopened": reopened,
                "updated_at": paper.updated_at.isoformat() if paper.updated_at else None,
            }
            rows.append(row)

        summary = {
            "total_examinations": len({paper.examination_id for paper in papers}),
            "total_papers": len(papers),
            "assigned_papers": sum(1 for row in rows if row["assignment_id"]),
            "pending_submissions": sum(
                1
                for row in rows
                if row["assignment_id"] and not row["submitted"]
            ),
            "submitted_papers": sum(
                1 for row in rows if row["paper_status"] == "locked"
            ),
            "reopened_drafts": sum(1 for row in rows if row["is_reopened"]),
            "awaiting_review": sum(
                1
                for row in rows
                if row["submitted"]
                and not row["is_reopened"]
                and row["review_status"] in (None, "pending", "in_review")
            ),
            "returned_for_correction": sum(
                1 for row in rows if row["review_status"] == "changes_requested"
            ),
        }

        def _matches(row: dict[str, Any]) -> bool:
            if examination_id and row["examination_id"] != examination_id:
                return False
            if academic_year and row["academic_year"] != academic_year:
                return False
            if department_id and row["department_id"] != department_id:
                return False
            if faculty_user_id and row["faculty_user_id"] != faculty_user_id:
                return False
            if paper_status and row["paper_status"] != paper_status:
                return False
            if submission_status and row["submission_status"] != submission_status:
                return False
            if review_status:
                if review_status == "none":
                    if row["review_status"] is not None:
                        return False
                elif row["review_status"] != review_status:
                    return False
            if subject:
                needle = subject.strip().lower()
                haystack = f"{row['subject_name'] or ''} {row['subject_code'] or ''}".lower()
                if needle not in haystack:
                    return False
            return True

        items = [row for row in rows if _matches(row)]
        return {"summary": summary, "items": items, "total": len(items)}


# ══════════════════════════════════════════════════════════════════════
# PDF generation
# ══════════════════════════════════════════════════════════════════════


class PdfService:
    """Generate and serve official PDFs for immutable submitted versions.

    A PDF belongs to a ``(paper, version)`` pair. Generation verifies the frozen
    snapshot hash against the version rows, renders the template + content in
    headless Chromium and stores the bytes through the artifact ledger. Drafts
    are always rejected. Regeneration adds a revision; it never overwrites an
    earlier artifact.
    """

    @staticmethod
    def _assert_branch(ctx: AuthContext) -> None:
        from app.modules.exam_management.permissions import is_branch

        if not is_branch(ctx):
            raise ExamForbiddenError(
                "PDF_FORBIDDEN", "Official question-paper PDFs are branch-only"
            )

    @staticmethod
    async def _version(
        session: AsyncSession, paper_id: str, version_id: str
    ) -> ExamPaperVersion:
        version = (
            await session.execute(
                scope_select(select(ExamPaperVersion), ExamPaperVersion).where(
                    ExamPaperVersion.id == version_id,
                    ExamPaperVersion.paper_id == paper_id,
                )
            )
        ).scalar_one_or_none()
        if version is None:
            raise ExamNotFoundError("PAPER_VERSION_NOT_FOUND", "Version not found")
        return version

    @staticmethod
    async def _current_pdf(
        session: AsyncSession, paper_id: str, version_id: str
    ) -> ExamPaperPdf | None:
        return (
            await session.execute(
                scope_select(select(ExamPaperPdf), ExamPaperPdf)
                .where(
                    ExamPaperPdf.paper_id == paper_id,
                    ExamPaperPdf.version_id == version_id,
                    ExamPaperPdf.is_current.is_(True),
                )
                .order_by(ExamPaperPdf.revision.desc())
            )
        ).scalars().first()

    @staticmethod
    async def _next_revision(
        session: AsyncSession, paper_id: str, version_id: str
    ) -> int:
        latest = (
            await session.execute(
                select(func.max(ExamPaperPdf.revision)).where(
                    ExamPaperPdf.paper_id == paper_id,
                    ExamPaperPdf.version_id == version_id,
                )
            )
        ).scalar_one_or_none()
        return int(latest or 0) + 1

    @staticmethod
    def _out(row: ExamPaperPdf) -> dict[str, Any]:
        return {
            "id": row.id,
            "paper_id": row.paper_id,
            "version_id": row.version_id,
            "version_no": row.version_no,
            "revision": row.revision,
            "status": row.status,
            "is_current": bool(row.is_current),
            "artifact_id": row.artifact_id,
            "file_name": row.file_name,
            "page_count": row.page_count,
            "size_bytes": row.size_bytes,
            "content_hash": row.content_hash,
            "generated_by": row.generated_by,
            "generated_at": row.generated_at.isoformat() if row.generated_at else None,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "error_code": row.error_code,
            "error_message": row.error_message,
        }

    @staticmethod
    async def _assert_integrity(
        session: AsyncSession,
        paper_id: str,
        version: ExamPaperVersion,
        sections: list[ExamPaperSection],
        questions: list[ExamPaperQuestion],
    ) -> None:
        if version.status not in ("locked", "submitted"):
            raise ExamConflictError(
                "VERSION_NOT_SUBMITTED",
                "Only a submitted, immutable version can produce an official PDF",
            )
        submission = await PaperService._submission_for_version(
            session, paper_id, version.id
        )
        if submission is None:
            raise ExamConflictError(
                "SUBMISSION_NOT_FOUND",
                "This version has no submission record",
            )
        if not version.content_snapshot or not version.content_hash:
            raise ExamConflictError(
                "SNAPSHOT_MISSING", "The submitted version has no frozen snapshot"
            )
        if canonical_hash(version.content_snapshot) != version.content_hash:
            raise ExamConflictError(
                "SNAPSHOT_HASH_MISMATCH",
                "The frozen snapshot hash does not match its stored hash",
            )
        if submission.content_hash and submission.content_hash != version.content_hash:
            raise ExamConflictError(
                "SNAPSHOT_HASH_MISMATCH",
                "The submission hash does not match the version hash",
            )
        rebuilt = _content_snapshot(sections, questions)
        # Compare the live rows with the frozen snapshot field by field, in a
        # representation-independent way. A strict hash of a freshly rebuilt
        # snapshot failed for two legitimate reasons: the rows may be returned
        # in a different order than when the snapshot was taken, and historical
        # snapshots serialised an empty metadata_json as null/omitted. Both are
        # the same content, so both must validate; a real edit still differs.
        if _snapshot_signature(rebuilt) != _snapshot_signature(version.content_snapshot):
            raise ExamConflictError(
                "SNAPSHOT_HASH_MISMATCH",
                "The version rows no longer match the frozen snapshot",
            )

    @staticmethod
    async def _artifact_bytes(
        session: AsyncSession, artifact_id: str | None
    ) -> tuple[bytes, str] | None:
        from app.models.artifact import Artifact
        from app.services.storage.object_store import get_object_store

        if not artifact_id:
            return None
        artifact = (
            await session.execute(
                scope_select(select(Artifact), Artifact).where(
                    Artifact.id == artifact_id, Artifact.is_active.is_(True)
                )
            )
        ).scalar_one_or_none()
        if artifact is None:
            return None
        try:
            data, _ = await get_object_store().get(artifact.storage_path)
        except Exception:  # noqa: BLE001 - a missing logo must not fail the PDF
            return None
        return data, artifact.mime

    @staticmethod
    async def _artifact_bytes_by_path(
        session: AsyncSession, storage_key: str
    ) -> tuple[bytes, str] | None:
        from app.models.artifact import Artifact
        from app.services.storage.object_store import get_object_store

        artifact = (
            await session.execute(
                scope_select(select(Artifact), Artifact).where(
                    Artifact.storage_path == storage_key,
                    Artifact.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if artifact is None:
            return None
        try:
            data, _ = await get_object_store().get(artifact.storage_path)
        except Exception:  # noqa: BLE001
            return None
        return data, artifact.mime

    @staticmethod
    async def _logo_uris(
        session: AsyncSession, design: dict[str, Any]
    ) -> tuple[str | None, str | None]:
        from app.modules.exam_management import pdf_renderer

        async def resolve(
            logo: dict[str, Any], side: str, force_default: bool = False
        ) -> str | None:
            try:
                width = float(logo.get("width") or 20)
            except (TypeError, ValueError):
                width = 20.0
            try:
                height = float(logo.get("height") or 20)
            except (TypeError, ValueError):
                height = 20.0
            fit = logo.get("fit", "contain")
            if not force_default:
                found = await PdfService._artifact_bytes(
                    session, logo.get("artifact_id")
                )
                if found is not None and found[0]:
                    return pdf_renderer.logo_data_uri(
                        found[0], found[1], width, height, fit
                    )
            return pdf_renderer.fallback_logo_uri(side, width, height, fit)

        left = await resolve(design["header"]["left_logo"], "left")
        # The IntelliAttend logo is fixed: never use a stored artifact for it.
        right = await resolve(
            design["header"]["right_logo"], "right", force_default=True
        )
        return left, right

    @staticmethod
    async def _image_uri_map(
        session: AsyncSession,
        institution_id: str,
        questions: list[dict[str, Any]],
        elements: list[dict[str, Any]] | None = None,
    ) -> dict[str, str]:
        """Resolve authored image references to self-contained data URIs.

        A reference is either a bare artifact id (the canonical `iaImage`
        shape), a signed ``/artifacts/{id}/content?token=...`` URL, or a legacy
        presigned URL. Every lookup goes through the tenant-scoped artifact
        ledger, so a signed link that has expired still renders and a foreign
        id resolves to nothing. Arbitrary remote URLs are intentionally not
        fetched, which avoids SSRF; such images render as a placeholder.
        """

        import re
        from urllib.parse import urlparse

        from app.models.artifact import Artifact
        from app.modules.exam_management import pdf_renderer
        from app.services.storage.object_store import get_object_store

        refs = pdf_renderer.collect_image_sources(questions)
        refs |= pdf_renderer.collect_design_image_sources(elements or [])

        out: dict[str, str] = {}
        # Ordered lookup plan per reference: the canonical artifact id, the id
        # embedded in a signed content URL, the tenant storage path, and finally
        # the last path segment (legacy presigned URLs).
        lookups: dict[str, list[tuple[str, str]]] = {}
        for ref in refs:
            if ref.startswith("data:image/"):
                out[ref] = ref
                continue
            plan: list[tuple[str, str]] = []
            if "://" not in ref and not ref.startswith("/"):
                plan.append(("id", ref))
            parsed = urlparse(ref)
            path = parsed.path or ref
            match = re.search(r"/artifacts/([^/]+)/", path)
            if match and 20 <= len(match.group(1)) <= 40:
                plan.append(("id", match.group(1)))
            marker = f"/{institution_id}/artifacts/"
            if marker in path:
                plan.append(("path", path[path.index(marker) + 1 :]))
            stem = path.rsplit("/", 1)[-1].split(".")[0]
            if 30 <= len(stem) <= 40:
                plan.append(("id", stem))
            seen: set[tuple[str, str]] = set()
            lookups[ref] = [step for step in plan if not (step in seen or seen.add(step))]

        id_values = {value for plan in lookups.values() for kind, value in plan if kind == "id"}
        path_values = {
            value for plan in lookups.values() for kind, value in plan if kind == "path"
        }

        # Two tenant-scoped queries replace one query per image.
        by_id: dict[str, Artifact] = {}
        if id_values:
            rows = (
                await session.execute(
                    scope_select(select(Artifact), Artifact).where(
                        Artifact.id.in_(id_values), Artifact.is_active.is_(True)
                    )
                )
            ).scalars().all()
            by_id = {row.id: row for row in rows}
        by_path: dict[str, Artifact] = {}
        if path_values:
            rows = (
                await session.execute(
                    scope_select(select(Artifact), Artifact).where(
                        Artifact.storage_path.in_(path_values),
                        Artifact.is_active.is_(True),
                    )
                )
            ).scalars().all()
            by_path = {row.storage_path: row for row in rows}

        chosen: dict[str, Artifact] = {}
        for ref, plan in lookups.items():
            for kind, value in plan:
                artifact = by_id.get(value) if kind == "id" else by_path.get(value)
                if artifact is not None:
                    chosen[ref] = artifact
                    break

        # Read every distinct object once, with bounded concurrency.
        store = get_object_store()
        paths = {artifact.storage_path for artifact in chosen.values()}
        semaphore = asyncio.Semaphore(8)

        async def read(path: str) -> tuple[str, bytes | None]:
            async with semaphore:
                try:
                    data, _ = await store.get(path)
                    return path, data
                except Exception:  # noqa: BLE001 - a missing image is a placeholder
                    return path, None

        results = await asyncio.gather(*(read(path) for path in paths)) if paths else []
        data_by_path = dict(results)
        for ref, artifact in chosen.items():
            data = data_by_path.get(artifact.storage_path)
            if data:
                out[ref] = pdf_renderer.image_data_uri(data, artifact.mime)
        return out

    @staticmethod
    async def list_for_paper(
        session: AsyncSession, ctx: AuthContext, paper_id: str
    ) -> dict[str, Any]:
        PdfService._assert_branch(ctx)
        paper = await PaperService._get(session, paper_id)
        rows = (
            await session.execute(
                scope_select(select(ExamPaperPdf), ExamPaperPdf)
                .where(ExamPaperPdf.paper_id == paper.id)
                .order_by(
                    ExamPaperPdf.version_no.desc(), ExamPaperPdf.revision.desc()
                )
            )
        ).scalars().all()
        return {
            "paper_id": paper.id,
            "paper_code": paper.paper_code,
            "items": [PdfService._out(row) for row in rows],
        }

    @staticmethod
    async def get(
        session: AsyncSession, ctx: AuthContext, paper_id: str, pdf_id: str
    ) -> dict[str, Any]:
        PdfService._assert_branch(ctx)
        paper = await PaperService._get(session, paper_id)
        row = (
            await session.execute(
                scope_select(select(ExamPaperPdf), ExamPaperPdf).where(
                    ExamPaperPdf.id == pdf_id,
                    ExamPaperPdf.paper_id == paper.id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise ExamNotFoundError("PDF_NOT_FOUND", "PDF not found")
        return PdfService._out(row)

    @staticmethod
    async def generate(
        session: AsyncSession,
        ctx: AuthContext,
        paper_id: str,
        version_id: str,
        *,
        regenerate: bool = False,
    ) -> dict[str, Any]:
        from app.core.config import settings
        from app.modules.exam_management import pdf_renderer
        from app.services.storage.artifact_service import (
            ArtifactService,
            ArtifactServiceError,
        )

        PdfService._assert_branch(ctx)
        paper = await PaperService._get(session, paper_id)
        version = await PdfService._version(session, paper_id, version_id)

        sections = list(
            (
                await session.execute(
                    scope_select(select(ExamPaperSection), ExamPaperSection)
                    .where(ExamPaperSection.paper_version_id == version.id)
                    .order_by(ExamPaperSection.section_order)
                )
            ).scalars().all()
        )
        questions = list(
            (
                await session.execute(
                    scope_select(select(ExamPaperQuestion), ExamPaperQuestion)
                    .where(ExamPaperQuestion.paper_version_id == version.id)
                    .order_by(ExamPaperQuestion.question_order)
                )
            ).scalars().all()
        )
        await PdfService._assert_integrity(
            session, paper.id, version, sections, questions
        )

        existing = await PdfService._current_pdf(session, paper.id, version.id)
        if (
            existing is not None
            and existing.status == "completed"
            and existing.artifact_id
            and not regenerate
        ):
            return PdfService._out(existing)

        revision = await PdfService._next_revision(session, paper.id, version.id)
        await _audit(
            session,
            institution_id=paper.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_PAPER_PDF_GENERATION_REQUESTED",
            target_id=paper.id,
            detail={
                "paper_id": paper.id,
                "version_id": version.id,
                "version_no": version.version_no,
                "revision": revision,
                "regenerate": regenerate,
            },
        )

        try:
            template = await TemplateService._get(session, paper.template_id)
            design = pdf_renderer.normalise_design(template.design_json)
            left_logo, right_logo = await PdfService._logo_uris(session, design)
            section_dicts = [_section_out(row) for row in sections]
            question_dicts = [_question_out(row) for row in questions]
            src_map = await PdfService._image_uri_map(
                session,
                paper.institution_id,
                question_dicts,
                design.get("elements", []),
            )

            examination = await ExaminationService._get(session, paper.examination_id)
            settings_json = (
                examination.settings_json
                if isinstance(examination.settings_json, dict)
                else {}
            )
            instructions = None
            raw_instructions = settings_json.get("instructions")
            if isinstance(raw_instructions, str):
                instructions = raw_instructions

            starts_on = examination.starts_on
            exam_date = (
                starts_on.isoformat()
                if hasattr(starts_on, "isoformat")
                else (str(starts_on) if starts_on else None)
            )
            start_time = settings_json.get("start_time")
            duration_minutes = settings_json.get("duration_minutes")
            duration_label = None
            try:
                total_minutes = int(duration_minutes)  # type: ignore[arg-type]
                if total_minutes > 0:
                    duration_label = (
                        f"{total_minutes // 60} hours"
                        if total_minutes % 60 == 0
                        else f"{total_minutes} minutes"
                    )
            except (TypeError, ValueError):
                duration_label = None
            raw_max_marks = settings_json.get("max_marks")
            max_marks_label = None
            if isinstance(raw_max_marks, (int, float)):
                max_marks_label = (
                    str(int(raw_max_marks))
                    if float(raw_max_marks).is_integer()
                    else str(raw_max_marks)
                )
            elif isinstance(raw_max_marks, str) and raw_max_marks.strip():
                max_marks_label = raw_max_marks.strip()
            course = examination.semester or examination.course_code

            html_document = pdf_renderer.build_pdf_html(
                design=design,
                paper={
                    "paper_code": paper.paper_code,
                    "title": paper.title,
                    "subject_name": paper.subject_name,
                    "subject_code": paper.subject_code,
                    "exam_date": exam_date,
                    "exam_time": start_time if isinstance(start_time, str) else None,
                    "course": course,
                    "duration": duration_label,
                    "max_marks": max_marks_label,
                    "regulation": (
                        settings_json.get("regulation")
                        if isinstance(settings_json.get("regulation"), str)
                        else None
                    ),
                    "exam_code": examination.code,
                    "exam_name": examination.name,
                    "academic_year": examination.academic_year,
                    "semester": examination.semester,
                    "category": examination.category,
                    # Phase D institution tokens (missing values become "").
                    "class": settings_json.get("class"),
                    "grade": settings_json.get("grade"),
                    "section": settings_json.get("section") or examination.section_id,
                    "program": settings_json.get("program") or examination.program_id,
                    "department": settings_json.get("department")
                    or examination.department_id,
                    "exam_title": examination.name,
                    "exam_session": settings_json.get("exam_session")
                    or examination.academic_year,
                },
                version_no=version.version_no,
                sections=section_dicts,
                questions=question_dicts,
                src_map=src_map,
                left_logo=left_logo,
                right_logo=right_logo,
                paper_instructions=instructions,
            )
            pdf_bytes = await pdf_renderer.render_html_to_pdf(html_document)
            page_count = pdf_renderer.count_pdf_pages(pdf_bytes)
            if page_count and page_count > settings.PDF_MAX_PAGES:
                raise pdf_renderer.PdfRenderError(
                    "PDF_TOO_LARGE",
                    f"The PDF exceeds the {settings.PDF_MAX_PAGES}-page limit",
                )

            file_name = f"{paper.paper_code}-v{version.version_no}.pdf"
            artifact = await ArtifactService.upload(
                session,
                data=pdf_bytes,
                file_name=file_name,
                mime_type="application/pdf",
                kind="exam_paper_pdf",
                entity_type="exam_paper_version",
                entity_id=version.id,
                owner_id=ctx.user_id,
                actor_id=ctx.user_id,
            )

            await session.execute(
                update(ExamPaperPdf)
                .where(
                    ExamPaperPdf.paper_id == paper.id,
                    ExamPaperPdf.version_id == version.id,
                )
                .values(is_current=False)
            )
            row = ExamPaperPdf(
                institution_id=paper.institution_id,
                paper_id=paper.id,
                version_id=version.id,
                version_no=version.version_no,
                revision=revision,
                artifact_id=artifact.id,
                status="completed",
                is_current=True,
                content_hash=version.content_hash,
                file_name=file_name,
                page_count=page_count,
                size_bytes=len(pdf_bytes),
                generated_by=ctx.user_id,
                generated_at=_now(),
            )
            stamp_instance(row)
            session.add(row)
            await session.flush()
            await _audit(
                session,
                institution_id=paper.institution_id,
                actor_id=ctx.user_id,
                action=(
                    "EXAM_PAPER_PDF_REGENERATED"
                    if regenerate or revision > 1
                    else "EXAM_PAPER_PDF_GENERATED"
                ),
                target_id=paper.id,
                detail={
                    "paper_id": paper.id,
                    "version_id": version.id,
                    "version_no": version.version_no,
                    "revision": revision,
                    "artifact_id": artifact.id,
                    "status": "completed",
                    "page_count": page_count,
                },
            )
            await session.commit()
            return PdfService._out(row)
        except (pdf_renderer.PdfRenderError, ArtifactServiceError) as exc:
            code = getattr(exc, "code", "PDF_RENDER_FAILED")
            message = getattr(exc, "message", "The PDF could not be generated")
            failed = ExamPaperPdf(
                institution_id=paper.institution_id,
                paper_id=paper.id,
                version_id=version.id,
                version_no=version.version_no,
                revision=revision,
                artifact_id=None,
                status="failed",
                is_current=False,
                content_hash=version.content_hash,
                file_name=None,
                page_count=None,
                size_bytes=None,
                generated_by=ctx.user_id,
                generated_at=_now(),
                error_code=code,
                error_message=message,
            )
            stamp_instance(failed)
            session.add(failed)
            await session.flush()
            await _audit(
                session,
                institution_id=paper.institution_id,
                actor_id=ctx.user_id,
                action="EXAM_PAPER_PDF_GENERATION_FAILED",
                target_id=paper.id,
                detail={
                    "paper_id": paper.id,
                    "version_id": version.id,
                    "version_no": version.version_no,
                    "revision": revision,
                    "status": "failed",
                    "error_code": code,
                },
            )
            await session.commit()
            status_code = 503 if code in {
                "PDF_RENDERER_UNAVAILABLE",
                "PDF_RENDER_FAILED",
                "PDF_RENDER_TIMEOUT",
                "PDF_STORAGE_UNAVAILABLE",
                "STORAGE_UNAVAILABLE",
                "PDF_DISABLED",
                "PDF_ASSETS_MISSING",
            } else 422
            raise ExamManagementError(code, message, status_code) from exc

    @staticmethod
    async def download(
        session: AsyncSession, ctx: AuthContext, paper_id: str, pdf_id: str
    ) -> tuple[bytes, str, str]:
        from app.models.artifact import Artifact
        from app.services.storage.object_store import get_object_store

        PdfService._assert_branch(ctx)
        paper = await PaperService._get(session, paper_id)
        row = (
            await session.execute(
                scope_select(select(ExamPaperPdf), ExamPaperPdf).where(
                    ExamPaperPdf.id == pdf_id,
                    ExamPaperPdf.paper_id == paper.id,
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise ExamNotFoundError("PDF_NOT_FOUND", "PDF not found")
        if row.status != "completed" or not row.artifact_id:
            raise ExamConflictError("PDF_NOT_READY", "This PDF is not ready for download")
        artifact = (
            await session.execute(
                scope_select(select(Artifact), Artifact).where(
                    Artifact.id == row.artifact_id,
                    Artifact.is_active.is_(True),
                )
            )
        ).scalar_one_or_none()
        if artifact is None:
            raise ExamNotFoundError("PDF_NOT_FOUND", "PDF not found")
        try:
            data, _ = await get_object_store().get(artifact.storage_path)
        except Exception as exc:  # noqa: BLE001
            raise ExamManagementError(
                "PDF_STORAGE_UNAVAILABLE",
                "PDF storage is unavailable",
                503,
            ) from exc
        await _audit(
            session,
            institution_id=paper.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_PAPER_PDF_DOWNLOADED",
            target_id=paper.id,
            detail={
                "paper_id": paper.id,
                "version_id": row.version_id,
                "version_no": row.version_no,
                "revision": row.revision,
                "artifact_id": row.artifact_id,
            },
        )
        await session.commit()
        file_name = row.file_name or f"{paper.paper_code}-v{row.version_no}.pdf"
        return data, file_name, "application/pdf"


# ══════════════════════════════════════════════════════════════════════
# Assignments
# ══════════════════════════════════════════════════════════════════════


class AssignmentService:
    @staticmethod
    async def _get(session: AsyncSession, assignment_id: str) -> ExamPaperAssignment:
        row = (
            await session.execute(
                scope_select(select(ExamPaperAssignment), ExamPaperAssignment).where(
                    ExamPaperAssignment.id == assignment_id
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise ExamNotFoundError("ASSIGNMENT_NOT_FOUND", "Assignment not found")
        return row

    @staticmethod
    async def assign(
        session: AsyncSession,
        ctx: AuthContext,
        paper_id: str,
        *,
        faculty_user_id: str,
        deadline_at: datetime | None,
        token_expires_at: datetime | None,
        instructions: str | None,
    ) -> dict[str, Any]:
        from app.models.user import User

        paper = await PaperService._get(session, paper_id)
        if paper.status in ("locked", "archived"):
            raise ExamConflictError("PAPER_NOT_ASSIGNABLE", "A locked paper cannot be assigned")

        faculty = (
            await session.execute(
                scope_select(select(User), User).where(User.id == faculty_user_id)
            )
        ).scalar_one_or_none()
        if faculty is None or not getattr(faculty, "is_active", True):
            raise ExamNotFoundError("FACULTY_NOT_FOUND", "Faculty member not found")
        if faculty.role not in ("faculty", "hod"):
            raise ExamValidationError(
                "NOT_FACULTY", "The selected user is not a faculty member"
            )

        existing = (
            await session.execute(
                scope_select(select(ExamPaperAssignment), ExamPaperAssignment).where(
                    ExamPaperAssignment.paper_id == paper.id,
                    ExamPaperAssignment.faculty_user_id == faculty_user_id,
                )
            )
        ).scalar_one_or_none()
        if existing is not None and existing.status in ("pending", "accepted"):
            raise ExamConflictError(
                "ASSIGNMENT_EXISTS", "This paper is already assigned to that faculty member"
            )

        if paper.group_id:
            other_active = (
                await session.execute(
                    scope_select(
                        select(ExamPaperAssignment.id), ExamPaperAssignment
                    ).where(
                        ExamPaperAssignment.paper_id == paper.id,
                        ExamPaperAssignment.faculty_user_id != faculty_user_id,
                        ExamPaperAssignment.status != "revoked",
                    )
                )
            ).first()
            if other_active is not None:
                raise ExamConflictError(
                    "PAPER_IS_GROUPED_CANDIDATE",
                    "This paper already has a faculty candidate; add a new "
                    "candidate to the group for another faculty member",
                )

        raw_token = secrets.token_urlsafe(32)
        token_hash = hash_assignment_token(raw_token)
        now = _now()
        if existing is not None:
            row = existing
            row.status = "pending"
            row.assignment_token_hash = token_hash
            row.token_expires_at = token_expires_at
            row.revoked_at = None
            row.deadline_at = deadline_at
            row.instructions = instructions
            row.assigned_by = ctx.user_id
            row.updated_at = now
        else:
            row = ExamPaperAssignment(
                institution_id=paper.institution_id,
                paper_id=paper.id,
                faculty_user_id=faculty_user_id,
                assigned_by=ctx.user_id,
                status="pending",
                assignment_token_hash=token_hash,
                token_expires_at=token_expires_at,
                deadline_at=deadline_at,
                instructions=instructions,
            )
            stamp_instance(row)
            session.add(row)
        if paper.status == "draft" or paper.status == "in_progress":
            paper.status = "assigned"
            paper.updated_at = now
        await session.flush()
        await _audit(
            session,
            institution_id=paper.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_ASSIGNMENT_CREATED",
            target_id=row.id,
            detail={"paper_id": paper.id, "faculty_user_id": faculty_user_id},
        )
        await session.commit()
        out = _assignment_out(row)
        # The raw token is returned exactly once, here. It is never stored
        # and never logged.
        out["assignment_token"] = raw_token
        out["paper_code"] = paper.paper_code
        return out

    @staticmethod
    async def list_for_paper(
        session: AsyncSession, paper_id: str
    ) -> dict[str, Any]:
        await PaperService._get(session, paper_id)
        rows = (
            await session.execute(
                scope_select(select(ExamPaperAssignment), ExamPaperAssignment)
                .where(ExamPaperAssignment.paper_id == paper_id)
                .order_by(ExamPaperAssignment.created_at.desc())
            )
        ).scalars().all()
        context = await _paper_context(session, {paper_id})
        submissions = await _submission_context(session, {paper_id})
        items = []
        for row in rows:
            item = _assignment_out(row)
            item.update(context.get(row.paper_id, {}))
            item["is_expired"] = AssignmentService.is_expired(row)
            item["submitted"] = row.id in submissions
            if row.id in submissions:
                item.update(submissions[row.id])
            item["is_reopened"] = bool(item.get("submitted")) and item.get("paper_status") != "locked"
            items.append(item)
        return {"items": items}

    @staticmethod
    async def list_for_faculty(
        session: AsyncSession, ctx: AuthContext
    ) -> dict[str, Any]:
        rows = (
            await session.execute(
                scope_select(select(ExamPaperAssignment), ExamPaperAssignment)
                .where(ExamPaperAssignment.faculty_user_id == ctx.user_id)
                .order_by(ExamPaperAssignment.created_at.desc())
            )
        ).scalars().all()
        context = await _paper_context(session, {row.paper_id for row in rows})
        submissions = await _submission_context(session, {row.paper_id for row in rows})
        items = []
        for row in rows:
            item = _assignment_out(row)
            item.update(context.get(row.paper_id, {}))
            item["is_expired"] = AssignmentService.is_expired(row)
            item["submitted"] = row.id in submissions
            if row.id in submissions:
                item.update(submissions[row.id])
            item["is_reopened"] = bool(item.get("submitted")) and item.get("paper_status") != "locked"
            items.append(item)
        return {"items": items}

    @staticmethod
    def is_expired(row: ExamPaperAssignment) -> bool:
        expiry = _as_aware(row.token_expires_at)
        return expiry is not None and expiry <= _now()

    @staticmethod
    async def get(
        session: AsyncSession, ctx: AuthContext, assignment_id: str
    ) -> dict[str, Any]:
        row = await AssignmentService._get(session, assignment_id)
        if row.faculty_user_id != ctx.user_id:
            from app.modules.exam_management.permissions import is_branch

            if not is_branch(ctx):
                raise ExamNotFoundError("ASSIGNMENT_NOT_FOUND", "Assignment not found")
        out = _assignment_out(row)
        out.update((await _paper_context(session, {row.paper_id})).get(row.paper_id, {}))
        out["is_expired"] = AssignmentService.is_expired(row)
        return out

    @staticmethod
    async def accept(
        session: AsyncSession,
        ctx: AuthContext,
        assignment_id: str,
        *,
        token: str | None,
    ) -> dict[str, Any]:
        row = (
            await session.execute(
                scope_select(select(ExamPaperAssignment), ExamPaperAssignment).where(
                    ExamPaperAssignment.id == assignment_id
                )
            )
        ).scalar_one_or_none()
        if row is None or row.faculty_user_id != ctx.user_id:
            raise ExamNotFoundError("ASSIGNMENT_NOT_FOUND", "Assignment not found")
        if row.status == "revoked":
            raise ExamForbiddenError("ASSIGNMENT_REVOKED", "This assignment has been revoked")
        if AssignmentService.is_expired(row):
            row.status = "expired"
            await session.flush()
            await session.commit()
            raise ExamForbiddenError("ASSIGNMENT_EXPIRED", "This assignment link has expired")
        if token is not None:
            if not row.assignment_token_hash or hash_assignment_token(token) != row.assignment_token_hash:
                raise ExamForbiddenError("INVALID_ASSIGNMENT_TOKEN", "Invalid assignment token")
        if row.status == "pending":
            row.status = "accepted"
            row.updated_at = _now()
            await session.flush()
            await _audit(
                session,
                institution_id=row.institution_id,
                actor_id=ctx.user_id,
                action="EXAM_ASSIGNMENT_ACCEPTED",
                target_id=row.id,
                detail={"paper_id": row.paper_id},
            )
            await session.commit()
        out = _assignment_out(row)
        out.update((await _paper_context(session, {row.paper_id})).get(row.paper_id, {}))
        out["is_expired"] = AssignmentService.is_expired(row)
        return out

    @staticmethod
    async def revoke(
        session: AsyncSession, ctx: AuthContext, assignment_id: str
    ) -> dict[str, Any]:
        row = await AssignmentService._get(session, assignment_id)
        row.status = "revoked"
        row.revoked_at = _now()
        row.assignment_token_hash = None
        row.updated_at = _now()
        await session.flush()
        await _audit(
            session,
            institution_id=row.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_ASSIGNMENT_REVOKED",
            target_id=row.id,
            detail={"paper_id": row.paper_id},
        )
        await session.commit()
        return _assignment_out(row)

    @staticmethod
    async def reissue_link(
        session: AsyncSession,
        ctx: AuthContext,
        assignment_id: str,
        *,
        token_expires_at: datetime | None,
    ) -> dict[str, Any]:
        """Rotate an assignment's link token, returning the new raw token once.

        Only a pending or expired assignment can be reissued: an accepted
        assignment already has access, and a revoked one must be re-assigned so
        the revocation stays explicit. The previous token is replaced, so any
        link handed out earlier stops working.
        """

        row = await AssignmentService._get(session, assignment_id)
        paper = await PaperService._get(session, row.paper_id)
        if paper.status in ("locked", "archived"):
            raise ExamConflictError(
                "PAPER_NOT_ASSIGNABLE", "A locked paper cannot be reassigned"
            )
        if row.status == "revoked":
            raise ExamConflictError(
                "ASSIGNMENT_REVOKED", "A revoked assignment cannot be reissued; assign again"
            )
        if row.status not in ("pending", "expired"):
            raise ExamConflictError(
                "ASSIGNMENT_NOT_REISSUABLE",
                "Only a pending or expired assignment link can be reissued",
            )

        raw_token = secrets.token_urlsafe(32)
        row.assignment_token_hash = hash_assignment_token(raw_token)
        row.token_expires_at = token_expires_at
        row.status = "pending"
        row.updated_at = _now()
        await session.flush()
        await _audit(
            session,
            institution_id=row.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_ASSIGNMENT_LINK_REISSUED",
            target_id=row.id,
            detail={"paper_id": row.paper_id},
        )
        await session.commit()
        out = _assignment_out(row)
        out.update((await _paper_context(session, {row.paper_id})).get(row.paper_id, {}))
        out["assignment_token"] = raw_token
        return out


# ══════════════════════════════════════════════════════════════════════
# Candidate groups and final paper selection
# ══════════════════════════════════════════════════════════════════════


class CandidateService:
    """Candidate groups and their independent faculty papers.

    A group is the set of faculty candidates preparing one examination
    subject (unique per institution + examination + normalised subject).
    Each candidate is a permanent ``ExamPaper`` in that group with exactly
    one active faculty assignment and its own draft. Adding a candidate
    creates a fresh empty draft; another faculty member's draft, submission
    or review is never copied.
    """

    @staticmethod
    async def _get_group(
        session: AsyncSession, group_id: str, *, for_update: bool = False
    ) -> ExamPaperGroup:
        stmt = scope_select(select(ExamPaperGroup), ExamPaperGroup).where(
            ExamPaperGroup.id == group_id
        )
        if for_update:
            # Serialise candidate creation / selection changes for one group.
            # SQLite ignores the lock; PostgreSQL takes it.
            stmt = stmt.with_for_update()
        row = (await session.execute(stmt)).scalar_one_or_none()
        if row is None:
            raise ExamNotFoundError("GROUP_NOT_FOUND", "Candidate group not found")
        return row

    @staticmethod
    async def _candidate_papers(
        session: AsyncSession, group_id: str
    ) -> list[ExamPaper]:
        return list(
            (
                await session.execute(
                    scope_select(select(ExamPaper), ExamPaper)
                    .where(
                        ExamPaper.group_id == group_id,
                        ExamPaper.deleted_at.is_(None),
                    )
                    .order_by(ExamPaper.created_at, ExamPaper.id)
                )
            ).scalars().all()
        )

    @staticmethod
    async def list_groups(
        session: AsyncSession,
        ctx: AuthContext,
        *,
        examination_id: str | None = None,
        subject: str | None = None,
    ) -> dict[str, Any]:
        _assert_exam_branch(ctx)
        stmt = scope_select(select(ExamPaperGroup), ExamPaperGroup)
        if examination_id:
            stmt = stmt.where(ExamPaperGroup.examination_id == examination_id)
        groups = list(
            (await session.execute(stmt.order_by(ExamPaperGroup.created_at))).scalars().all()
        )
        if subject:
            needle = subject.strip().lower()
            groups = [
                group
                for group in groups
                if needle
                in f"{group.subject_name or ''} {group.subject_code or ''}".lower()
            ]

        papers = list(
            (await session.execute(scope_select(select(ExamPaper), ExamPaper))).scalars().all()
        )
        papers_by_group: dict[str, list[ExamPaper]] = {}
        for paper in papers:
            if paper.group_id and paper.deleted_at is None:
                papers_by_group.setdefault(paper.group_id, []).append(paper)

        examinations = {
            exam.id: exam
            for exam in (
                await session.execute(scope_select(select(Examination), Examination))
            ).scalars().all()
        }

        selections = list(
            (
                await session.execute(
                    scope_select(select(ExamFinalPaperSelection), ExamFinalPaperSelection)
                )
            ).scalars().all()
        )
        active_selection: dict[str, ExamFinalPaperSelection] = {
            row.group_id: row for row in selections if row.superseded_at is None
        }

        items = []
        for group in groups:
            candidates = papers_by_group.get(group.id, [])
            exam = examinations.get(group.examination_id)
            selection = active_selection.get(group.id)
            item = _group_out(group)
            item.update(
                {
                    "examination_name": exam.name if exam else None,
                    "academic_year": exam.academic_year if exam else None,
                    "candidate_count": len(candidates),
                    "has_final_selection": selection is not None,
                    "final_selection_paper_id": selection.paper_id if selection else None,
                    "final_selection_faculty_user_id": (
                        selection.faculty_user_id if selection else None
                    ),
                }
            )
            items.append(item)
        return {"items": items, "total": len(items)}

    @staticmethod
    async def get_group(
        session: AsyncSession, ctx: AuthContext, group_id: str
    ) -> dict[str, Any]:
        _assert_exam_branch(ctx)
        group = await CandidateService._get_group(session, group_id)
        exam = await ExaminationService._get(session, group.examination_id)
        out = _group_out(group)
        out.update(
            {
                "examination_name": exam.name,
                "academic_year": exam.academic_year,
            }
        )
        out["candidates"] = await CandidateService._candidates_out(session, group)
        out["final_selection"] = await FinalSelectionService.get(session, ctx, group.id)
        return out

    @staticmethod
    async def create_group(
        session: AsyncSession,
        ctx: AuthContext,
        *,
        examination_id: str,
        subject_name: str,
        subject_code: str | None,
        template_id: str | None,
    ) -> dict[str, Any]:
        _assert_exam_branch(ctx)
        examination = await ExaminationService._get(session, examination_id)
        try:
            subject_key = normalise_subject_key(subject_name, subject_code)
        except ValueError as exc:
            raise ExamValidationError(
                "SUBJECT_REQUIRED", "A subject name or code is required"
            ) from exc
        if template_id:
            template = await TemplateService._get(session, template_id)
            if template.status != "active":
                raise ExamValidationError(
                    "TEMPLATE_ARCHIVED", "The selected template is archived"
                )

        existing = (
            await session.execute(
                scope_select(select(ExamPaperGroup), ExamPaperGroup).where(
                    ExamPaperGroup.examination_id == examination.id,
                    ExamPaperGroup.subject_key == subject_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            out = _group_out(existing)
            out["created"] = False
            return out

        group = ExamPaperGroup(
            institution_id=ctx.institution_id or "",
            examination_id=examination.id,
            subject_name=" ".join(subject_name.split()),
            subject_code=(subject_code or "").strip() or None,
            subject_key=subject_key,
            template_id=template_id,
            created_by=ctx.user_id,
        )
        stamp_instance(group)
        session.add(group)
        await session.flush()
        await _audit(
            session,
            institution_id=group.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_PAPER_GROUP_CREATED",
            target_id=group.id,
            detail={"examination_id": examination.id, "subject_key": subject_key},
        )
        await session.commit()
        out = _group_out(group)
        out["created"] = True
        return out

    @staticmethod
    async def attach_paper(
        session: AsyncSession, ctx: AuthContext, group_id: str, paper_id: str
    ) -> dict[str, Any]:
        _assert_exam_branch(ctx)
        group = await CandidateService._get_group(session, group_id)
        paper = await PaperService._get(session, paper_id)
        if paper.group_id == group.id:
            return _paper_summary(paper)
        if paper.group_id:
            raise ExamConflictError(
                "PAPER_ALREADY_GROUPED",
                "This paper already belongs to another candidate group",
            )
        if paper.examination_id != group.examination_id:
            raise ExamValidationError(
                "GROUP_EXAMINATION_MISMATCH",
                "The paper does not belong to this group's examination",
            )
        active_assignments = list(
            (
                await session.execute(
                    scope_select(
                        select(ExamPaperAssignment.id), ExamPaperAssignment
                    ).where(
                        ExamPaperAssignment.paper_id == paper.id,
                        ExamPaperAssignment.status != "revoked",
                    )
                )
            ).scalars().all()
        )
        if len(active_assignments) > 1:
            raise ExamConflictError(
                "PAPER_HAS_MULTIPLE_ASSIGNMENTS",
                "This paper is shared by several faculty; split it into "
                "independent candidates before grouping",
            )
        if normalise_subject_key(paper.subject_name, paper.subject_code) != group.subject_key:
            raise ExamValidationError(
                "GROUP_SUBJECT_MISMATCH",
                "The paper's subject does not match the group",
            )
        paper.group_id = group.id
        paper.updated_at = _now()
        await session.flush()
        await _audit(
            session,
            institution_id=group.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_PAPER_GROUPED",
            target_id=paper.id,
            detail={"group_id": group.id},
        )
        await session.commit()
        return _paper_summary(paper)

    @staticmethod
    async def list_candidates(
        session: AsyncSession, ctx: AuthContext, group_id: str
    ) -> dict[str, Any]:
        _assert_exam_branch(ctx)
        group = await CandidateService._get_group(session, group_id)
        return {"group_id": group.id, "items": await CandidateService._candidates_out(session, group)}

    @staticmethod
    async def create_candidate(
        session: AsyncSession,
        ctx: AuthContext,
        group_id: str,
        *,
        faculty_user_id: str,
        deadline_at: datetime | None,
        token_expires_at: datetime | None,
        instructions: str | None,
    ) -> dict[str, Any]:
        from app.models.user import User

        _assert_exam_branch(ctx)
        group = await CandidateService._get_group(session, group_id, for_update=True)

        faculty = (
            await session.execute(
                scope_select(select(User), User).where(User.id == faculty_user_id)
            )
        ).scalar_one_or_none()
        if faculty is None or not getattr(faculty, "is_active", True):
            raise ExamNotFoundError("FACULTY_NOT_FOUND", "Faculty member not found")
        if faculty.role not in ("faculty", "hod"):
            raise ExamValidationError(
                "NOT_FACULTY", "The selected user is not a faculty member"
            )

        existing_papers = await CandidateService._candidate_papers(session, group.id)
        paper_ids = [paper.id for paper in existing_papers]
        if paper_ids:
            duplicate = (
                await session.execute(
                    scope_select(select(ExamPaperAssignment.id), ExamPaperAssignment).where(
                        ExamPaperAssignment.paper_id.in_(paper_ids),
                        ExamPaperAssignment.faculty_user_id == faculty_user_id,
                        ExamPaperAssignment.status != "revoked",
                    )
                )
            ).first()
            if duplicate is not None:
                raise ExamConflictError(
                    "CANDIDATE_EXISTS",
                    "This faculty member already has a candidate in this group",
                )

        template_id = group.template_id
        if not template_id:
            template_id = next(
                (paper.template_id for paper in existing_papers if paper.template_id), None
            )
        if not template_id:
            raise ExamValidationError(
                "GROUP_TEMPLATE_REQUIRED",
                "The group needs a paper template before a candidate can be added",
            )

        code = await PaperService._allocate_code(session)
        paper = ExamPaper(
            institution_id=group.institution_id,
            examination_id=group.examination_id,
            template_id=template_id,
            group_id=group.id,
            paper_code=code,
            title=group.subject_name,
            subject_name=group.subject_name,
            subject_code=group.subject_code,
            paper_size="A4",
            orientation="portrait",
            print_sides="single",
            branding_locked=True,
            status="assigned",
            current_version_no=1,
            created_by=ctx.user_id,
        )
        stamp_instance(paper)
        session.add(paper)
        await session.flush()

        version = ExamPaperVersion(
            institution_id=paper.institution_id,
            paper_id=paper.id,
            version_no=1,
            version_label=_version_label(paper.paper_code, 1),
            status="draft",
            is_current=True,
            created_by=ctx.user_id,
        )
        stamp_instance(version)
        session.add(version)
        await session.flush()

        raw_token = secrets.token_urlsafe(32)
        assignment = ExamPaperAssignment(
            institution_id=paper.institution_id,
            paper_id=paper.id,
            faculty_user_id=faculty_user_id,
            assigned_by=ctx.user_id,
            status="pending",
            assignment_token_hash=hash_assignment_token(raw_token),
            token_expires_at=token_expires_at,
            deadline_at=deadline_at,
            instructions=instructions,
        )
        stamp_instance(assignment)
        session.add(assignment)
        await session.flush()
        await _audit(
            session,
            institution_id=paper.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_CANDIDATE_CREATED",
            target_id=paper.id,
            detail={"group_id": group.id, "faculty_user_id": faculty_user_id},
        )
        await session.commit()

        out = _paper_summary(paper)
        out.update(
            {
                "group_id": group.id,
                "version_id": version.id,
                "assignment_id": assignment.id,
                "faculty_user_id": faculty_user_id,
                "assignment_token": raw_token,
            }
        )
        return out

    @staticmethod
    async def detach_candidate(
        session: AsyncSession, ctx: AuthContext, group_id: str, paper_id: str
    ) -> dict[str, Any]:
        """Detach an unsubmitted candidate from a group without deleting it.

        A candidate that has a submission, a reviewed version, or any
        selection history is part of the record and cannot be detached; its
        active assignments are revoked and the paper is unlinked from the
        group so it can be reused or trashed separately.
        """

        _assert_exam_branch(ctx)
        group = await CandidateService._get_group(session, group_id)
        paper = await PaperService._get(session, paper_id)
        if paper.group_id != group.id:
            raise ExamValidationError(
                "PAPER_NOT_IN_GROUP", "This paper is not a candidate of the group"
            )
        if await _active_selection_for_paper(session, paper.id):
            raise ExamConflictError(
                "PAPER_FINAL_SELECTED",
                "The selected final paper cannot be detached",
            )
        history = (
            await session.execute(
                scope_select(
                    select(ExamFinalPaperSelection.id), ExamFinalPaperSelection
                ).where(ExamFinalPaperSelection.paper_id == paper.id)
            )
        ).first()
        if history is not None:
            raise ExamConflictError(
                "CANDIDATE_HAS_HISTORY",
                "A candidate with selection history cannot be detached",
            )
        if await PaperService._has_submitted_content(session, paper.id):
            raise ExamConflictError(
                "CANDIDATE_HAS_SUBMISSION",
                "A candidate with submitted content cannot be detached",
            )
        now = _now()
        assignments = (
            await session.execute(
                scope_select(select(ExamPaperAssignment), ExamPaperAssignment).where(
                    ExamPaperAssignment.paper_id == paper.id,
                    ExamPaperAssignment.status != "revoked",
                )
            )
        ).scalars().all()
        for assignment in assignments:
            assignment.status = "revoked"
            assignment.revoked_at = now
            assignment.assignment_token_hash = None
            assignment.updated_at = now
        paper.group_id = None
        paper.updated_at = now
        await session.flush()
        await _audit(
            session,
            institution_id=group.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_CANDIDATE_DETACHED",
            target_id=paper.id,
            detail={"group_id": group.id},
        )
        await session.commit()
        out = _paper_summary(paper)
        out["detached"] = True
        return out

    @staticmethod
    async def _candidates_out(
        session: AsyncSession, group: ExamPaperGroup
    ) -> list[dict[str, Any]]:
        from app.models.user import User

        papers = await CandidateService._candidate_papers(session, group.id)
        if not papers:
            return []
        paper_ids = [paper.id for paper in papers]

        assignments = list(
            (
                await session.execute(
                    scope_select(select(ExamPaperAssignment), ExamPaperAssignment).where(
                        ExamPaperAssignment.paper_id.in_(paper_ids)
                    )
                )
            ).scalars().all()
        )
        active_assignment: dict[str, ExamPaperAssignment] = {}
        for assignment in assignments:
            if assignment.status == "revoked":
                continue
            current = active_assignment.get(assignment.paper_id)
            if current is None or (assignment.created_at or _now()) > (
                current.created_at or _now()
            ):
                active_assignment[assignment.paper_id] = assignment

        versions = list(
            (
                await session.execute(
                    scope_select(select(ExamPaperVersion), ExamPaperVersion).where(
                        ExamPaperVersion.paper_id.in_(paper_ids)
                    )
                )
            ).scalars().all()
        )
        current_version: dict[str, ExamPaperVersion] = {}
        for version in versions:
            if version.is_current:
                current_version[version.paper_id] = version

        submissions = list(
            (
                await session.execute(
                    scope_select(select(ExamPaperSubmission), ExamPaperSubmission).where(
                        ExamPaperSubmission.paper_id.in_(paper_ids)
                    )
                )
            ).scalars().all()
        )
        latest_submission: dict[str, ExamPaperSubmission] = {}
        versions_by_id = {version.id: version for version in versions}
        for submission in submissions:
            current = latest_submission.get(submission.paper_id)
            if current is None:
                latest_submission[submission.paper_id] = submission
                continue
            current_version_no = versions_by_id.get(current.version_id)
            this_version_no = versions_by_id.get(submission.version_id)
            if (this_version_no.version_no if this_version_no else 0) > (
                current_version_no.version_no if current_version_no else 0
            ):
                latest_submission[submission.paper_id] = submission

        reviews = list(
            (
                await session.execute(
                    scope_select(select(ExamPaperReview), ExamPaperReview).where(
                        ExamPaperReview.paper_id.in_(paper_ids)
                    )
                )
            ).scalars().all()
        )
        review_by_version = {review.version_id: review for review in reviews}

        faculty_ids = {
            assignment.faculty_user_id for assignment in active_assignment.values()
        }
        faculty_names: dict[str, str] = {}
        faculty_emails: dict[str, str] = {}
        if faculty_ids:
            users = (
                await session.execute(
                    scope_select(select(User), User).where(User.id.in_(faculty_ids))
                )
            ).scalars().all()
            for user in users:
                faculty_names[user.id] = user.name or user.email
                faculty_emails[user.id] = user.email

        selections = list(
            (
                await session.execute(
                    scope_select(
                        select(ExamFinalPaperSelection), ExamFinalPaperSelection
                    ).where(ExamFinalPaperSelection.paper_id.in_(paper_ids))
                )
            ).scalars().all()
        )
        selection_by_paper: dict[str, ExamFinalPaperSelection] = {}
        for selection in selections:
            if selection.superseded_at is None:
                selection_by_paper[selection.paper_id] = selection

        items = []
        for paper in papers:
            assignment = active_assignment.get(paper.id)
            version = current_version.get(paper.id)
            submission = latest_submission.get(paper.id)
            submitted_version = (
                versions_by_id.get(submission.version_id) if submission else None
            )
            review = review_by_version.get(submission.version_id) if submission else None
            selection = selection_by_paper.get(paper.id)
            items.append(
                {
                    "paper_id": paper.id,
                    "group_id": group.id,
                    "examination_id": group.examination_id,
                    "paper_code": paper.paper_code,
                    "title": paper.title,
                    "subject_name": paper.subject_name,
                    "subject_code": paper.subject_code,
                    "paper_status": paper.status,
                    "current_version_no": paper.current_version_no,
                    "current_version_id": version.id if version else None,
                    "current_version_status": version.status if version else None,
                    "assignment_id": assignment.id if assignment else None,
                    "assignment_status": assignment.status if assignment else None,
                    "assigned_by": assignment.assigned_by if assignment else None,
                    "deadline_at": assignment.deadline_at.isoformat()
                    if assignment and assignment.deadline_at
                    else None,
                    "token_expires_at": assignment.token_expires_at.isoformat()
                    if assignment and assignment.token_expires_at
                    else None,
                    "instructions": assignment.instructions if assignment else None,
                    "has_assignment_token": bool(
                        assignment and assignment.assignment_token_hash
                    ),
                    "faculty_user_id": assignment.faculty_user_id if assignment else None,
                    "faculty_name": faculty_names.get(assignment.faculty_user_id)
                    if assignment
                    else None,
                    "faculty_email": faculty_emails.get(assignment.faculty_user_id)
                    if assignment
                    else None,
                    "submitted": submission is not None,
                    "submitted_version_id": submitted_version.id
                    if submitted_version
                    else None,
                    "submitted_version_no": submitted_version.version_no
                    if submitted_version
                    else None,
                    "submitted_at": submission.submitted_at.isoformat()
                    if submission and submission.submitted_at
                    else None,
                    "submission_id": submission.id if submission else None,
                    "submission_status": submission.submission_status
                    if submission
                    else None,
                    "submission_content_hash": submission.content_hash
                    if submission
                    else None,
                    "review_status": review.status if review else None,
                    "is_selected_final": selection is not None,
                    "final_selection_id": selection.id if selection else None,
                    "selected_at": selection.selected_at.isoformat()
                    if selection and selection.selected_at
                    else None,
                    "updated_at": paper.updated_at.isoformat()
                    if paper.updated_at
                    else None,
                }
            )
        return items


class FinalSelectionService:
    """Choose exactly one submitted faculty paper as the group's final paper.

    Selection stores the exact ``paper_id``, ``version_id``, ``submission_id``,
    ``assignment_id`` and faculty. Content is never merged: the row points at
    one immutable submission. Replacing the selection supersedes the previous
    row instead of deleting it, so the full decision history is preserved.
    """

    @staticmethod
    async def _group(
        session: AsyncSession, group_id: str, *, for_update: bool = False
    ) -> ExamPaperGroup:
        return await CandidateService._get_group(
            session, group_id, for_update=for_update
        )

    @staticmethod
    async def _history(
        session: AsyncSession, group_id: str
    ) -> list[ExamFinalPaperSelection]:
        return list(
            (
                await session.execute(
                    scope_select(
                        select(ExamFinalPaperSelection), ExamFinalPaperSelection
                    )
                    .where(ExamFinalPaperSelection.group_id == group_id)
                    .order_by(ExamFinalPaperSelection.selected_at.desc())
                )
            ).scalars().all()
        )

    @staticmethod
    async def get(
        session: AsyncSession, ctx: AuthContext, group_id: str
    ) -> dict[str, Any]:
        _assert_exam_branch(ctx)
        group = await FinalSelectionService._group(session, group_id)
        history = await FinalSelectionService._history(session, group.id)
        history_out = await _selections_out(session, history)
        current_out = next((item for item in history_out if item["is_active"]), None)
        return {
            "group_id": group.id,
            "current": current_out,
            "history": history_out,
        }

    @staticmethod
    async def select(
        session: AsyncSession,
        ctx: AuthContext,
        group_id: str,
        *,
        paper_id: str,
        version_id: str,
        note: str | None,
    ) -> dict[str, Any]:
        _assert_exam_branch(ctx)
        group = await FinalSelectionService._group(session, group_id, for_update=True)
        paper = await PaperService._get(session, paper_id)
        if paper.group_id != group.id:
            raise ExamValidationError(
                "PAPER_NOT_IN_GROUP",
                "The selected paper is not a candidate of this group",
            )
        if paper.status == "archived":
            raise ExamConflictError(
                "PAPER_ARCHIVED", "An archived paper cannot be selected as final"
            )
        version = (
            await session.execute(
                scope_select(select(ExamPaperVersion), ExamPaperVersion).where(
                    ExamPaperVersion.id == version_id,
                    ExamPaperVersion.paper_id == paper.id,
                )
            )
        ).scalar_one_or_none()
        if version is None:
            raise ExamNotFoundError("PAPER_VERSION_NOT_FOUND", "Version not found")
        if version.status not in ("submitted", "locked"):
            raise ExamValidationError(
                "VERSION_NOT_SUBMITTED",
                "Only a submitted paper version can be selected as final",
            )
        submission = await PaperService._submission_for_version(
            session, paper.id, version.id
        )
        if submission is None:
            raise ExamNotFoundError(
                "SUBMISSION_NOT_FOUND", "There is no submission for this version"
            )
        if (
            submission.content_hash
            and version.content_hash
            and submission.content_hash != version.content_hash
        ):
            raise ExamValidationError(
                "SUBMISSION_CONTENT_MISMATCH",
                "The submission does not match the selected version",
            )
        if not submission.assignment_id:
            raise ExamValidationError(
                "SUBMISSION_NOT_ASSIGNED",
                "The submission has no faculty assignment to select",
            )
        assignment = await AssignmentService._get(session, submission.assignment_id)
        if assignment.paper_id != paper.id:
            raise ExamValidationError(
                "ASSIGNMENT_MISMATCH",
                "The submission's assignment does not belong to this paper",
            )
        if assignment.status == "revoked":
            raise ExamValidationError(
                "ASSIGNMENT_REVOKED", "A revoked assignment cannot be selected"
            )

        history = await FinalSelectionService._history(session, group.id)
        current = next((row for row in history if row.superseded_at is None), None)
        if (
            current is not None
            and current.paper_id == paper.id
            and current.version_id == version.id
            and current.submission_id == submission.id
        ):
            history_out = await _selections_out(session, history)
            current_out = next(
                (item for item in history_out if item["id"] == current.id), None
            )
            return {
                "group_id": group.id,
                "current": current_out,
                "history": history_out,
                "created": False,
                "replaced_selection_id": None,
            }

        now = _now()
        replaced_id = None
        if current is not None:
            current.superseded_at = now
            replaced_id = current.id
            await session.flush()

        row = ExamFinalPaperSelection(
            institution_id=group.institution_id,
            group_id=group.id,
            examination_id=group.examination_id,
            subject_name=paper.subject_name,
            subject_code=paper.subject_code,
            paper_id=paper.id,
            version_id=version.id,
            submission_id=submission.id,
            assignment_id=assignment.id,
            faculty_user_id=assignment.faculty_user_id,
            selected_by=ctx.user_id,
            selected_at=now,
            note=note,
        )
        stamp_instance(row)
        session.add(row)
        await session.flush()
        await _audit(
            session,
            institution_id=group.institution_id,
            actor_id=ctx.user_id,
            action="EXAM_FINAL_PAPER_SELECTED",
            target_id=row.id,
            detail={
                "group_id": group.id,
                "paper_id": paper.id,
                "version_id": version.id,
                "submission_id": submission.id,
                "replaced_selection_id": replaced_id,
            },
        )
        await session.commit()
        history = await FinalSelectionService._history(session, group.id)
        history_out = await _selections_out(session, history)
        current_out = next((item for item in history_out if item["id"] == row.id), None)
        return {
            "group_id": group.id,
            "current": current_out,
            "history": history_out,
            "created": True,
            "replaced_selection_id": replaced_id,
        }

    @staticmethod
    async def clear(
        session: AsyncSession, ctx: AuthContext, group_id: str
    ) -> dict[str, Any]:
        """Retire the current final selection while keeping it as history."""

        _assert_exam_branch(ctx)
        group = await FinalSelectionService._group(session, group_id, for_update=True)
        history = await FinalSelectionService._history(session, group.id)
        current = next((row for row in history if row.superseded_at is None), None)
        if current is not None:
            current.superseded_at = _now()
            await session.flush()
            await _audit(
                session,
                institution_id=group.institution_id,
                actor_id=ctx.user_id,
                action="EXAM_FINAL_PAPER_SELECTION_CLEARED",
                target_id=current.id,
                detail={"group_id": group.id},
            )
            await session.commit()
            history = await FinalSelectionService._history(session, group.id)
        history_out = await _selections_out(session, history)
        return {
            "group_id": group.id,
            "current": None,
            "history": history_out,
        }


# ══════════════════════════════════════════════════════════════════════
# Serialisation helpers
# ══════════════════════════════════════════════════════════════════════


def _timestamps_match(row_value: datetime | None, supplied: str) -> bool:
    parsed = None
    try:
        parsed = datetime.fromisoformat(supplied.replace("Z", "+00:00"))
    except ValueError:
        return False
    row_aware = _as_aware(row_value)
    parsed_aware = _as_aware(parsed)
    if row_aware is None or parsed_aware is None:
        return False
    return abs((row_aware - parsed_aware).total_seconds()) < 1.0


def _document_text(content: Any) -> str:
    """Flatten a TipTap/ProseMirror document (or plain string) to its text."""

    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        parts: list[str] = []
        for key, value in content.items():
            if key == "text" and isinstance(value, str):
                parts.append(value)
            elif isinstance(value, (dict, list)):
                parts.append(_document_text(value))
        return " ".join(p for p in parts if p)
    if isinstance(content, list):
        return " ".join(_document_text(item) for item in content)
    return ""


def question_text(question: Any) -> str:
    """The question's visible text, from the prompt or the stored document."""

    prompt = getattr(question, "prompt_text", None)
    if isinstance(prompt, str) and prompt.strip():
        return prompt.strip()
    return _document_text(getattr(question, "content_json", None)).strip()


def _question_ref(question: Any) -> str | None:
    content = getattr(question, "content_json", None)
    if isinstance(content, dict):
        meta = content.get("_ia")
        if isinstance(meta, dict):
            ref = meta.get("client_ref")
            return ref if isinstance(ref, str) else None
    return None


def _parent_ref_of(question: Any) -> str | None:
    content = getattr(question, "content_json", None)
    if isinstance(content, dict):
        meta = content.get("_ia")
        if isinstance(meta, dict):
            parent = meta.get("parent_ref")
            return parent if isinstance(parent, str) and parent else None
    return None


def _parent_refs(questions: list[Any]) -> set[str]:
    """Refs that some question names as its parent.

    A parent question that only groups subquestions (a passage) may have no
    text of its own, so those refs are exempt from the non-empty rule.
    """

    refs: set[str] = set()
    for question in questions:
        content = getattr(question, "content_json", None)
        if isinstance(content, dict):
            meta = content.get("_ia")
            if isinstance(meta, dict):
                parent = meta.get("parent_ref")
                if isinstance(parent, str) and parent:
                    refs.add(parent)
    return refs


def _attempt_metadata(metadata: Any) -> dict[str, Any] | None:
    """Return an enabled attempt policy from section metadata, else ``None``."""
    if not isinstance(metadata, dict):
        return None
    attempt = metadata.get("attempt")
    if not isinstance(attempt, dict) or not attempt.get("enabled"):
        return None
    return attempt


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def effective_marks(
    questions: list[Any],
    metadata: Any = None,
    *,
    strict: bool = False,
) -> int:
    """Marks a section (or a flat question list) actually awards.

    Questions that share a ``choice_group`` are alternatives for one numbered
    question: the candidate answers exactly one, so the group contributes its
    largest alternative, never the sum. A question with subquestions is worth
    the effective total of its children.

    When the section metadata carries an enabled **attempt policy**
    ("answer any N of M"):

    * ``marks_awarded`` wins when present;
    * otherwise the award is ``answer_count × uniform marks`` and the section's
      questions must all carry the same marks;
    * a non-uniform section without ``marks_awarded`` is an error on save
      (``strict``) and falls back to the printed total on read.

    ``ATTEMPT_POLICY_INVALID`` is raised on save when the policy asks for more
    answers than there are printed questions.
    """

    refs = {
        ref
        for question in questions
        if (ref := _question_ref(question))
    }
    children: dict[str, list[Any]] = {}
    roots: list[Any] = []
    for question in questions:
        parent = _parent_ref_of(question)
        if parent and parent in refs:
            children.setdefault(parent, []).append(question)
        else:
            roots.append(question)

    def item_marks(question: Any) -> int:
        ref = _question_ref(question)
        kids = children.get(ref) if ref else None
        if kids:
            return list_marks(kids)
        return int(getattr(question, "marks", 0) or 0)

    def list_marks(items: list[Any]) -> int:
        groups: dict[str, int] = {}
        total = 0
        for question in items:
            marks = item_marks(question)
            group = getattr(question, "choice_group", None)
            if group:
                groups[group] = max(groups.get(group, 0), marks)
            else:
                total += marks
        return total + sum(groups.values())

    base = list_marks(roots)
    attempt = _attempt_metadata(metadata)
    if attempt is None:
        return base

    awarded = attempt.get("marks_awarded")
    if _is_int(awarded) and awarded >= 0:
        return awarded

    answer_count = attempt.get("answer_count")
    printed = len(roots)
    if _is_int(answer_count) and printed and answer_count > printed:
        if strict:
            raise ExamUnprocessableError(
                "ATTEMPT_POLICY_INVALID",
                f"The section asks candidates to answer {answer_count} questions "
                f"but only {printed} are printed",
            )
        answer_count = printed

    marks = [item_marks(question) for question in roots]
    if not marks:
        return 0
    uniform = marks[0]
    if any(value != uniform for value in marks):
        if strict:
            raise ExamUnprocessableError(
                "NON_UNIFORM_ATTEMPT_MARKS",
                "A section with an attempt policy must have uniform question "
                "marks, or an explicit marks_awarded total",
            )
        return base
    count = answer_count if _is_int(answer_count) and answer_count >= 0 else printed
    return count * uniform


def section_marks_map(
    sections: list[Any],
    questions: list[Any],
    *,
    strict: bool = False,
) -> tuple[dict[str, int], int]:
    """Per-section awarded marks and the paper total.

    Questions are grouped by ``section_id``; anything without a section is
    counted once at the end. This is the single authoritative calculation used
    by both the save path and the read path.
    """

    by_section: dict[Any, list[Any]] = {}
    for question in questions:
        by_section.setdefault(getattr(question, "section_id", None), []).append(question)

    awards: dict[str, int] = {}
    total = 0
    for section in sections:
        award = effective_marks(
            by_section.get(section.id, []),
            getattr(section, "metadata_json", None),
            strict=strict,
        )
        awards[section.id] = award
        total += award
    total += effective_marks(by_section.get(None, []), None, strict=strict)
    return awards, total


def _section_sort_key(section: Any) -> tuple[int, str]:
    order = getattr(section, "section_order", 0)
    return (int(order) if order is not None else 0, str(getattr(section, "id", "") or ""))


def _question_sort_key(question: Any) -> tuple[int, str]:
    order = getattr(question, "question_order", 0)
    return (int(order) if order is not None else 0, str(getattr(question, "id", "") or ""))


def _content_snapshot(sections: list[Any], questions: list[Any]) -> dict[str, Any]:
    """Freeze authored content in a deterministic order.

    The snapshot is hashed, so its serialisation must not depend on the order
    the database happened to return rows in. Sections and questions are sorted
    by their explicit order column (with the id as a tie-break) so the same
    content always produces the same bytes and therefore the same hash.
    """
    return {
        "sections": [
            {
                "id": getattr(s, "id", None),
                "title": s.title,
                "section_order": s.section_order,
                "metadata_json": getattr(s, "metadata_json", None) or {},
            }
            for s in sorted(sections, key=_section_sort_key)
        ],
        "questions": [
            {
                "id": getattr(q, "id", None),
                "question_number": q.question_number,
                "question_type": q.question_type,
                "marks": int(q.marks or 0),
                "section_id": getattr(q, "section_id", None),
                "content": q.content_json,
            }
            for q in sorted(questions, key=_question_sort_key)
        ],
    }


def _snapshot_signature(snapshot: dict[str, Any] | None) -> dict[str, Any]:
    """An order-insensitive, representation-tolerant view of a snapshot.

    Used to compare the frozen snapshot with the live version rows without
    depending on the order the database returns them in, and without treating
    an empty ``metadata_json`` stored as ``null``/omitted as a content change
    (older snapshots serialised it both ways). Every field the snapshot
    captured is still compared row by row, so a genuine edit is still caught.
    """
    snap = snapshot or {}
    sections = {
        str(s.get("id")): {
            "title": s.get("title"),
            "section_order": s.get("section_order"),
            "metadata_json": s.get("metadata_json") or {},
        }
        for s in snap.get("sections", [])
    }
    questions = {
        str(q.get("id")): {
            "question_number": q.get("question_number"),
            "question_type": q.get("question_type"),
            "marks": int(q.get("marks") or 0),
            "section_id": q.get("section_id"),
            "content": q.get("content"),
        }
        for q in snap.get("questions", [])
    }
    return {"sections": sections, "questions": questions}


def _template_out(row: ExamTemplate) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "code": row.code,
        "description": row.description,
        "design_json": row.design_json,
        "schema_version": row.schema_version,
        "is_system": bool(row.is_system),
        "branding_locked": bool(row.branding_locked),
        "status": row.status,
        "lifecycle": lifecycle_of(row),
        "deleted_at": row.deleted_at.isoformat() if row.deleted_at else None,
        "purge_after": row.purge_after.isoformat() if row.purge_after else None,
        "retention_days": row.retention_days,
        "duplicated_from_id": row.duplicated_from_id,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _asset_out(row: ExamTemplateAsset) -> dict[str, Any]:
    return {
        "id": row.id,
        "template_id": row.template_id,
        "artifact_id": row.artifact_id,
        "asset_kind": row.asset_kind,
        "label": row.label,
        "metadata_json": row.metadata_json,
    }


def _examination_out(row: Examination) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "code": row.code,
        "category": row.category,
        "academic_year": row.academic_year,
        "semester": row.semester,
        "department_id": row.department_id,
        "program_id": row.program_id,
        "section_id": row.section_id,
        "course_code": row.course_code,
        "exam_series_id": row.exam_series_id,
        "exam_session_id": row.exam_session_id,
        "starts_on": row.starts_on.isoformat() if row.starts_on else None,
        "ends_on": row.ends_on.isoformat() if row.ends_on else None,
        "status": row.status,
        "settings_json": row.settings_json,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _paper_out(paper: ExamPaper, version: ExamPaperVersion) -> dict[str, Any]:
    return {
        **_paper_summary(paper),
        "current_version": _version_out(version),
    }


def _group_out(row: ExamPaperGroup) -> dict[str, Any]:
    return {
        "id": row.id,
        "institution_id": row.institution_id,
        "examination_id": row.examination_id,
        "subject_name": row.subject_name,
        "subject_code": row.subject_code,
        "subject_key": row.subject_key,
        "template_id": row.template_id,
        "created_by": row.created_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _selection_out(row: ExamFinalPaperSelection) -> dict[str, Any]:
    return {
        "id": row.id,
        "group_id": row.group_id,
        "examination_id": row.examination_id,
        "subject_name": row.subject_name,
        "subject_code": row.subject_code,
        "paper_id": row.paper_id,
        "version_id": row.version_id,
        "submission_id": row.submission_id,
        "assignment_id": row.assignment_id,
        "faculty_user_id": row.faculty_user_id,
        "selected_by": row.selected_by,
        "selected_at": row.selected_at.isoformat() if row.selected_at else None,
        "superseded_at": row.superseded_at.isoformat() if row.superseded_at else None,
        "is_active": row.superseded_at is None,
        "note": row.note,
    }


async def _selections_out(
    session: AsyncSession, rows: list[ExamFinalPaperSelection]
) -> list[dict[str, Any]]:
    """Selection rows enriched with the paper/version/submission/faculty labels.

    The selection itself is the authoritative reference; these joins are for
    display only and never re-derive which paper was chosen.
    """

    from app.models.user import User

    if not rows:
        return []
    papers = {
        row.id: row
        for row in (
            await session.execute(
                scope_select(select(ExamPaper), ExamPaper).where(
                    ExamPaper.id.in_({item.paper_id for item in rows})
                )
            )
        ).scalars().all()
    }
    versions = {
        row.id: row
        for row in (
            await session.execute(
                scope_select(select(ExamPaperVersion), ExamPaperVersion).where(
                    ExamPaperVersion.id.in_({item.version_id for item in rows})
                )
            )
        ).scalars().all()
    }
    submissions = {
        row.id: row
        for row in (
            await session.execute(
                scope_select(
                    select(ExamPaperSubmission), ExamPaperSubmission
                ).where(
                    ExamPaperSubmission.id.in_({item.submission_id for item in rows})
                )
            )
        ).scalars().all()
    }
    assignments = {
        row.id: row
        for row in (
            await session.execute(
                scope_select(
                    select(ExamPaperAssignment), ExamPaperAssignment
                ).where(
                    ExamPaperAssignment.id.in_({item.assignment_id for item in rows})
                )
            )
        ).scalars().all()
    }
    user_ids = {item.faculty_user_id for item in rows} | {
        item.selected_by for item in rows if item.selected_by
    }
    users = {
        row.id: row
        for row in (
            await session.execute(
                scope_select(select(User), User).where(User.id.in_(user_ids))
            )
        ).scalars().all()
    }

    out: list[dict[str, Any]] = []
    for row in rows:
        item = _selection_out(row)
        paper = papers.get(row.paper_id)
        version = versions.get(row.version_id)
        submission = submissions.get(row.submission_id)
        assignment = assignments.get(row.assignment_id)
        faculty = users.get(row.faculty_user_id)
        selector = users.get(row.selected_by) if row.selected_by else None
        item.update(
            {
                "paper_code": paper.paper_code if paper else None,
                "paper_title": paper.title if paper else None,
                "paper_status": paper.status if paper else None,
                "version_no": version.version_no if version else None,
                "version_status": version.status if version else None,
                "content_hash": version.content_hash if version else None,
                "submission_status": submission.submission_status
                if submission
                else None,
                "submission_content_hash": submission.content_hash
                if submission
                else None,
                "submitted_at": submission.submitted_at.isoformat()
                if submission and submission.submitted_at
                else None,
                "assignment_status": assignment.status if assignment else None,
                "faculty_name": (faculty.name or faculty.email) if faculty else None,
                "faculty_email": faculty.email if faculty else None,
                "selected_by_name": (selector.name or selector.email)
                if selector
                else None,
            }
        )
        out.append(item)
    return out


def _paper_summary(row: ExamPaper) -> dict[str, Any]:
    return {
        "id": row.id,
        "paper_code": row.paper_code,
        "title": row.title,
        "subject_name": row.subject_name,
        "subject_code": row.subject_code,
        "examination_id": row.examination_id,
        "template_id": row.template_id,
        "status": row.status,
        "current_version_no": row.current_version_no,
        "paper_size": row.paper_size,
        "orientation": row.orientation,
        "print_sides": row.print_sides,
        "branding_locked": bool(row.branding_locked),
        "lifecycle": lifecycle_of(row),
        "deleted_at": row.deleted_at.isoformat() if row.deleted_at else None,
        "purge_after": row.purge_after.isoformat() if row.purge_after else None,
        "retention_days": row.retention_days,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _version_out(row: ExamPaperVersion) -> dict[str, Any]:
    return {
        "id": row.id,
        "paper_id": row.paper_id,
        "version_no": row.version_no,
        "version_label": row.version_label,
        "status": row.status,
        "is_current": bool(row.is_current),
        "previous_version_id": row.previous_version_id,
        "content_hash": row.content_hash,
        "change_summary": row.change_summary,
        "submitted_at": row.submitted_at.isoformat() if row.submitted_at else None,
        "locked_at": row.locked_at.isoformat() if row.locked_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _section_out(
    row: ExamPaperSection, marks_total: int | None = None
) -> dict[str, Any]:
    return {
        "id": row.id,
        "paper_version_id": row.paper_version_id,
        "parent_section_id": row.parent_section_id,
        "section_order": row.section_order,
        "title": row.title,
        "instructions": row.instructions,
        "marks_total": row.marks_total if marks_total is None else marks_total,
        "metadata_json": row.metadata_json or {},
    }


def _question_out(row: ExamPaperQuestion) -> dict[str, Any]:
    return {
        "id": row.id,
        "paper_version_id": row.paper_version_id,
        "section_id": row.section_id,
        "question_order": row.question_order,
        "question_number": row.question_number,
        "question_type": row.question_type,
        "content_json": row.content_json,
        "prompt_text": row.prompt_text,
        "options_json": row.options_json,
        "answer_json": row.answer_json,
        "marks": row.marks,
        "difficulty": row.difficulty,
        "choice_group": row.choice_group,
        "choice_label": row.choice_label,
        "syllabus_unit_id": row.syllabus_unit_id,
        "course_outcome_id": row.course_outcome_id,
    }


async def _paper_context(
    session: AsyncSession, paper_ids: set[str]
) -> dict[str, dict[str, Any]]:
    """Paper and examination labels for assignment rows, tenant-scoped.

    Deduplicated in two bulk queries so a list of assignments never triggers a
    query per row. Missing papers are simply absent from the map.
    """

    if not paper_ids:
        return {}
    papers = (
        await session.execute(
            scope_select(select(ExamPaper), ExamPaper).where(ExamPaper.id.in_(paper_ids))
        )
    ).scalars().all()
    examination_ids = {paper.examination_id for paper in papers}
    names: dict[str, str] = {}
    if examination_ids:
        examinations = (
            await session.execute(
                scope_select(select(Examination), Examination).where(
                    Examination.id.in_(examination_ids)
                )
            )
        ).scalars().all()
        names = {exam.id: exam.name for exam in examinations}
    return {
        paper.id: {
            "paper_title": paper.title,
            "paper_code": paper.paper_code,
            "subject_name": paper.subject_name,
            "subject_code": paper.subject_code,
            "examination_id": paper.examination_id,
            "examination_name": names.get(paper.examination_id),
            "paper_status": paper.status,
            "current_version_no": paper.current_version_no,
        }
        for paper in papers
    }


def _submission_out(row: ExamPaperSubmission) -> dict[str, Any]:
    """Submission metadata. Never includes the frozen question content."""

    return {
        "id": row.id,
        "paper_id": row.paper_id,
        "version_id": row.version_id,
        "assignment_id": row.assignment_id,
        "submitted_by": row.submitted_by,
        "submission_status": row.submission_status,
        "content_hash": row.content_hash,
        "submitted_at": row.submitted_at.isoformat() if row.submitted_at else None,
    }


async def _submission_context(
    session: AsyncSession, paper_ids: set[str]
) -> dict[str, dict[str, Any]]:
    """Map assignment_id -> latest submission metadata for the given papers."""

    if not paper_ids:
        return {}
    rows = (
        await session.execute(
            scope_select(select(ExamPaperSubmission), ExamPaperSubmission).where(
                ExamPaperSubmission.paper_id.in_(paper_ids)
            )
        )
    ).scalars().all()
    version_ids = {row.version_id for row in rows}
    version_nos: dict[str, int] = {}
    if version_ids:
        versions = (
            await session.execute(
                scope_select(select(ExamPaperVersion), ExamPaperVersion).where(
                    ExamPaperVersion.id.in_(version_ids)
                )
            )
        ).scalars().all()
        version_nos = {version.id: version.version_no for version in versions}

    review_status: dict[str, str] = {}
    if version_ids:
        reviews = (
            await session.execute(
                scope_select(select(ExamPaperReview), ExamPaperReview).where(
                    ExamPaperReview.version_id.in_(version_ids)
                )
            )
        ).scalars().all()
        review_status = {review.version_id: review.status for review in reviews}

    context: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not row.assignment_id:
            continue
        version_no = version_nos.get(row.version_id)
        existing = context.get(row.assignment_id)
        # Keep the highest submitted version per assignment so a reopened and
        # resubmitted paper reports its latest submission, not an arbitrary one.
        if existing is not None and (version_no or 0) < (existing.get("version_no") or 0):
            continue
        context[row.assignment_id] = {
            "submission_id": row.id,
            "submission_status": row.submission_status,
            "submitted_at": row.submitted_at.isoformat() if row.submitted_at else None,
            "version_no": version_no,
            "review_status": review_status.get(row.version_id),
        }
    return context


def _assignment_out(row: ExamPaperAssignment) -> dict[str, Any]:
    return {
        "id": row.id,
        "paper_id": row.paper_id,
        "faculty_user_id": row.faculty_user_id,
        "assigned_by": row.assigned_by,
        "status": row.status,
        "deadline_at": row.deadline_at.isoformat() if row.deadline_at else None,
        "token_expires_at": row.token_expires_at.isoformat() if row.token_expires_at else None,
        "revoked_at": row.revoked_at.isoformat() if row.revoked_at else None,
        "instructions": row.instructions,
        "has_token": row.assignment_token_hash is not None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _validate_exam_dates(starts_on: Any, ends_on: Any) -> None:
    if starts_on is not None and ends_on is not None and ends_on < starts_on:
        raise ExamValidationError("INVALID_DATE_RANGE", "ends_on cannot precede starts_on")


class ExamSetupService:
    """Read-only lookups that populate the examination setup form.

    The examination branch does not hold the admin-console permissions that
    gate ``/api/v2/admin/*`` (``report:view``/``room:view``), so these small
    scoped reads live under the examination module gate. Every query goes
    through ``scope_select`` so a campus only ever sees its own rows.
    """

    @staticmethod
    async def categories(session: AsyncSession, *, ctx: AuthContext) -> dict[str, Any]:
        """The examination categories this institution may choose from.

        The audience is derived from the institution's own
        ``institution_type`` (never a client input), so a school tenant is
        offered school categories and a college/university tenant is offered
        higher-education categories. ``all_categories`` carries the full
        vocabulary, legacy values included, so the console can render a label
        for an examination that predates the current list.
        """
        institution_type = (
            await session.execute(
                select(Institution.institution_type).where(
                    Institution.id == ctx.institution_id
                )
            )
        ).scalar_one_or_none()
        offered = categories_for_institution_type(institution_type)
        return {
            "institution_type": institution_type,
            "audience": exam_audience_for_institution_type(institution_type),
            "categories": [
                {"value": option.value, "label": option.label} for option in offered
            ],
            "all_categories": [
                {"value": option.value, "label": option.label}
                for option in all_exam_category_options()
            ],
        }

    @staticmethod
    async def departments(session: AsyncSession) -> list[dict[str, Any]]:
        stmt = scope_select(select(Department), Department).order_by(Department.name)
        rows = (await session.execute(stmt)).scalars().all()
        return [{"id": row.id, "name": row.name, "code": row.code} for row in rows]

    @staticmethod
    async def programs(
        session: AsyncSession, *, department_id: str | None = None
    ) -> list[dict[str, Any]]:
        stmt = scope_select(select(Program), Program)
        if department_id:
            stmt = stmt.where(Program.department_id == department_id)
        stmt = stmt.order_by(Program.name)
        rows = (await session.execute(stmt)).scalars().all()
        return [
            {
                "id": row.id,
                "name": row.name,
                "code": row.code,
                "department_id": row.department_id,
            }
            for row in rows
        ]

    @staticmethod
    async def sections(
        session: AsyncSession,
        *,
        academic_year: str | None = None,
        semester: str | None = None,
        department_id: str | None = None,
    ) -> list[dict[str, Any]]:
        stmt = scope_select(
            select(Section, Program.department_id), Section
        ).outerjoin(Program, Section.program_id == Program.id)
        if academic_year:
            stmt = stmt.where(Section.academic_year == academic_year)
        if semester:
            stmt = stmt.where(Section.semester == semester)
        if department_id:
            stmt = stmt.where(Program.department_id == department_id)
        stmt = stmt.order_by(Section.name)
        rows = (await session.execute(stmt)).all()
        return [
            {
                "id": section.id,
                "name": section.name,
                "program_id": section.program_id,
                "academic_year": section.academic_year,
                "semester": section.semester,
                "department_id": department_id_value,
            }
            for section, department_id_value in rows
        ]

    @staticmethod
    async def subjects(
        session: AsyncSession, *, department_id: str | None = None
    ) -> list[dict[str, Any]]:
        stmt = (
            scope_select(
                select(Course, Department.name.label("department_name")), Course
            )
            .outerjoin(Department, Course.department_id == Department.id)
            .where(Course.deleted_at.is_(None))
        )
        if department_id:
            stmt = stmt.where(Course.department_id == department_id)
        stmt = stmt.order_by(Course.code)
        rows = (await session.execute(stmt)).all()
        return [
            {
                "id": row.Course.code,
                "subject_name": row.Course.name,
                "subject_code": row.Course.code,
                "department_id": row.Course.department_id,
                "department": row.department_name,
                "regulation": row.Course.regulation_code,
            }
            for row in rows
        ]


__all__ = [
    "AssignmentService",
    "ExaminationService",
    "ExamSetupService",
    "PaperService",
    "PdfService",
    "ReviewService",
    "TemplateService",
    "canonical_hash",
    "hash_assignment_token",
]
