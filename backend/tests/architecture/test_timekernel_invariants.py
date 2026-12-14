"""TimeKernel architecture invariants: half-open selection, one clock, DST safety.

These pin the invariants that let back-to-back periods and exams share a
boundary without double-matching, that grace is only ever a property of a
submission to a known session, and that local-to-UTC conversion stays
deterministic across DST transitions.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.timekernel.clock import Clock
from app.core.timekernel.policy import SessionPolicy, session_time_policy
from app.core.timekernel.sessions import SessionWindowResolver, SlotRef
from app.models.academic_term import AcademicTerm
from app.models.base import Base
from app.models.board_profile import BoardProfile
from app.models.calendar_declaration import CalendarDeclaration
from app.models.enrollment import TimetableSlot
from app.models.exam_session import ExamSession
from app.models.institution import Institution
from app.models.period_grid import Period, PeriodGrid, TimePattern
from app.services.academic.exam_session_service import ExamSessionService
from app.services.board.board_context_service import BoardContextService

BACKEND = Path(__file__).resolve().parents[2]
DAY = date(2026, 11, 25)  # a Wednesday inside the active term


@pytest.fixture
async def kernel_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [
        Institution.__table__,
        AcademicTerm.__table__,
        CalendarDeclaration.__table__,
        BoardProfile.__table__,
        PeriodGrid.__table__,
        Period.__table__,
        TimePattern.__table__,
        ExamSession.__table__,
        TimetableSlot.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables)

    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        db.add(Institution(id="mrcet", name="MRCET", slug="mrcet", timezone="Asia/Kolkata"))
        db.add(Institution(id="west", name="West", slug="west", timezone="America/New_York"))
        db.add(
            AcademicTerm(
                id="term_2026_1",
                institution_id="mrcet",
                code="2026-27-I",
                name="2026-27 I-Sem",
                academic_year="2026-27",
                semester="I-Sem",
                starts_on=date(2026, 7, 1),
                ends_on=date(2026, 12, 31),
                source="confirmed",
                status="active",
            )
        )
        # A term that covers the date but is not active must never grant a window.
        db.add(
            AcademicTerm(
                id="term_draft",
                institution_id="west",
                code="2026-27-I",
                name="2026-27 I-Sem",
                academic_year="2026-27",
                semester="I-Sem",
                starts_on=date(2026, 7, 1),
                ends_on=date(2026, 12, 31),
                source="convention",
                status="draft",
            )
        )
        db.add(
            PeriodGrid(
                id="grid1",
                institution_id="mrcet",
                code="default",
                name="Default grid",
                is_default=True,
                source="configured",
            )
        )
        db.add(
            TimePattern(
                id="pat1",
                institution_id="mrcet",
                code="default",
                name="Default week",
                scope_type="institution",
                working_days=[1, 2, 3, 4, 5],
                default_grid_id="grid1",
                is_default=True,
                source="confirmed",
            )
        )
        db.add(
            Period(
                grid_id="grid1",
                period_number=1,
                label="P1",
                start_time=time(9, 0),
                end_time=time(10, 0),
                kind="class",
                sort_order=1,
            )
        )
        db.add(
            Period(
                grid_id="grid1",
                period_number=2,
                label="P2",
                start_time=time(10, 0),
                end_time=time(11, 0),
                kind="class",
                sort_order=2,
            )
        )
        for name, start, end in (
            ("Exam 09-10", time(9, 0), time(10, 0)),
            ("Exam 10-11 first", time(10, 0), time(11, 0)),
            ("Exam 10-11 second", time(10, 0), time(11, 0)),
        ):
            db.add(
                ExamSession(
                    institution_id="mrcet",
                    exam_name=name,
                    exam_date=DAY,
                    start_time=start,
                    end_time=end,
                    room_id="4114",
                    status="published",
                    version_no=1,
                )
            )
        db.add(
            ExamSession(
                institution_id="west",
                exam_name="Draft-term exam",
                exam_date=DAY,
                start_time=time(10, 0),
                end_time=time(11, 0),
                room_id="4114",
                status="published",
                version_no=1,
            )
        )
        db.add(
            TimetableSlot(
                id=101,
                institution_id="mrcet",
                course_code="CSE101",
                faculty_id="fac1",
                section_id="sec1",
                slot_type="regular",
                day_of_week=3,
                start_time=time(9, 0),
                end_time=time(10, 0),
            )
        )
        await db.commit()
        yield db
    await engine.dispose()


def clock_at(local_hour: int, local_minute: int = 0, zone: str = "Asia/Kolkata") -> Clock:
    local = datetime(
        DAY.year, DAY.month, DAY.day, local_hour, local_minute, tzinfo=ZoneInfo(zone)
    )
    return Clock(zone, _utc_now=lambda: local.astimezone(UTC))


async def test_period_selection_is_strict_half_open_at_1000(kernel_db):
    context = await BoardContextService(kernel_db, clock=clock_at(10, 0)).resolve(
        "mrcet", "IASB-1", "4114"
    )
    # 09:00-10:00 is over; only 10:00-11:00 may be reported as current.
    assert context["now"]["period"]["number"] == 2
    assert context["now"]["period"]["start"] == "10:00"

    before = await BoardContextService(kernel_db, clock=clock_at(9, 59)).resolve(
        "mrcet", "IASB-1", "4114"
    )
    assert before["now"]["period"]["number"] == 1
    assert before["now"]["next"]["number"] == 2


async def test_resolver_strict_policy_is_half_open_at_1000(kernel_db):
    resolver = SessionWindowResolver(kernel_db, clock_at(10, 0), policy=SessionPolicy.strict())
    first = await resolver.evaluate(
        "mrcet", SlotRef(day_of_week=3, start_time=time(9, 0), end_time=time(10, 0))
    )
    second = await resolver.evaluate(
        "mrcet", SlotRef(day_of_week=3, start_time=time(10, 0), end_time=time(11, 0))
    )
    assert first.allowed is False
    assert second.allowed is True


async def test_exam_selection_is_strict_half_open_and_deterministic_at_1000(kernel_db):
    service = ExamSessionService(kernel_db)
    at_boundary = await service.resolve_for_board("mrcet", "4114", DAY, time(10, 0))
    # The 09:00-10:00 exam is excluded; identical 10:00 starts resolve by id.
    assert [row["exam_name"] for row in at_boundary] == [
        "Exam 10-11 first",
        "Exam 10-11 second",
    ]

    before = await service.resolve_for_board("mrcet", "4114", DAY, time(9, 59))
    assert [row["exam_name"] for row in before] == ["Exam 09-10"]


async def test_no_active_term_fails_closed(kernel_db):
    resolver = SessionWindowResolver(kernel_db, clock_at(10, 0), policy=SessionPolicy.strict())
    decision = await resolver.evaluate(
        "west", SlotRef(day_of_week=3, start_time=time(10, 0), end_time=time(11, 0))
    )
    assert decision.allowed is False
    assert decision.reason == "term_closed"

    exams = await ExamSessionService(kernel_db).resolve_for_board(
        "west", "4114", DAY, time(10, 30)
    )
    assert exams == []


def test_grace_is_one_configurable_policy_not_scattered_constants():
    policy = session_time_policy()
    assert policy == SessionPolicy.from_settings()
    assert policy.end_grace_minutes == policy.for_submission().end_grace_minutes
    assert policy.for_submission(0).end_grace_minutes == 0

    strict = SessionPolicy.strict()
    assert strict.start_grace_minutes == strict.end_grace_minutes == 0
    assert strict.closed_session_grace_minutes == strict.offline_sync_grace_minutes == 0

    session_src = (BACKEND / "app" / "api" / "v1" / "session.py").read_text(encoding="utf-8")
    board_src = (BACKEND / "app" / "api" / "v1" / "board.py").read_text(encoding="utf-8")
    mark_src = (
        BACKEND / "app" / "services" / "board" / "board_mark_service.py"
    ).read_text(encoding="utf-8")

    assert "_SLOT_END_GRACE_MINUTES" not in session_src
    assert "minutes=120" not in board_src
    assert "minutes=360" not in mark_src
    assert "session_time_policy()" in board_src
    assert "session_time_policy()" in mark_src


def test_slot_current_has_no_parallel_raw_sql_fail_open():
    src = (BACKEND / "app" / "api" / "v1" / "session.py").read_text(encoding="utf-8")
    assert "SessionWindowResolver" in src
    assert "SELECT day_of_week" not in src
    assert "Can't validate" not in src


def test_no_hardcoded_ist_offset_in_operational_code():
    offenders: list[str] = []
    for path in (BACKEND / "app").rglob("*.py"):
        for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = raw.split("#", 1)[0]  # documentation comments are allowed
            if (
                "+05:30" in code
                or "timedelta(hours=5, minutes=30)" in code
                or "timezone(timedelta(" in code
            ):
                offenders.append(f"{path.relative_to(BACKEND)}:{line_no}")
    assert offenders == []


def test_dst_spring_forward_gap_is_detected_and_deterministic():
    from app.core.time import local_to_utc

    naive = datetime(2026, 3, 8, 2, 30)  # noqa: DTZ001 - naive wall time on purpose
    shifted = local_to_utc(naive, "America/New_York")
    assert shifted == datetime(2026, 3, 8, 7, 30, tzinfo=UTC)
    assert shifted.astimezone(ZoneInfo("America/New_York")).hour == 3
    with pytest.raises(ValueError, match="nonexistent local time"):
        local_to_utc(naive, "America/New_York", strict=True)

    clock = Clock("America/New_York")
    assert clock.to_utc(naive) == shifted
    with pytest.raises(ValueError):
        clock.to_utc(naive, strict=True)


def test_dst_fall_back_overlap_respects_fold():
    from app.core.time import local_to_utc

    naive = datetime(2026, 11, 1, 1, 30)  # noqa: DTZ001 - naive wall time on purpose
    first = local_to_utc(naive, "America/New_York", fold=0)
    second = local_to_utc(naive, "America/New_York", fold=1)
    assert first == datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
    assert second == datetime(2026, 11, 1, 6, 30, tzinfo=UTC)
    assert first != second

    clock = Clock("America/New_York")
    assert clock.to_utc(naive) == first  # documented default
    assert clock.to_utc(naive, fold=1) == second


def test_clock_delegates_now_and_conversion_to_core_time(monkeypatch):
    from app.core import time as time_module
    from app.core.timekernel.clock import time_to_minutes

    assert time_to_minutes is time_module.time_to_minutes
    frozen = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)
    monkeypatch.setattr(time_module, "utc_now", lambda: frozen)
    assert Clock("America/New_York").now_utc() == frozen
    assert Clock("America/New_York").now_local().hour == 4  # 09:00 UTC -> 04:00 EST
