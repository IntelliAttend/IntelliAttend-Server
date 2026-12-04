"""ICOP scenario suite — the edge cases the platform must never guess.

Exams on 26/27/28 Nov, holidays, follows_day, half-days, midnight/noon result
release, version rollover and two tenant timezones are resolved by the server.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.timekernel.clock import Clock
from app.core.timekernel.engine import CalendarEngine
from app.core.timekernel.reports import ReportContextResolver
from app.core.timekernel.sessions import SessionWindowResolver, SlotRef
from app.models.academic_term import AcademicTerm
from app.models.admission_batch import AdmissionBatch
from app.models.authority_document import AuthorityDocument
from app.models.base import Base
from app.models.board_profile import BoardProfile
from app.models.calendar_action import CalendarAction
from app.models.calendar_declaration import CalendarDeclaration
from app.models.department import Department, Program, Room, Section
from app.models.exam_series import ExamSeries
from app.models.exam_session import ExamSession
from app.models.institution import Institution
from app.models.period_grid import Period, PeriodGrid, TimePattern
from app.models.syllabus import Regulation
from app.models.user import User
from app.services.academic.calendar_action_service import CalendarActionInput, CalendarActionService
from app.services.academic.exam_series_service import ExamSeriesInput, ExamSeriesService
from app.services.board.board_context_service import BoardContextService


@pytest.fixture
async def icop_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [
        Institution.__table__,
        User.__table__,
        Department.__table__,
        Program.__table__,
        Regulation.__table__,
        AdmissionBatch.__table__,
        AuthorityDocument.__table__,
        AcademicTerm.__table__,
        Section.__table__,
        Room.__table__,
        BoardProfile.__table__,
        CalendarDeclaration.__table__,
        CalendarAction.__table__,
        PeriodGrid.__table__,
        Period.__table__,
        TimePattern.__table__,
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
            User(
                id="admin-1",
                institution_id="mrcet",
                email="admin@mrcet.ac.in",
                role="admin",
                name="Admin",
            )
        )
        session.add(
            User(
                id="IASB-1",
                institution_id="mrcet",
                email="board@mrcet.ac.in",
                role="board",
                name="IASB-1",
            )
        )
        session.add(Department(id="AIML", institution_id="mrcet", name="AIML"))
        session.add(
            Program(
                id="CSE_AIML",
                institution_id="mrcet",
                department_id="AIML",
                name="B.Tech CSE (AI & ML)",
            )
        )
        session.add(
            Regulation(
                id="R22", code="R22", name="R22", institution_id="mrcet", effective_year=2022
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
            AuthorityDocument(
                id=1,
                institution_id="mrcet",
                document_type="exam_series",
                title="Nov-Dec 2026 exams",
                declared_on=date(2026, 10, 8),
                file_hash="d" * 64,
                status="published",
            )
        )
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
                term_scheme="annual",
                starts_on=date(2026, 7, 1),
                ends_on=date(2026, 12, 31),
                source="confirmed",
            )
        )
        session.add(Room(id="4114", institution_id="mrcet", room_number="4114", capacity=70))
        session.add(
            BoardProfile(
                id=1,
                institution_id="mrcet",
                user_id="IASB-1",
                room_id="4114",
                status="active",
            )
        )
        session.add(
            PeriodGrid(
                id="default",
                institution_id="mrcet",
                code="default",
                name="Default",
                is_default=True,
                source="configured",
            )
        )
        for number, start, end in ((1, time(9, 30), time(10, 20)), (2, time(10, 20), time(11, 10))):
            session.add(
                Period(
                    grid_id="default",
                    period_number=number,
                    label=f"P{number}",
                    start_time=start,
                    end_time=end,
                    kind="class",
                    sort_order=number,
                )
            )
        session.add(
            TimePattern(
                id="pattern_mrcet",
                institution_id="mrcet",
                code="mon-sat",
                name="Mon-Sat",
                working_days=[1, 2, 3, 4, 5, 6],
                default_grid_id="default",
                is_default=True,
                source="confirmed",
            )
        )
        session.add(
            TimePattern(
                id="pattern_west",
                institution_id="west",
                code="mon-fri",
                name="Mon-Fri",
                working_days=[1, 2, 3, 4, 5],
                is_default=True,
                source="confirmed",
            )
        )

        for day in (date(2026, 11, 26), date(2026, 11, 27), date(2026, 11, 28)):
            session.add(
                CalendarDeclaration(
                    institution_id="mrcet",
                    category_code="exam",
                    name=f"Exam {day.isoformat()}",
                    starts_on=day,
                    ends_on=day,
                    scope_type="institution",
                    status="published",
                    version_no=1,
                    source_module="examinations",
                    payload={"exam_name": "Nov-Dec exams"},
                )
            )
        session.add(
            CalendarDeclaration(
                institution_id="mrcet",
                category_code="working",
                name="Follows Friday",
                starts_on=date(2026, 12, 1),
                ends_on=date(2026, 12, 1),
                scope_type="institution",
                follows_day=5,
                status="published",
                version_no=1,
                source_module="attendance_core",
            )
        )
        session.add(
            CalendarDeclaration(
                institution_id="mrcet",
                category_code="holiday",
                name="Half day",
                starts_on=date(2026, 12, 2),
                ends_on=date(2026, 12, 2),
                scope_type="institution",
                is_half_day=True,
                half_day_part="first",
                half_day_boundary_time=time(12, 0),
                status="published",
                version_no=1,
                source_module="attendance_core",
            )
        )
        session.add(
            CalendarDeclaration(
                institution_id="mrcet",
                category_code="holiday",
                name="Holiday",
                starts_on=date(2026, 12, 3),
                ends_on=date(2026, 12, 3),
                scope_type="institution",
                status="published",
                version_no=1,
                source_module="attendance_core",
            )
        )

        session.add(
            ExamSeries(
                institution_id="mrcet",
                term_id="term_mrcet_1",
                regulation_id="R22",
                program_id="CSE_AIML",
                code="NOVDEC-2026-R22",
                name="Nov-Dec 2026 R22",
                exam_kind="supplementary",
                eligible_batches=[1],
                session_windows=["FN", "AN"],
                starts_on=date(2026, 11, 26),
                ends_on=date(2026, 11, 28),
                status="published",
                source_document_id=1,
            )
        )
        await session.flush()
        series = (await session.scalars(select(ExamSeries))).first()
        for exam_date, start, end in (
            (date(2026, 11, 26), time(10, 0), time(13, 0)),
            (date(2026, 11, 27), time(10, 0), time(13, 0)),
            (date(2026, 11, 28), time(14, 0), time(17, 0)),
        ):
            session.add(
                ExamSession(
                    institution_id="mrcet",
                    exam_series_id=series.id,
                    exam_name=f"Exam {exam_date.isoformat()}",
                    exam_date=exam_date,
                    start_time=start,
                    end_time=end,
                    room_id="4114",
                    section_id="3A",
                    session_window="FN" if start.hour < 12 else "AN",
                    status="published",
                )
            )
        await session.commit()
        yield session
    await engine.dispose()


def clock_for(zone: str, local: datetime) -> Clock:
    return Clock(zone, _utc_now=lambda: local.astimezone(UTC))


def local(zone: str, year: int, month: int, day: int, hour: int, minute: int) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=ZoneInfo(zone))


async def test_exam_days_26_27_28_resolve_from_server(icop_db):
    for day, hour in ((26, 10), (27, 10), (28, 14)):
        clock = clock_for("Asia/Kolkata", local("Asia/Kolkata", 2026, 11, day, hour, 30))
        context = await BoardContextService(icop_db, clock=clock).resolve("mrcet", "IASB-1", "4114")
        assert context["day"]["date"] == f"2026-11-{day:02d}"
        assert context["day"]["state"] == "exam"
        assert context["active_exam"]["exam_date"] == f"2026-11-{day:02d}"
        assert context["etag"]


async def test_holiday_half_day_and_follows_day_are_server_decisions(icop_db):
    clock = clock_for("Asia/Kolkata", local("Asia/Kolkata", 2026, 12, 2, 10, 0))
    resolver = SessionWindowResolver(icop_db, clock)
    slot = SlotRef(day_of_week=3, start_time=time(9, 30), end_time=time(10, 20))
    morning = await resolver.evaluate("mrcet", slot)
    assert morning.allowed is False
    assert morning.reason == "outside_half_day"

    afternoon = clock_for("Asia/Kolkata", local("Asia/Kolkata", 2026, 12, 2, 14, 0))
    afternoon_slot = SlotRef(day_of_week=3, start_time=time(14, 0), end_time=time(14, 50))
    allowed = await SessionWindowResolver(icop_db, afternoon).evaluate("mrcet", afternoon_slot)
    assert allowed.allowed is True

    holiday_clock = clock_for("Asia/Kolkata", local("Asia/Kolkata", 2026, 12, 3, 10, 0))
    holiday = await SessionWindowResolver(icop_db, holiday_clock).evaluate("mrcet", slot)
    assert holiday.allowed is False
    assert holiday.reason == "not_teaching_day"

    follows_clock = clock_for("Asia/Kolkata", local("Asia/Kolkata", 2026, 12, 1, 10, 0))
    follows = await CalendarEngine(icop_db).resolve_day("mrcet", date(2026, 12, 1))
    assert follows.timetable_weekday == 5
    friday_slot = await SessionWindowResolver(icop_db, follows_clock).evaluate(
        "mrcet", SlotRef(day_of_week=5, start_time=time(9, 30), end_time=time(10, 20))
    )
    assert friday_slot.allowed is True


async def test_result_release_midnight_and_noon_dispatch_once(icop_db):
    service = CalendarActionService(icop_db)
    for label, at in (("midnight", time(0, 0)), ("noon", time(12, 0))):
        await service.create(
            "mrcet",
            CalendarActionInput(
                name=f"Release {label}",
                action_type="result.release",
                module_code="admin_console",
                trigger_type="time",
                trigger_date=date(2026, 12, 16),
                trigger_time=at,
                payload={"exam_name": "Nov-Dec 2026", "audience": "students"},
            ),
            "admin-1",
        )

    midnight_due = await service.due("mrcet", date(2026, 12, 16), time(0, 0))
    noon_due = await service.due("mrcet", date(2026, 12, 16), time(12, 0))
    assert len(midnight_due) == 1
    assert len(noon_due) == 2

    action_id = midnight_due[0]["id"]
    first = await service.dispatch("mrcet", action_id, date(2026, 12, 16))
    second = await service.dispatch("mrcet", action_id, date(2026, 12, 16))
    assert first["dispatch_count"] == 1
    assert second["dispatch_count"] == 1


async def test_version_rollover_keeps_old_published_truth_superseded(icop_db):
    service = ExamSeriesService(icop_db)
    original = await service.get("mrcet", 1)
    assert original["version_no"] == 1
    revised = await service.update(
        "mrcet",
        1,
        ExamSeriesInput(
            code="NOVDEC-2026-R22",
            name="Nov-Dec 2026 R22 (revised)",
            term_id="term_mrcet_1",
            starts_on=date(2026, 11, 26),
            ends_on=date(2026, 11, 29),
            exam_kind="supplementary",
            eligible_batches=[1],
            session_windows=["FN", "AN"],
            status="published",
        ),
        "admin-1",
    )
    assert revised["version_no"] == 2
    assert (await service.get("mrcet", 1))["status"] == "superseded"


async def test_two_tenants_and_timezones_resolve_different_local_dates(icop_db):
    instant = datetime(2026, 11, 26, 2, 0, tzinfo=UTC)
    mrcet = await ReportContextResolver(
        icop_db, clock=Clock("Asia/Kolkata", _utc_now=lambda: instant)
    ).resolve("mrcet")
    west = await ReportContextResolver(
        icop_db, clock=Clock("America/New_York", _utc_now=lambda: instant)
    ).resolve("west")
    assert mrcet.local_today == date(2026, 11, 26)
    assert west.local_today == date(2026, 11, 25)
    assert mrcet.to_dict()["term_scheme"] == "semester"
    assert west.to_dict()["term_scheme"] == "annual"
