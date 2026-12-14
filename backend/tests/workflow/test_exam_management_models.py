"""Schema guarantees for the examination paper management foundation.

These tests pin the Phase 2 contract: the nine tables exist, every table is
tenant-owned, paper identities are permanent, and assignment tokens are stored
only as hashes. They deliberately do not exercise API or workflow behaviour.
"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401 - register every model
from app.models.base import Base
from app.models.exam_management import (
    ExamFinalPaperSelection,
    Examination,
    ExamPaper,
    ExamPaperAssignment,
    ExamPaperGroup,
    ExamPaperQuestion,
    ExamPaperSection,
    ExamPaperSubmission,
    ExamPaperVersion,
    ExamTemplate,
    new_paper_code,
)
from app.models.academic_term import AcademicTerm
from app.models.institution import Institution
from app.models.user import User

TENANT_TABLES = (
    "exam_templates",
    "exam_template_assets",
    "examinations",
    "exam_papers",
    "exam_paper_versions",
    "exam_paper_sections",
    "exam_paper_questions",
    "exam_paper_assignments",
    "exam_paper_submissions",
    "exam_paper_groups",
    "exam_final_paper_selections",
)


def test_all_tables_registered_and_tenant_owned() -> None:
    assert ExamPaperGroup.__tablename__ == "exam_paper_groups"
    assert ExamFinalPaperSelection.__tablename__ == "exam_final_paper_selections"
    for name in TENANT_TABLES:
        table = Base.metadata.tables[name]
        assert "institution_id" in table.columns, name
        assert table.columns["institution_id"].nullable is False, name


def test_paper_code_is_human_readable_and_stable_shape() -> None:
    codes = {new_paper_code() for _ in range(50)}
    assert len(codes) == 50
    for code in codes:
        assert code.startswith("EXM-")
        assert len(code) == 12
        int(code[4:], 16)  # eight hex characters


def test_paper_size_vocabulary_is_restricted() -> None:
    table = Base.metadata.tables["exam_papers"]
    checks = " ".join(
        str(c.sqltext)
        for c in table.constraints
        if type(c).__name__ == "CheckConstraint"
    )
    assert "'A4', 'A3', 'LEGAL'" in checks
    for forbidden in ("A5", "Letter", "HALF", "GSM"):
        assert forbidden not in checks


def test_assignment_stores_only_a_token_hash() -> None:
    table = Base.metadata.tables["exam_paper_assignments"]
    assert "assignment_token_hash" in table.columns
    assert table.columns["assignment_token_hash"].type.length == 64
    assert "assignment_token" not in table.columns
    assert "raw_token" not in table.columns


@pytest.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    # AcademicTerm is required by the autouse workflow conftest fixtures
    # (_institution/_academic_year), which run against this session override.
    tables = [
        Institution.__table__,
        User.__table__,
        AcademicTerm.__table__,
        ExamTemplate.__table__,
        Examination.__table__,
        ExamPaper.__table__,
        ExamPaperVersion.__table__,
        ExamPaperSection.__table__,
        ExamPaperQuestion.__table__,
        ExamPaperAssignment.__table__,
        ExamPaperSubmission.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        yield db
    await engine.dispose()


async def test_full_paper_graph_persists(session) -> None:
    session.add(Institution(id="inst1", name="Test", slug="test-inst"))
    session.add(
        User(
            id="u_fac",
            institution_id="inst1",
            email="faculty@example.com",
            role="faculty",
            name="Faculty",
        )
    )
    await session.flush()

    template = ExamTemplate(
        institution_id="inst1", name="Default", code="default", design_json={"header": {}}
    )
    examination = Examination(
        institution_id="inst1", name="Mid Term", academic_year="2026-27"
    )
    session.add_all([template, examination])
    await session.flush()

    paper = ExamPaper(
        institution_id="inst1",
        examination_id=examination.id,
        template_id=template.id,
        title="Mathematics",
        subject_name="Mathematics",
    )
    session.add(paper)
    await session.flush()

    version = ExamPaperVersion(
        institution_id="inst1", paper_id=paper.id, version_no=1, is_current=True
    )
    session.add(version)
    await session.flush()

    section = ExamPaperSection(
        institution_id="inst1", paper_version_id=version.id, section_order=1, title="A"
    )
    session.add(section)
    await session.flush()

    question = ExamPaperQuestion(
        institution_id="inst1",
        paper_version_id=version.id,
        section_id=section.id,
        question_order=1,
        question_type="mcq",
        content_json={"text": "2 + 2"},
        marks=1,
    )
    assignment = ExamPaperAssignment(
        institution_id="inst1",
        paper_id=paper.id,
        faculty_user_id="u_fac",
        assignment_token_hash="a" * 64,
    )
    session.add_all([question, assignment])
    await session.flush()

    submission = ExamPaperSubmission(
        institution_id="inst1",
        paper_id=paper.id,
        version_id=version.id,
        assignment_id=assignment.id,
        submitted_by="u_fac",
        content_hash="b" * 64,
        content_snapshot={"sections": []},
    )
    session.add(submission)
    await session.commit()

    assert paper.paper_code.startswith("EXM-")
    assert version.version_no == 1
    assert question.marks == 1
    assert submission.version_id == version.id
