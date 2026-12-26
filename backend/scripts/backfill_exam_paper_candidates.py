#!/usr/bin/env python
"""Backfill examination paper candidate groups and split shared assignments.

Phase 2 of the Examination Branch candidate-paper workflow.

What it does
------------
1. Groups every paper by ``(institution, examination, subject_key)`` using the
   shared :func:`app.models.exam_management.normalise_subject_key` helper
   (subject code first, normalised subject name otherwise).
2. Creates the missing ``ExamPaperGroup`` rows and links each paper to its
   group.
3. Finds papers that still carry more than one **non-revoked** faculty
   assignment. The earliest assignment stays on the original paper; every
   additional assignment gets its own independent candidate paper, its own
   draft version, and the existing assignment row is re-pointed at that
   candidate (token hash, expiry, deadline, instructions, status,
   ``assigned_by`` and ``created_at`` are preserved exactly).
4. Clones only a **branch-authored unsubmitted draft** into a candidate.
   Submitted/locked versions, submissions, reviews and faculty-authored
   drafts are never copied; those candidates get an empty v1 draft.

Safety
------
* ``--dry-run`` (the default) performs no writes and prints the full plan.
* ``--apply`` is the explicit execution mode and is all-or-nothing: the plan,
  the writes and the integrity verification share one transaction.
* Idempotent. Re-running after a successful apply finds existing groups,
  already-linked papers and at most one non-revoked assignment per paper, so
  it plans zero changes and writes nothing.
* No paper, version, section, question, assignment, submission, review or PDF
  is deleted or rewritten, apart from re-pointing the split assignment to its
  new candidate paper and stamping ``group_id`` on papers.

Usage (from ``backend/``)::

    DATABASE_URL=postgresql+asyncpg://... venv/bin/python \
        -m scripts.backfill_exam_paper_candidates --dry-run

    DATABASE_URL=postgresql+asyncpg://... venv/bin/python \
        -m scripts.backfill_exam_paper_candidates --apply
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import hashlib
import json
import logging
import os
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logger = logging.getLogger("backfill_exam_paper_candidates")

#: Roles whose authored draft belongs to one person and must not be copied to
#: another faculty member's candidate. Anything else (branch/admin) is a shared
#: starting draft and may be cloned.
FACULTY_ROLES = frozenset({"faculty", "hod"})


def _now() -> datetime:
    return datetime.now(UTC)


def _version_label(paper_code: str, version_no: int) -> str:
    return f"{paper_code}-V{version_no}"


def _candidate_code(source_paper_id: str, assignment_id: str, attempt: int = 0) -> str:
    """Deterministic Paper ID for a split candidate.

    Deterministic so a dry-run report and a later apply agree, and so a
    re-run proposes the same identifier. Collisions are re-salted by
    ``attempt``.
    """

    material = f"{source_paper_id}:{assignment_id}:{attempt}".encode()
    return "EXM-" + hashlib.sha256(material).hexdigest()[:8].upper()


@dataclass
class GroupPlan:
    institution_id: str
    examination_id: str
    subject_name: str
    subject_code: str | None
    subject_key: str
    template_id: str
    created_by: str | None
    existing: object | None
    papers: list = field(default_factory=list)
    created: bool = False

    @property
    def action(self) -> str:
        return "reuse" if self.existing is not None and not self.created else "create"


@dataclass
class LinkPlan:
    paper: object
    group: GroupPlan
    original_updated_at: datetime | None


@dataclass
class SplitPlan:
    source: object
    keep: object
    move: object
    group: GroupPlan
    candidate_code: str
    clone: bool
    clone_reason: str
    source_version: object | None
    section_count: int
    question_count: int
    #: Assignment metadata captured before the move, used by verification.
    move_snapshot: dict = field(default_factory=dict)


@dataclass
class Plan:
    groups: list[GroupPlan] = field(default_factory=list)
    links: list[LinkPlan] = field(default_factory=list)
    splits: list[SplitPlan] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    counts_before: dict = field(default_factory=dict)
    #: Primary keys present before the write. Verification asserts every one
    #: still exists afterwards, so a backfill can never silently drop a row.
    snapshot_ids: dict[str, set] = field(default_factory=dict)
    institutions: list[str] = field(default_factory=list)


# ── Planning ───────────────────────────────────────────────────────────────


async def _counts(session) -> dict[str, int]:
    from sqlalchemy import func, select

    from app.models.exam_management import (
        ExamFinalPaperSelection,
        ExamPaper,
        ExamPaperAssignment,
        ExamPaperGroup,
        ExamPaperPdf,
        ExamPaperQuestion,
        ExamPaperReview,
        ExamPaperSection,
        ExamPaperSubmission,
        ExamPaperVersion,
    )

    async def one(model) -> int:
        return int(
            (await session.execute(select(func.count()).select_from(model))).scalar_one()
        )

    return {
        "papers": await one(ExamPaper),
        "groups": await one(ExamPaperGroup),
        "versions": await one(ExamPaperVersion),
        "sections": await one(ExamPaperSection),
        "questions": await one(ExamPaperQuestion),
        "assignments": await one(ExamPaperAssignment),
        "submissions": await one(ExamPaperSubmission),
        "reviews": await one(ExamPaperReview),
        "pdfs": await one(ExamPaperPdf),
        "selections": await one(ExamFinalPaperSelection),
    }


async def _snapshot_ids(session) -> dict[str, set]:
    """Every primary key that must survive the backfill unchanged."""

    from sqlalchemy import select

    from app.models.exam_management import (
        ExamFinalPaperSelection,
        ExamPaper,
        ExamPaperAssignment,
        ExamPaperGroup,
        ExamPaperPdf,
        ExamPaperQuestion,
        ExamPaperReview,
        ExamPaperSection,
        ExamPaperSubmission,
        ExamPaperVersion,
    )

    models = {
        "papers": ExamPaper,
        "groups": ExamPaperGroup,
        "versions": ExamPaperVersion,
        "sections": ExamPaperSection,
        "questions": ExamPaperQuestion,
        "assignments": ExamPaperAssignment,
        "submissions": ExamPaperSubmission,
        "reviews": ExamPaperReview,
        "pdfs": ExamPaperPdf,
        "selections": ExamFinalPaperSelection,
    }
    return {
        key: {row[0] for row in (await session.execute(select(model.id))).all()}
        for key, model in models.items()
    }


def _current_version(versions: list) -> object | None:
    current = [v for v in versions if getattr(v, "is_current", False)]
    if current:
        return current[0]
    if not versions:
        return None
    return max(versions, key=lambda v: v.version_no)


def _is_cloneable_draft(version, paper, role_by_user: dict[str, str]) -> tuple[bool, str]:
    """Return (clone?, reason) for a source paper's current version."""

    if version is None:
        return False, "empty draft: source has no version"
    if version.status != "draft":
        return False, f"empty draft: source version is {version.status}"
    if getattr(paper, "status", None) in ("locked", "submitted"):
        return False, f"empty draft: source paper is {paper.status}"

    author = version.created_by or getattr(paper, "created_by", None)
    if not author:
        return False, "empty draft: draft author is unknown"
    role = role_by_user.get(author)
    if role in FACULTY_ROLES:
        return False, "empty draft: source draft is faculty-authored"
    if role is None:
        return False, "empty draft: draft author role is unknown"
    return True, "clone: branch-authored unsubmitted draft"


#: Assignment columns that must survive the move to a candidate paper
#: byte-for-byte. ``paper_id`` is excluded because the move is the point.
ASSIGNMENT_PRESERVED_FIELDS = (
    "institution_id",
    "faculty_user_id",
    "assigned_by",
    "status",
    "assignment_token_hash",
    "token_expires_at",
    "deadline_at",
    "instructions",
    "created_at",
    "revoked_at",
)


def _assignment_snapshot(assignment) -> dict:
    return {name: getattr(assignment, name) for name in ASSIGNMENT_PRESERVED_FIELDS}


async def build_plan(session, *, institution_ids: list[str] | None = None) -> Plan:
    from sqlalchemy import select

    from app.models.exam_management import (
        ExamPaper,
        ExamPaperAssignment,
        ExamPaperGroup,
        ExamPaperQuestion,
        ExamPaperSection,
        ExamPaperVersion,
        normalise_subject_key,
    )
    from app.models.user import User

    plan = Plan()
    plan.counts_before = await _counts(session)
    plan.snapshot_ids = await _snapshot_ids(session)

    paper_stmt = select(ExamPaper).order_by(ExamPaper.created_at, ExamPaper.id)
    if institution_ids:
        paper_stmt = paper_stmt.where(ExamPaper.institution_id.in_(institution_ids))
    papers = list((await session.execute(paper_stmt)).scalars().all())
    if not papers:
        return plan

    institution_ids_found = sorted({p.institution_id for p in papers})
    plan.institutions = institution_ids_found

    paper_ids = [p.id for p in papers]
    exam_ids = sorted({p.examination_id for p in papers})

    assignment_stmt = (
        select(ExamPaperAssignment)
        .where(ExamPaperAssignment.paper_id.in_(paper_ids))
        .order_by(ExamPaperAssignment.created_at, ExamPaperAssignment.id)
    )
    assignments = list((await session.execute(assignment_stmt)).scalars().all())
    versions = list(
        (
            await session.execute(
                select(ExamPaperVersion)
                .where(ExamPaperVersion.paper_id.in_(paper_ids))
                .order_by(ExamPaperVersion.paper_id, ExamPaperVersion.version_no)
            )
        ).scalars().all()
    )
    existing_groups = list(
        (
            await session.execute(
                select(ExamPaperGroup).where(
                    ExamPaperGroup.institution_id.in_(institution_ids_found),
                    ExamPaperGroup.examination_id.in_(exam_ids),
                )
            )
        ).scalars().all()
    )

    section_counts: dict[str, int] = defaultdict(int)
    question_counts: dict[str, int] = defaultdict(int)
    if versions:
        version_ids = [v.id for v in versions]
        for row in (
            await session.execute(
                select(ExamPaperSection.paper_version_id).where(
                    ExamPaperSection.paper_version_id.in_(version_ids)
                )
            )
        ).all():
            section_counts[row[0]] += 1
        for row in (
            await session.execute(
                select(ExamPaperQuestion.paper_version_id).where(
                    ExamPaperQuestion.paper_version_id.in_(version_ids)
                )
            )
        ).all():
            question_counts[row[0]] += 1

    user_ids = {
        a.faculty_user_id for a in assignments
    } | {v.created_by for v in versions if v.created_by} | {
        p.created_by for p in papers if p.created_by
    }
    role_by_user = {}
    if user_ids:
        for user in (
            await session.execute(select(User).where(User.id.in_(user_ids)))
        ).scalars().all():
            role_by_user[user.id] = user.role

    versions_by_paper: dict[str, list] = defaultdict(list)
    for version in versions:
        versions_by_paper[version.paper_id].append(version)
    assignments_by_paper: dict[str, list] = defaultdict(list)
    for assignment in assignments:
        assignments_by_paper[assignment.paper_id].append(assignment)

    existing_by_key = {
        (g.institution_id, g.examination_id, g.subject_key): g for g in existing_groups
    }

    # ── Group papers by subject ────────────────────────────────────────────
    grouped: dict[tuple[str, str, str], list] = defaultdict(list)
    for paper in papers:
        try:
            key = normalise_subject_key(paper.subject_name, paper.subject_code)
        except ValueError as exc:
            raise SystemExit(
                f"paper {paper.paper_code} ({paper.id}) has no usable subject: {exc}"
            ) from exc
        grouped[(paper.institution_id, paper.examination_id, key)].append(paper)

    group_by_paper: dict[str, GroupPlan] = {}
    for (institution_id, examination_id, subject_key), group_papers in sorted(
        grouped.items()
    ):
        first = group_papers[0]
        existing = existing_by_key.get((institution_id, examination_id, subject_key))
        group = GroupPlan(
            institution_id=institution_id,
            examination_id=examination_id,
            subject_name=first.subject_name,
            subject_code=first.subject_code,
            subject_key=subject_key,
            template_id=first.template_id,
            created_by=first.created_by,
            existing=existing,
            papers=group_papers,
        )
        plan.groups.append(group)
        for paper in group_papers:
            group_by_paper[paper.id] = group

            if paper.group_id:
                if existing is not None and paper.group_id != existing.id:
                    raise SystemExit(
                        f"paper {paper.paper_code} points at group {paper.group_id} "
                        f"but {subject_key!r} resolves to {existing.id}"
                    )
                if existing is None:
                    # A group_id without a matching row is a foreign-key
                    # violation waiting to happen; fail loudly.
                    raise SystemExit(
                        f"paper {paper.paper_code} references unknown group {paper.group_id}"
                    )
            else:
                plan.links.append(
                    LinkPlan(
                        paper=paper,
                        group=group,
                        original_updated_at=getattr(paper, "updated_at", None),
                    )
                )

    # ── Plan the assignment splits ─────────────────────────────────────────
    reserved_codes = {p.paper_code for p in papers}
    for paper in papers:
        active = [
            a
            for a in assignments_by_paper.get(paper.id, [])
            if a.status != "revoked"
        ]
        if len(active) <= 1:
            continue

        keep = active[0]
        current = _current_version(versions_by_paper.get(paper.id, []))
        clone, reason = _is_cloneable_draft(current, paper, role_by_user)
        group = group_by_paper[paper.id]

        for move in active[1:]:
            attempt = 0
            code = _candidate_code(paper.id, move.id)
            while code in reserved_codes:
                attempt += 1
                code = _candidate_code(paper.id, move.id, attempt)
            reserved_codes.add(code)

            plan.splits.append(
                SplitPlan(
                    source=paper,
                    keep=keep,
                    move=move,
                    group=group,
                    candidate_code=code,
                    clone=clone,
                    clone_reason=reason,
                    source_version=current,
                    section_count=section_counts.get(current.id, 0) if current else 0,
                    question_count=question_counts.get(current.id, 0) if current else 0,
                    move_snapshot=_assignment_snapshot(move),
                )
            )

    if len(plan.splits) > 0:
        plan.warnings.append(
            f"{len(plan.splits)} shared paper assignment(s) will move to independent candidates"
        )
    return plan


# ── Applying ───────────────────────────────────────────────────────────────


async def _create_group(session, group: GroupPlan):
    from app.models.exam_management import ExamPaperGroup

    now = _now()
    row = ExamPaperGroup(
        institution_id=group.institution_id,
        examination_id=group.examination_id,
        subject_name=group.subject_name,
        subject_code=group.subject_code,
        subject_key=group.subject_key,
        template_id=group.template_id,
        created_by=group.created_by,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    await session.flush()
    group.existing = row
    group.created = True
    return row


async def _create_candidate(session, split: SplitPlan) -> object:
    from sqlalchemy import select

    from app.models.exam_management import (
        ExamPaper,
        ExamPaperAssignment,
        ExamPaperQuestion,
        ExamPaperSection,
        ExamPaperVersion,
    )

    source = split.source
    now = _now()
    # A cloned branch draft stays attributed to whoever authored it. An empty
    # candidate belongs to the faculty member whose assignment moved to it.
    if split.clone:
        owner_id = getattr(split.source_version, "created_by", None) or source.created_by
    else:
        owner_id = split.move.faculty_user_id
    candidate = ExamPaper(
        institution_id=source.institution_id,
        examination_id=source.examination_id,
        template_id=source.template_id,
        group_id=split.group.existing.id if split.group.existing else None,
        paper_code=split.candidate_code,
        title=source.title,
        subject_name=source.subject_name,
        subject_code=source.subject_code,
        status="assigned",
        current_version_no=1,
        paper_size=source.paper_size,
        orientation=source.orientation,
        print_sides=source.print_sides,
        branding_locked=bool(source.branding_locked),
        created_by=owner_id,
        created_at=now,
        updated_at=now,
    )
    session.add(candidate)
    await session.flush()

    version = ExamPaperVersion(
        institution_id=source.institution_id,
        paper_id=candidate.id,
        version_no=1,
        version_label=_version_label(candidate.paper_code, 1),
        status="draft",
        is_current=True,
        created_by=owner_id,
        created_at=now,
    )

    if split.clone and split.source_version is not None:
        if split.source_version.content_snapshot is not None:
            version.content_snapshot = copy.deepcopy(split.source_version.content_snapshot)
        if split.source_version.content_hash is not None:
            version.content_hash = split.source_version.content_hash

    session.add(version)
    await session.flush()

    if split.clone and split.source_version is not None:
        old_sections = list(
            (
                await session.execute(
                    select(ExamPaperSection)
                    .where(ExamPaperSection.paper_version_id == split.source_version.id)
                    .order_by(ExamPaperSection.section_order)
                )
            ).scalars().all()
        )
        section_map: dict[str, ExamPaperSection] = {}
        for old in old_sections:
            new = ExamPaperSection(
                institution_id=old.institution_id,
                paper_version_id=version.id,
                parent_section_id=None,
                section_order=old.section_order,
                title=old.title,
                instructions=old.instructions,
                marks_total=old.marks_total,
                metadata_json=copy.deepcopy(old.metadata_json or {}),
                created_at=now,
                updated_at=now,
            )
            session.add(new)
            await session.flush()
            section_map[old.id] = new
        for old in old_sections:
            if old.parent_section_id and old.parent_section_id in section_map:
                section_map[old.id].parent_section_id = section_map[old.parent_section_id].id

        old_questions = list(
            (
                await session.execute(
                    select(ExamPaperQuestion)
                    .where(ExamPaperQuestion.paper_version_id == split.source_version.id)
                    .order_by(ExamPaperQuestion.question_order)
                )
            ).scalars().all()
        )
        for old in old_questions:
            kwargs = {
                "institution_id": old.institution_id,
                "paper_version_id": version.id,
                "section_id": section_map[old.section_id].id
                if old.section_id and old.section_id in section_map
                else None,
                "question_order": old.question_order,
                "question_number": old.question_number,
                "question_type": old.question_type,
                "content_json": copy.deepcopy(old.content_json or {}),
                "prompt_text": old.prompt_text,
                "marks": old.marks,
                "difficulty": old.difficulty,
                "choice_group": old.choice_group,
                "choice_label": old.choice_label,
                "syllabus_unit_id": old.syllabus_unit_id,
                "course_outcome_id": old.course_outcome_id,
                "created_at": now,
                "updated_at": now,
            }
            # Leave nullable JSON columns as SQL NULL when the source had no
            # value; assigning ``None`` would store JSON ``null`` instead.
            if old.options_json is not None:
                kwargs["options_json"] = copy.deepcopy(old.options_json)
            if old.answer_json is not None:
                kwargs["answer_json"] = copy.deepcopy(old.answer_json)
            session.add(ExamPaperQuestion(**kwargs))
        await session.flush()

    # Re-point the assignment, preserving every field except the paper link
    # and the row's own updated_at.
    assignment: ExamPaperAssignment = split.move
    assignment.paper_id = candidate.id
    assignment.updated_at = now
    await session.flush()
    return candidate


async def apply_plan(session, plan: Plan) -> None:
    for group in plan.groups:
        if group.existing is None:
            await _create_group(session, group)

    for link in plan.links:
        link.paper.group_id = link.group.existing.id
        # Keep the paper's historical "Updated" timestamp; a backfill is not
        # a user edit.
        if link.original_updated_at is not None:
            link.paper.updated_at = link.original_updated_at
    await session.flush()

    for split in plan.splits:
        await _create_candidate(session, split)
    await session.flush()


# ── Verification ───────────────────────────────────────────────────────────


async def verify_plan(session, plan: Plan) -> dict:
    """Assert the invariants in the live transaction. Raises on violation."""

    from sqlalchemy import func, select

    from app.models.exam_management import (
        ExamPaper,
        ExamPaperAssignment,
        ExamPaperGroup,
        ExamPaperQuestion,
        ExamPaperSection,
        ExamPaperSubmission,
        ExamPaperVersion,
        normalise_subject_key,
    )

    after = await _counts(session)
    expected = dict(plan.counts_before)
    expected["papers"] += len(plan.splits)
    expected["groups"] += sum(1 for g in plan.groups if g.created)
    expected["versions"] += len(plan.splits)
    expected["sections"] += sum(s.section_count for s in plan.splits if s.clone)
    expected["questions"] += sum(s.question_count for s in plan.splits if s.clone)
    # Nothing else may move.
    for key in ("assignments", "submissions", "reviews", "pdfs", "selections"):
        expected[key] = plan.counts_before[key]

    problems: list[str] = []
    for key, value in expected.items():
        if after.get(key) != value:
            problems.append(f"{key}: expected {value}, found {after.get(key)}")

    # Nothing may disappear. Counts can stay equal while one row replaces
    # another; comparing identities rules that out.
    after_ids = await _snapshot_ids(session)
    for key, before_ids in plan.snapshot_ids.items():
        missing = before_ids - after_ids.get(key, set())
        if missing:
            problems.append(
                f"{key}: {len(missing)} pre-existing row(s) disappeared "
                f"({sorted(missing)[:3]}...)"
            )

    institution_ids = plan.institutions
    # Every paper in scope must be linked to a group.
    papers = list(
        (
            await session.execute(
                select(ExamPaper).where(ExamPaper.institution_id.in_(institution_ids))
            )
        ).scalars().all()
    )
    groups = {
        g.id: g
        for g in (
            await session.execute(
                select(ExamPaperGroup).where(
                    ExamPaperGroup.institution_id.in_(institution_ids)
                )
            )
        ).scalars().all()
    }
    for paper in papers:
        if not paper.group_id:
            problems.append(f"paper {paper.paper_code} has no group")
            continue
        group = groups.get(paper.group_id)
        if group is None:
            problems.append(f"paper {paper.paper_code} references missing group")
            continue
        expected_key = normalise_subject_key(paper.subject_name, paper.subject_code)
        if (
            group.institution_id != paper.institution_id
            or group.examination_id != paper.examination_id
            or group.subject_key != expected_key
        ):
            problems.append(f"paper {paper.paper_code} is in the wrong group")

    # At most one non-revoked assignment per paper and every active assignment
    # lives on a grouped paper.
    assignments = list(
        (
            await session.execute(
                select(ExamPaperAssignment).where(
                    ExamPaperAssignment.institution_id.in_(institution_ids)
                )
            )
        ).scalars().all()
    )
    active_by_paper: dict[str, int] = defaultdict(int)
    for assignment in assignments:
        if assignment.status == "revoked":
            continue
        active_by_paper[assignment.paper_id] += 1
    for paper_id, count in active_by_paper.items():
        if count > 1:
            problems.append(f"paper {paper_id} still has {count} active assignments")

    # No submitted content was cloned: every new version is a draft with no
    # submission, and a non-cloned candidate carries no content.
    for split in plan.splits:
        candidate = (
            await session.execute(
                select(ExamPaper).where(ExamPaper.paper_code == split.candidate_code)
            )
        ).scalar_one_or_none()
        if candidate is None:
            problems.append(f"candidate {split.candidate_code} was not created")
            continue
        version = (
            await session.execute(
                select(ExamPaperVersion).where(
                    ExamPaperVersion.paper_id == candidate.id,
                    ExamPaperVersion.is_current.is_(True),
                )
            )
        ).scalar_one_or_none()
        if version is None or version.status != "draft":
            problems.append(f"candidate {split.candidate_code} has no draft version")
            continue
        submissions = int(
            (
                await session.execute(
                    select(func.count()).select_from(ExamPaperSubmission).where(
                        ExamPaperSubmission.version_id == version.id
                    )
                )
            ).scalar_one()
        )
        if submissions:
            problems.append(f"candidate {split.candidate_code} carries a submission")
        if not split.clone:
            sections = int(
                (
                    await session.execute(
                        select(func.count()).select_from(ExamPaperSection).where(
                            ExamPaperSection.paper_version_id == version.id
                        )
                    )
                ).scalar_one()
            )
            questions = int(
                (
                    await session.execute(
                        select(func.count()).select_from(ExamPaperQuestion).where(
                            ExamPaperQuestion.paper_version_id == version.id
                        )
                    )
                ).scalar_one()
            )
            if sections or questions:
                problems.append(
                    f"candidate {split.candidate_code} should be empty but has content"
                )

        # The moved assignment keeps its identity and metadata.
        moved = (
            await session.execute(
                select(ExamPaperAssignment).where(
                    ExamPaperAssignment.id == split.move.id
                )
            )
        ).scalar_one_or_none()
        if moved is None or moved.paper_id != candidate.id:
            problems.append(
                f"assignment {split.move.id} was not moved to {split.candidate_code}"
            )
        else:
            for attr, before_value in split.move_snapshot.items():
                if getattr(moved, attr) != before_value:
                    problems.append(
                        f"assignment {moved.id} changed {attr} during the split"
                    )

    # No duplicate groups.
    duplicate_keys = [
        key
        for key, count in (
            await session.execute(
                select(
                    ExamPaperGroup.institution_id,
                    ExamPaperGroup.examination_id,
                    ExamPaperGroup.subject_key,
                    func.count(),
                )
                .where(ExamPaperGroup.institution_id.in_(institution_ids))
                .group_by(
                    ExamPaperGroup.institution_id,
                    ExamPaperGroup.examination_id,
                    ExamPaperGroup.subject_key,
                )
                .having(func.count() > 1)
            )
        ).all()
    ]
    if duplicate_keys:
        problems.append(f"duplicate groups: {duplicate_keys}")

    if problems:
        raise RuntimeError(
            "backfill integrity verification failed:\n  - " + "\n  - ".join(problems)
        )
    return {"after": after, "expected": expected}


# ── Reporting ──────────────────────────────────────────────────────────────


def render_report(plan: Plan) -> dict:
    groups = []
    for group in plan.groups:
        groups.append(
            {
                "institution_id": group.institution_id,
                "examination_id": group.examination_id,
                "subject_name": group.subject_name,
                "subject_code": group.subject_code,
                "subject_key": group.subject_key,
                "action": "create" if _is_new(group) else "reuse",
                "papers": [
                    {"id": p.id, "paper_code": p.paper_code, "status": p.status}
                    for p in group.papers
                ],
            }
        )

    splits = []
    for split in plan.splits:
        splits.append(
            {
                "source_paper_id": split.source.id,
                "source_paper_code": split.source.paper_code,
                "source_status": split.source.status,
                "subject_key": split.group.subject_key,
                "keep_assignment_id": split.keep.id,
                "keep_faculty_user_id": split.keep.faculty_user_id,
                "keep_assignment_status": split.keep.status,
                "move_assignment_id": split.move.id,
                "move_faculty_user_id": split.move.faculty_user_id,
                "move_assignment_status": split.move.status,
                "candidate_paper_code": split.candidate_code,
                "clone": split.clone,
                "clone_reason": split.clone_reason,
                "source_version_no": split.source_version.version_no
                if split.source_version
                else None,
                "cloned_sections": split.section_count if split.clone else 0,
                "cloned_questions": split.question_count if split.clone else 0,
            }
        )

    before = plan.counts_before
    after = dict(before)
    created_groups = sum(1 for g in plan.groups if _is_new(g))
    after["papers"] += len(plan.splits)
    after["groups"] += created_groups
    after["versions"] += len(plan.splits)
    after["sections"] += sum(s.section_count for s in plan.splits if s.clone)
    after["questions"] += sum(s.question_count for s in plan.splits if s.clone)
    return {
        "institutions": plan.institutions,
        "summary": {
            "groups_total": len(plan.groups),
            "groups_to_create": created_groups,
            "papers_to_link": len(plan.links),
            "shared_papers_to_split": len({s.source.id for s in plan.splits}),
            "candidates_to_create": len(plan.splits),
            "draft_content_clones": sum(1 for s in plan.splits if s.clone),
            "empty_drafts": sum(1 for s in plan.splits if not s.clone),
        },
        "groups": groups,
        "splits": splits,
        "counts_before": before,
        "counts_after_dry_run": after,
        "warnings": plan.warnings,
    }


def _is_new(group: GroupPlan) -> bool:
    return group.created or group.existing is None


def _print_text(report: dict, *, dry_run: bool) -> None:
    print("=" * 78)
    print(
        "EXAM PAPER CANDIDATE BACKFILL — "
        + ("DRY RUN (no writes)" if dry_run else "APPLY (writes committed)")
    )
    print("=" * 78)
    print(f"institutions: {', '.join(report['institutions'])}")
    s = report["summary"]
    print(
        "groups: {groups_total} (create {groups_to_create}) · "
        "papers to link {papers_to_link} · "
        "candidates {candidates_to_create} "
        "({draft_content_clones} cloned draft, {empty_drafts} empty)".format(**s)
    )
    print()
    print("GROUPS")
    for group in report["groups"]:
        papers = ", ".join(
            f"{p['paper_code']}[{p['status']}]" for p in group["papers"]
        )
        subject = group["subject_name"] + (
            f" ({group['subject_code']})" if group["subject_code"] else ""
        )
        print(
            f"  [{group['action']:6}] exam {group['examination_id'][:8]} · {subject} "
            f"· key={group['subject_key']} · papers: {papers}"
        )
    print()
    print("SPLITS")
    if not report["splits"]:
        print("  (none — every paper has at most one non-revoked assignment)")
    for split in report["splits"]:
        print(
            f"  {split['source_paper_code']} ({split['source_status']}) "
            f"keep={split['keep_faculty_user_id']} [{split['keep_assignment_status']}] "
            f"→ move={split['move_faculty_user_id']} "
            f"[{split['move_assignment_status']}] to {split['candidate_paper_code']}"
        )
        print(
            f"      {split['clone_reason']}; source v{split['source_version_no']}; "
            f"clone {split['cloned_sections']} sections / "
            f"{split['cloned_questions']} questions"
        )
    print()
    print("COUNTS")
    before = report["counts_before"]
    after = report["counts_after_dry_run"]
    for key in (
        "papers",
        "groups",
        "versions",
        "sections",
        "questions",
        "assignments",
        "submissions",
        "reviews",
        "pdfs",
        "selections",
    ):
        delta = after[key] - before[key]
        marker = f" ({delta:+d})" if delta else ""
        print(f"  {key:12} {before[key]:>5} → {after[key]:>5}{marker}")
    if report["warnings"]:
        print()
        print("WARNINGS")
        for warning in report["warnings"]:
            print(f"  - {warning}")
    print("=" * 78)


# ── CLI ────────────────────────────────────────────────────────────────────


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Backfill exam paper candidate groups and split shared assignments."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Plan and print the report; write nothing (default).",
    )
    mode.add_argument(
        "--apply",
        action="store_true",
        help="Execute the plan in one transaction after verifying invariants.",
    )
    parser.add_argument(
        "--institution",
        action="append",
        default=None,
        help="Limit the backfill to one institution id (repeatable).",
    )
    parser.add_argument(
        "--database-url",
        default=None,
        help="Explicit SQLAlchemy async URL. Overrides DATABASE_URL/settings.",
    )
    parser.add_argument("--json", action="store_true", help="Print the report as JSON.")
    return parser.parse_args(argv)


async def _run(args: argparse.Namespace) -> int:
    from app.core.database import get_session_factory
    from app.core.tenancy.context import system_context

    dry_run = not args.apply
    factory = get_session_factory()

    with system_context("backfill_exam_paper_candidates"):
        async with factory() as session:
            plan = await build_plan(session, institution_ids=args.institution)
            report = render_report(plan)

            if dry_run:
                await session.rollback()
                if args.json:
                    print(json.dumps(report, indent=2, default=str))
                else:
                    _print_text(report, dry_run=True)
                return 0

            try:
                await apply_plan(session, plan)
                verification = await verify_plan(session, plan)
                await session.commit()
            except Exception:
                await session.rollback()
                raise

            report["verification"] = {
                "after": verification["after"],
                "expected": verification["expected"],
                "ok": True,
            }
            if args.json:
                print(json.dumps(report, indent=2, default=str))
            else:
                _print_text(report, dry_run=False)
                print("INTEGRITY: all checks passed")
            return 0


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.database_url:
        os.environ["DATABASE_URL"] = args.database_url
    logging.basicConfig(
        level=logging.INFO, format="%(levelname)s %(name)s: %(message)s"
    )
    try:
        return asyncio.run(_run(args))
    except RuntimeError as exc:
        logger.error("%s", exc)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
