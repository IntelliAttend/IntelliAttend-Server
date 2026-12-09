"""Domain completeness tests — admission batches, exam series and session links."""

from __future__ import annotations

from datetime import UTC, date, datetime, time

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.academic_term import AcademicTerm
from app.models.admission_batch import AdmissionBatch
from app.models.authority_document import AuthorityDocument
from app.models.base import Base
from app.models.department import Department, Program, Section
from app.models.exam_series import ExamSeries
from app.models.exam_session import ExamSession
from app.models.institution import Institution
from app.models.syllabus import Regulation
from app.models.user import User
from app.services.academic.exam_series_service import (
    ExamSeriesError,
    ExamSeriesInput,
    ExamSeriesService,
    assert_exam_series_authority,
)
from app.services.academic.exam_session_service import (
    ExamSessionError,
    ExamSessionInput,
    ExamSessionService,
)


class FakeCtx:
    def __init__(self, role: str) -> None:
        self.role = role


@pytest.fixture
async def domain_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [
        Institution.__table__,
        AcademicTerm.__table__,
        Department.__table__,
        Regulation.__table__,
        User.__table__,
        Program.__table__,
        AdmissionBatch.__table__,
        AuthorityDocument.__table__,
        Section.__table__,
        ExamSeries.__table__,
        ExamSession.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(Institution(id="mrcet", name="MRCET", slug="mrcet", timezone="Asia/Kolkata"))
        session.add(Institution(id="west", name="West", slug="west", timezone="America/New_York"))
        session.add(
            AcademicTerm(status="active", 
                id="term_mrcet_1",
                institution_id="mrcet",
                code="2026-27-I",
                name="2026-27 I-Sem",
                academic_year="2026-27",
                semester="I-Sem",
                term_scheme="semester",
                starts_on=date(2026, 7, 1),
                ends_on=date(2026, 12, 31),
                source="confirmed",
            )
        )
        session.add(
            AcademicTerm(status="active", 
                id="term_west_1",
                institution_id="west",
                code="2026-27-I",
                name="2026-27 I-Sem",
                academic_year="2026-27",
                semester="I-Sem",
                starts_on=date(2026, 7, 1),
                ends_on=date(2026, 12, 31),
                source="confirmed",
            )
        )
        session.add(
            Regulation(
                id="R22",
                code="R22",
                name="R22",
                institution_id="mrcet",
                effective_year=2022,
            )
        )
        session.add(
            Department(
                id="AIML", institution_id="mrcet", name="Artificial Intelligence & ML"
            )
        )
        session.add(
            Program(
                id="CSE_AIML",
                institution_id="mrcet",
                department_id="AIML",
                name="B.Tech CSE (AI & ML)",
            )
        )
        session.add(
            AdmissionBatch(
                id=1,
                institution_id="mrcet",
                code="2019",
                name="2019 admitted",
                admission_year=2019,
                program_id="CSE_AIML",
                regulation_id="R22",
            )
        )
        session.add(
            AdmissionBatch(
                id=2,
                institution_id="mrcet",
                code="2024",
                name="2024 admitted",
                admission_year=2024,
                program_id="CSE_AIML",
                regulation_id="R22",
            )
        )
        session.add(
            AdmissionBatch(
                id=3,
                institution_id="west",
                code="2019",
                name="2019 admitted",
                admission_year=2019,
            )
        )
        session.add(
            AuthorityDocument(
                id=1,
                institution_id="mrcet",
                document_type="exam_series",
                title="Supplementary notice",
                source_channel="whatsapp",
                declared_on=date(2026, 10, 26),
                file_hash="b" * 64,
                status="published",
            )
        )
        await session.commit()
        yield session
    await engine.dispose()


def series_input(**overrides) -> ExamSeriesInput:
    values = {
        "code": "I-SEM-SUP-R22",
        "name": "I-Sem Supplementary R22",
        "term_id": "term_mrcet_1",
        "exam_kind": "supplementary",
        "regulation_id": "R22",
        "program_id": "CSE_AIML",
        "eligible_batches": [1, 2],
        "session_windows": ["FN", "AN"],
        "starts_on": date(2026, 11, 26),
        "ends_on": date(2026, 12, 1),
        "fee_start_on": date(2026, 10, 26),
        "fee_end_on": date(2026, 11, 28),
        "fee_late_slabs": [{"fee": 100, "from": "2026-11-05", "to": "2026-11-11"}],
        "hall_ticket_rule": {"requires_fee_paid": True},
        "result_release_at": datetime(2026, 12, 16, 0, 0, tzinfo=UTC),
        "status": "published",
        "source_notice_ref": "MRCET notification 26-10-2026",
    }
    values.update(overrides)
    return ExamSeriesInput(**values)


async def test_exam_series_crud_versioning_and_tenant_scope(domain_db):
    service = ExamSeriesService(domain_db)
    created = await service.create("mrcet", series_input(), "admin-1")
    assert created["version_no"] == 1
    assert created["eligible_batches"] == [1, 2]
    assert created["result_release_at"].startswith("2026-12-16T00:00:00")

    assert len(await service.list("mrcet")) == 1
    assert await service.list("west") == []
    assert await service.get("mrcet", created["id"]) == created

    updated = await service.update(
        "mrcet", created["id"], series_input(fee_end_on=date(2026, 11, 30)), "admin-1"
    )
    assert updated["version_no"] == 2
    assert updated["id"] != created["id"]
    assert (await service.get("mrcet", created["id"]))["status"] == "superseded"

    assert len(await service.list("mrcet", exam_kind="supplementary")) == 2


async def test_exam_series_links_to_source_authority_document(domain_db):
    service = ExamSeriesService(domain_db)
    created = await service.create(
        "mrcet", series_input(source_document_id=1), "admin-1"
    )
    assert created["source_document_id"] == 1
    with pytest.raises(ExamSeriesError):
        await service.create(
            "west", series_input(source_document_id=1, eligible_batches=[]), "admin-1"
        )


async def test_exam_series_rejects_cross_tenant_and_bad_data(domain_db):
    service = ExamSeriesService(domain_db)
    with pytest.raises(ExamSeriesError):
        await service.create(
            "west", series_input(term_id="term_mrcet_1", eligible_batches=[]), "admin-1"
        )
    with pytest.raises(ExamSeriesError):
        await service.create("mrcet", series_input(eligible_batches=[3]), "admin-1")
    with pytest.raises(ExamSeriesError):
        series_input(session_windows=["MORNING"]).validate()
    with pytest.raises(ExamSeriesError):
        series_input(ends_on=date(2026, 11, 25)).validate()


async def test_exam_session_links_to_series_and_validates_window(domain_db):
    series = await ExamSeriesService(domain_db).create("mrcet", series_input(), "admin-1")
    service = ExamSessionService(domain_db)
    data = ExamSessionInput(
        exam_name="Supplementary R22",
        exam_date=date(2026, 11, 26),
        start_time=time(10, 0),
        end_time=time(13, 0),
        exam_series_id=series["id"],
        session_window="FN",
        section_id="3A",
        room_id="4114",
        status="published",
    )
    created = await service.create("mrcet", data, "admin-1")
    assert created["exam_series_id"] == series["id"]
    assert created["session_window"] == "FN"

    bad_date = ExamSessionInput(
        exam_name="Outside",
        exam_date=date(2026, 12, 5),
        start_time=time(10, 0),
        end_time=time(13, 0),
        exam_series_id=series["id"],
    )
    with pytest.raises(ExamSessionError):
        await service.create("mrcet", bad_date, "admin-1")

    bad_window = ExamSessionInput(
        exam_name="Bad window",
        exam_date=date(2026, 11, 26),
        start_time=time(10, 0),
        end_time=time(13, 0),
        exam_series_id=series["id"],
        session_window="EVENING",
    )
    with pytest.raises(ExamSessionError):
        await service.create("mrcet", bad_window, "admin-1")

    with pytest.raises(ExamSessionError):
        await service.create(
            "west",
            ExamSessionInput(
                exam_name="Cross tenant",
                exam_date=date(2026, 11, 26),
                start_time=time(10, 0),
                end_time=time(13, 0),
                exam_series_id=series["id"],
            ),
            "admin-1",
        )


async def test_section_links_to_admission_batch_and_term_scheme(domain_db):
    domain_db.add(
        Section(
            id="3A",
            institution_id="mrcet",
            program_id="CSE_AIML",
            name="CSE(AIML)-A",
            academic_year="2026-27",
            semester="I-Sem",
            term_id="term_mrcet_1",
            batch_id=1,
        )
    )
    await domain_db.commit()
    section = await domain_db.get(Section, "3A")
    assert section.batch_id == 1
    term = await domain_db.get(AcademicTerm, "term_mrcet_1")
    assert term.term_scheme == "semester"


@pytest.mark.parametrize("role", ["admin", "principal", "exam_cell"])
def test_exam_series_authority_allows(role):
    assert_exam_series_authority(FakeCtx(role))


@pytest.mark.parametrize("role", ["faculty", "hod", "student", "super_admin"])
def test_exam_series_authority_denies(role):
    with pytest.raises(PermissionError):
        assert_exam_series_authority(FakeCtx(role))
