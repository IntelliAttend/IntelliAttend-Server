"""Concurrent final-paper selection, on a real PostgreSQL.

Two requests race to choose different papers in the same candidate group.
The service takes a ``SELECT … FOR UPDATE`` lock on the group before
superseding/inserting, so the two selections serialise: both succeed and the
database ends with exactly one *active* selection and two history rows.

Without the lock, both transactions would read "no current selection" and
insert; the partial unique index would reject one with an IntegrityError
(or, if the index were missing, two active rows would exist).

This test writes rows, so it deliberately refuses to run against the working
database. Point ``INTELLIATTEND_CONCURRENCY_DB_URL`` at an isolated,
migrated PostgreSQL database (for example a scratch restore of the verified
backup) and it will seed and clean up its own scenario.

    INTELLIATTEND_CONCURRENCY_DB_URL=postgresql+asyncpg://.../scratch_db \
      python -m pytest tests/tenancy/test_exam_selection_concurrency.py -m postgres
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - register every model
from app.core.authorization import AuthContext
from app.core.rbac.permissions import Permission
from app.core.tenancy.context import tenant_scope
from app.models.exam_management import (
    ExamFinalPaperSelection,
    Examination,
    ExamPaper,
    ExamPaperAssignment,
    ExamPaperGroup,
    ExamPaperSubmission,
    ExamPaperVersion,
    ExamTemplate,
)
from app.models.institution import Institution
from app.models.user import User
from app.modules.exam_management.service import CandidateService, FinalSelectionService

pytestmark = pytest.mark.postgres


def _concurrency_url() -> str | None:
    return os.getenv("INTELLIATTEND_CONCURRENCY_DB_URL") or None


def _ctx(institution_id: str) -> AuthContext:
    return AuthContext(
        uid="u-admin",
        user_id="u-admin",
        email="u-admin@example.com",
        name="Admin",
        role="admin",
        institution_id=institution_id,
        permissions=[Permission.EXAM_PAPER_MANAGE.value],
        auth_time=int(datetime.now(UTC).timestamp()),  # type: ignore[arg-type]
    )


async def _seed(factory, institution_id: str) -> dict:
    suffix = uuid.uuid4().hex[:8]
    now = datetime.now(UTC)
    async with factory() as session:
        session.add(
            Institution(
                id=institution_id,
                name="Concurrency",
                code=f"cc{suffix}",
                slug=f"concurrency-{suffix}",
                status="active",
            )
        )
        await session.flush()
        session.add_all(
            [
                User(
                    id="u-admin",
                    institution_id=institution_id,
                    email=f"admin-{suffix}@example.com",
                    role="admin",
                    name="Admin",
                    auth_status="active",
                    is_active=True,
                ),
                ExamTemplate(
                    institution_id=institution_id,
                    name="Concurrency Template",
                    code=f"cc-tpl-{suffix}",
                    design_json={"page": {"size": "A4"}},
                ),
                Examination(
                    institution_id=institution_id,
                    name="Concurrency Exam",
                    academic_year="2026-27",
                    settings_json={},
                ),
            ]
        )
        await session.flush()
        template = (
            await session.execute(
                select(ExamTemplate).where(
                    ExamTemplate.institution_id == institution_id
                )
            )
        ).scalar_one()
        exam = (
            await session.execute(
                select(Examination).where(Examination.institution_id == institution_id)
            )
        ).scalar_one()
        group = ExamPaperGroup(
            institution_id=institution_id,
            examination_id=exam.id,
            subject_name="Concurrency",
            subject_code="CC101",
            subject_key="cc101",
            template_id=template.id,
            created_by="u-admin",
        )
        session.add(group)
        await session.flush()

        payload = {}
        for index, faculty_id in enumerate(("u-fac-a", "u-fac-b"), start=1):
            session.add(
                User(
                    id=faculty_id,
                    institution_id=institution_id,
                    email=f"{faculty_id}-{suffix}@example.com",
                    role="faculty",
                    name=f"Faculty {index}",
                    auth_status="active",
                    is_active=True,
                )
            )
            paper = ExamPaper(
                institution_id=institution_id,
                examination_id=exam.id,
                template_id=template.id,
                group_id=group.id,
                paper_code=f"EXM-CC{index}{suffix[:4].upper()}",
                title="Concurrency",
                subject_name="Concurrency",
                subject_code="CC101",
                status="locked",
                current_version_no=1,
                created_by="u-admin",
            )
            session.add(paper)
            await session.flush()
            version = ExamPaperVersion(
                institution_id=institution_id,
                paper_id=paper.id,
                version_no=1,
                version_label=f"{paper.paper_code}-V1",
                status="locked",
                is_current=True,
                created_by=faculty_id,
                content_hash=hashlib.sha256(f"v{index}".encode()).hexdigest(),
                content_snapshot={"sections": []},
                submitted_at=now,
                locked_at=now,
            )
            assignment = ExamPaperAssignment(
                institution_id=institution_id,
                paper_id=paper.id,
                faculty_user_id=faculty_id,
                assigned_by="u-admin",
                status="completed",
                assignment_token_hash=hashlib.sha256(
                    f"a{index}-{suffix}".encode()
                ).hexdigest(),
            )
            session.add_all([version, assignment])
            await session.flush()
            submission = ExamPaperSubmission(
                institution_id=institution_id,
                paper_id=paper.id,
                version_id=version.id,
                assignment_id=assignment.id,
                submitted_by=faculty_id,
                submission_status="locked",
                content_hash=version.content_hash,
                content_snapshot={"sections": []},
                submitted_at=now,
            )
            session.add(submission)
            await session.flush()
            payload[index] = {
                "paper_id": paper.id,
                "version_id": version.id,
                "submission_id": submission.id,
            }
        await session.commit()
        return {"group_id": group.id, **payload}


async def _seed_group_only(factory, institution_id: str) -> dict:
    """A group with a template but no candidates, for the creation race."""

    suffix = uuid.uuid4().hex[:8]
    async with factory() as session:
        session.add(
            Institution(
                id=institution_id,
                name="Concurrency",
                code=f"cc{suffix}",
                slug=f"concurrency-{suffix}",
                status="active",
            )
        )
        await session.flush()
        session.add_all(
            [
                User(
                    id="u-admin",
                    institution_id=institution_id,
                    email=f"admin-{suffix}@example.com",
                    role="admin",
                    name="Admin",
                    auth_status="active",
                    is_active=True,
                ),
                User(
                    id="u-fac",
                    institution_id=institution_id,
                    email=f"faculty-{suffix}@example.com",
                    role="faculty",
                    name="Faculty",
                    auth_status="active",
                    is_active=True,
                ),
                ExamTemplate(
                    institution_id=institution_id,
                    name="Concurrency Template",
                    code=f"cc-tpl-{suffix}",
                    design_json={"page": {"size": "A4"}},
                ),
                Examination(
                    institution_id=institution_id,
                    name="Concurrency Exam",
                    academic_year="2026-27",
                    settings_json={},
                ),
            ]
        )
        await session.flush()
        template = (
            await session.execute(
                select(ExamTemplate).where(
                    ExamTemplate.institution_id == institution_id
                )
            )
        ).scalar_one()
        exam = (
            await session.execute(
                select(Examination).where(Examination.institution_id == institution_id)
            )
        ).scalar_one()
        group = ExamPaperGroup(
            institution_id=institution_id,
            examination_id=exam.id,
            subject_name="Concurrency",
            subject_code="CC101",
            subject_key="cc101",
            template_id=template.id,
            created_by="u-admin",
        )
        session.add(group)
        await session.commit()
        return {"group_id": group.id}


async def _cleanup(factory, institution_id: str) -> None:
    async with factory() as session:
        for model in (
            ExamFinalPaperSelection,
            ExamPaperSubmission,
            ExamPaperAssignment,
            ExamPaperVersion,
            ExamPaper,
            ExamPaperGroup,
            Examination,
            ExamTemplate,
            User,
        ):
            await session.execute(
                delete(model).where(model.institution_id == institution_id)
            )
        await session.execute(delete(Institution).where(Institution.id == institution_id))
        await session.commit()


async def test_concurrent_selection_leaves_one_active_choice() -> None:
    url = _concurrency_url()
    if not url:
        pytest.skip(
            "set INTELLIATTEND_CONCURRENCY_DB_URL to an isolated PostgreSQL database"
        )

    institution_id = f"cc-{uuid.uuid4().hex[:8]}"
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        data = await _seed(factory, institution_id)
        barrier = asyncio.Barrier(2)

        async def choose(index: int):
            await barrier.wait()
            with tenant_scope(institution_id, role="admin"):
                async with factory() as session:
                    return await FinalSelectionService.select(
                        session,
                        _ctx(institution_id),
                        data["group_id"],
                        paper_id=data[index]["paper_id"],
                        version_id=data[index]["version_id"],
                        note=f"choice-{index}",
                    )

        results = await asyncio.gather(choose(1), choose(2), return_exceptions=True)
        assert not [item for item in results if isinstance(item, Exception)], results

        async with factory() as session:
            rows = list(
                (
                    await session.execute(
                        select(ExamFinalPaperSelection).where(
                            ExamFinalPaperSelection.institution_id == institution_id
                        )
                    )
                ).scalars().all()
            )
            active = [row for row in rows if row.superseded_at is None]
            assert len(rows) == 2, "both selections must be kept as history"
            assert len(active) == 1, "exactly one selection may be active"
            assert active[0].paper_id in {
                data[1]["paper_id"],
                data[2]["paper_id"],
            }
            assert len(
                {
                    row.id
                    for row in rows
                }
            ) == 2
            assert (
                await session.execute(
                    select(func.count())
                    .select_from(ExamFinalPaperSelection)
                    .where(
                        ExamFinalPaperSelection.institution_id == institution_id,
                        ExamFinalPaperSelection.superseded_at.is_(None),
                    )
                )
            ).scalar_one() == 1
    finally:
        await _cleanup(factory, institution_id)
        await engine.dispose()


async def test_concurrent_candidate_creation_for_one_faculty_creates_one_candidate() -> None:
    url = _concurrency_url()
    if not url:
        pytest.skip(
            "set INTELLIATTEND_CONCURRENCY_DB_URL to an isolated PostgreSQL database"
        )

    institution_id = f"cc-{uuid.uuid4().hex[:8]}"
    engine = create_async_engine(url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        data = await _seed_group_only(factory, institution_id)
        barrier = asyncio.Barrier(2)

        async def add_candidate():
            await barrier.wait()
            with tenant_scope(institution_id, role="admin"):
                async with factory() as session:
                    return await CandidateService.create_candidate(
                        session,
                        _ctx(institution_id),
                        data["group_id"],
                        faculty_user_id="u-fac",
                        deadline_at=None,
                        token_expires_at=None,
                        instructions=None,
                    )

        results = await asyncio.gather(add_candidate(), add_candidate(), return_exceptions=True)
        successes = [item for item in results if isinstance(item, dict)]
        failures = [item for item in results if isinstance(item, Exception)]
        assert len(successes) == 1, results
        assert len(failures) == 1, results
        assert getattr(failures[0], "code", None) == "CANDIDATE_EXISTS"

        async with factory() as session:
            papers = (
                await session.execute(
                    select(ExamPaper).where(
                        ExamPaper.institution_id == institution_id,
                        ExamPaper.group_id == data["group_id"],
                    )
                )
            ).scalars().all()
            assert len(papers) == 1
    finally:
        await _cleanup(factory, institution_id)
        await engine.dispose()

