"""First-class exam session tests — authority, resolution and day profile."""

from __future__ import annotations

from datetime import date, time

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.timekernel.registry import CALENDAR_SOURCES
from app.models.academic_term import AcademicTerm
from app.models.base import Base
from app.models.calendar_day_task import CalendarDayTask
from app.models.calendar_declaration import CalendarDeclaration
from app.models.calendar_source import CalendarSource
from app.models.exam_session import ExamSession
from app.models.institution import Institution
from app.models.period_grid import PeriodGrid, TimePattern
from app.services.academic.calendar_admin_service import CalendarAdminService
from app.services.academic.exam_session_service import (
    ExamSessionError,
    ExamSessionInput,
    ExamSessionService,
    assert_exam_authority,
)


class FakeCtx:
    def __init__(self, role: str) -> None:
        self.role = role


@pytest.fixture
async def exam_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [
        Institution.__table__,
        AcademicTerm.__table__,
        CalendarDeclaration.__table__,
        CalendarSource.__table__,
        CalendarDayTask.__table__,
        PeriodGrid.__table__,
        TimePattern.__table__,
        ExamSession.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(Institution(id="mrcet", name="MRCET", slug="mrcet", timezone="Asia/Kolkata"))
        session.add(Institution(id="west", name="West", slug="west", timezone="America/New_York"))
        session.add(
            AcademicTerm(
                id="term_2026_1",
                institution_id="mrcet",
                code="2026-27-I",
                name="2026-27 I-Sem",
                academic_year="2026-27",
                semester="I-Sem",
                starts_on=date(2026, 7, 1),
                ends_on=date(2026, 12, 31),
                source="convention",
                status="active",
            )
        )
        for code, spec in CALENDAR_SOURCES.items():
            session.add(
                CalendarSource(
                    id=f"mrcet:{code}",
                    institution_id="mrcet",
                    code=code,
                    label=spec["label"],
                    color=spec["color"],
                    module=spec["module"],
                    authority_roles=["admin"],
                )
            )
        await session.commit()
        yield session
    await engine.dispose()


def exam(**overrides) -> ExamSessionInput:
    values = {
        "exam_name": "Mid-semester exam",
        "exam_date": date(2026, 11, 26),
        "start_time": time(9, 0),
        "end_time": time(12, 0),
        "series": "I-Sem",
        "session_label": "FN",
        "syllabus": "R22A0521",
        "room_id": "4114",
        "status": "published",
    }
    values.update(overrides)
    return ExamSessionInput(**values)


async def test_exam_session_crud_and_tenant_scope(exam_db):
    service = ExamSessionService(exam_db)
    created = await service.create("mrcet", exam(), "admin-1")
    assert created["exam_name"] == "Mid-semester exam"
    assert created["status"] == "published"

    assert len(await service.list_for_date("mrcet", date(2026, 11, 26))) == 1
    assert await service.list_for_date("west", date(2026, 11, 26)) == []
    assert await service.list_for_date("mrcet", date(2026, 11, 27)) == []

    updated = await service.update("mrcet", created["id"], exam(session_label="AN"), "admin-1")
    assert updated["session_label"] == "AN"
    assert updated["version_no"] == 2

    assert await service.set_status("mrcet", created["id"], "cancelled") == {
        **updated,
        "status": "cancelled",
        "version_no": 3,
    }
    assert await service.delete("mrcet", created["id"]) is True


async def test_board_resolution_is_room_date_and_time_scoped(exam_db):
    service = ExamSessionService(exam_db)
    await service.create("mrcet", exam(room_id="4114"), "admin-1")
    await service.create("mrcet", exam(exam_name="Other room", room_id="4201"), "admin-1")

    active = await service.resolve_for_board("mrcet", "4114", date(2026, 11, 26), time(10, 30))
    assert [item["exam_name"] for item in active] == ["Mid-semester exam"]

    assert await service.resolve_for_board("mrcet", "4114", date(2026, 11, 26), time(8, 30)) == []
    assert await service.resolve_for_board("mrcet", "9999", date(2026, 11, 26), time(10, 30)) == []
    assert await service.resolve_for_board("mrcet", "4114", date(2026, 11, 27), time(10, 30)) == []


async def test_day_profile_includes_exam_sessions_in_agenda(exam_db):
    exam_service = ExamSessionService(exam_db)
    created = await exam_service.create("mrcet", exam(), "admin-1")
    profile = await CalendarAdminService(exam_db).day_profile("mrcet", date(2026, 11, 26))
    assert profile["exam_sessions"][0]["id"] == created["id"]
    agenda_exam = [item for item in profile["agenda"] if item["origin"] == "exam_session"]
    assert len(agenda_exam) == 1
    assert agenda_exam[0]["title"] == "Mid-semester exam"
    assert agenda_exam[0]["source_code"] == "exam"


@pytest.mark.parametrize("role", ["admin", "principal", "exam_cell"])
def test_exam_authority_allows_admin_principal_exam_cell(role):
    assert_exam_authority(FakeCtx(role))


@pytest.mark.parametrize("role", ["faculty", "hod", "student", "super_admin"])
def test_exam_authority_denies_other_roles(role):
    with pytest.raises(PermissionError):
        assert_exam_authority(FakeCtx(role))


@pytest.mark.parametrize(
    "bad",
    [
        {"exam_name": ""},
        {"start_time": time(12, 0), "end_time": time(9, 0)},
        {"status": "unknown"},
        {"seating_end_time": time(8, 45), "seating_start_time": None},
    ],
)
def test_invalid_exam_sessions_are_rejected(bad):
    with pytest.raises(ExamSessionError):
        exam(**bad).validate()
