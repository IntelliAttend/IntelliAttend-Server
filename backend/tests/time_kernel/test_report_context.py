"""Report context and board context are resolved by the server, not clients."""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.timekernel.clock import Clock, server_time_payload
from app.core.timekernel.reports import ReportContextResolver
from app.models.academic_term import AcademicTerm
from app.models.base import Base
from app.models.board_profile import BoardProfile
from app.models.calendar_declaration import CalendarDeclaration
from app.models.department import Room
from app.models.exam_session import ExamSession
from app.models.institution import Institution
from app.models.period_grid import Period, PeriodGrid, TimePattern
from app.models.user import User
from app.services.board.board_context_service import BoardContextService


@pytest.fixture
async def context_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [
        Institution.__table__,
        User.__table__,
        AcademicTerm.__table__,
        Room.__table__,
        BoardProfile.__table__,
        CalendarDeclaration.__table__,
        PeriodGrid.__table__,
        Period.__table__,
        TimePattern.__table__,
        ExamSession.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(
            Institution(id="mrcet", name="MRCET", slug="mrcet", timezone="Asia/Kolkata")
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
        session.add(
            AcademicTerm(status="active", 
                id="term_2026_1",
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
        session.add(
            Period(
                grid_id="default",
                period_number=1,
                label="P1",
                start_time=time(9, 30),
                end_time=time(10, 20),
                kind="class",
                sort_order=1,
            )
        )
        session.add(
            Period(
                grid_id="default",
                period_number=2,
                label="P2",
                start_time=time(10, 20),
                end_time=time(11, 10),
                kind="class",
                sort_order=2,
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
        await session.commit()
        yield session
    await engine.dispose()


def fixed_clock(hour: int, minute: int) -> Clock:
    return Clock(
        "Asia/Kolkata",
        _utc_now=lambda: datetime(
            2026, 11, 26, hour, minute, tzinfo=ZoneInfo("Asia/Kolkata")
        ).astimezone(UTC),
    )


async def test_report_context_uses_tenant_clock_and_term(context_db):
    resolver = ReportContextResolver(context_db, clock=fixed_clock(10, 0))
    context = await resolver.resolve(
        "mrcet", from_date=date(2026, 11, 26), to_date=date(2026, 11, 26)
    )
    payload = context.to_dict()
    assert payload["tenant_id"] == "mrcet"
    assert payload["timezone"] == "Asia/Kolkata"
    assert payload["term_id"] == "term_2026_1"
    assert payload["academic_year"] == "2026-27"
    assert payload["semester"] == "I-Sem"
    assert payload["local_today"] == "2026-11-26"
    assert payload["utc_range"]["from"] == "2026-11-25T18:30:00+00:00"
    assert payload["utc_range"]["to"] == "2026-11-26T18:30:00+00:00"
    assert payload["server_now"] == "2026-11-26T04:30:00+00:00"
    assert payload["as_of"] == "2026-11-26T04:30:00+00:00"


async def test_report_context_fails_closed_without_term(context_db):
    resolver = ReportContextResolver(context_db, clock=fixed_clock(10, 0))
    with pytest.raises(LookupError):
        await resolver.resolve("mrcet", from_date=date(2027, 1, 1))


def test_unified_clock_payload_has_all_client_aliases():
    payload = server_time_payload(fixed_clock(10, 0))
    assert payload["server_time"] == "2026-11-26T04:30:00+00:00"
    assert payload["epoch_ms"] == payload["timestamp_ms"] == payload["server_time_ms"]
    assert payload["timezone"] == "Asia/Kolkata"
    assert payload["local_time"] == "2026-11-26T10:00:00+05:30"


async def test_board_context_resolves_exam_and_period_without_client_math(context_db):
    context_db.add(
        ExamSession(
            institution_id="mrcet",
            exam_name="Supplementary R22",
            exam_date=date(2026, 11, 26),
            start_time=time(10, 0),
            end_time=time(13, 0),
            room_id="4114",
            session_window="AN",
            status="published",
        )
    )
    await context_db.commit()

    service = BoardContextService(context_db, clock=fixed_clock(10, 30))
    context = await service.resolve("mrcet", "IASB-1", "4114")
    assert context["day"]["date"] == "2026-11-26"
    assert context["term_id"] == "term_2026_1"
    assert context["now"]["period"]["number"] == 2
    assert context["now"]["period"]["remaining_seconds"] == 2400
    assert context["active_exam"]["exam_name"] == "Supplementary R22"
    assert context["etag"]

    before_exam = await BoardContextService(context_db, clock=fixed_clock(9, 45)).resolve(
        "mrcet", "IASB-1", "4114"
    )
    assert before_exam["now"]["period"]["number"] == 1
    assert before_exam["active_exam"] is None
