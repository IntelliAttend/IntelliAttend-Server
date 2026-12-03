"""Time & Calendar kernel tests.

Every case here is a bug class found in the 2026-11-25 audit: local midnight
vs UTC midnight, weekly Sunday off-days, special working Sundays,
``follows_day`` substitution, scoped overrides, term rollover and fail-closed
slot validation.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.timekernel import (
    CalendarEngine,
    CalendarResolver,
    Clock,
    ScopeRef,
    SessionPolicy,
    SessionWindowResolver,
    SlotRef,
    TermInfo,
    TermResolver,
    TimePatternResolver,
    time_to_minutes,
)
from app.models.academic_term import AcademicTerm
from app.models.base import Base
from app.models.calendar_declaration import CalendarDeclaration
from app.models.institution import Institution
from app.models.period_grid import PeriodGrid, TimePattern


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [
        Institution.__table__,
        AcademicTerm.__table__,
        CalendarDeclaration.__table__,
        PeriodGrid.__table__,
        TimePattern.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(
            Institution(
                id="mrcet",
                name="MRCET",
                slug="mrcet",
                timezone="Asia/Kolkata",
            )
        )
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
                is_current=True,
            )
        )
        await session.commit()
        yield session
    await engine.dispose()


def clock_at(instant: str) -> Clock:
    """Fixed-clock helper. ``instant`` is an ISO UTC instant."""
    return Clock("Asia/Kolkata", _utc_now=lambda: datetime.fromisoformat(instant))


# --- Clock & units ---------------------------------------------------------


def test_local_date_rolls_over_before_utc_date():
    # 18:43 UTC is already the *next* day in India: the old session_id KDF
    # used the UTC date while freshness used the IST date.
    clock = clock_at("2026-11-24T18:43:00+00:00")
    assert clock.now_utc().date() == date(2026, 11, 24)
    assert clock.today() == date(2026, 11, 25)
    assert clock.iso_weekday() == 3  # Wednesday, never date.weekday()'s 2


def test_local_wall_time_converts_to_utc():
    clock = Clock("Asia/Kolkata")
    # Deliberately naive: a wall-clock time from a timetable has no zone.
    assert clock.to_utc(datetime(2026, 11, 25, 9, 30)) == datetime(  # noqa: DTZ001
        2026, 11, 25, 4, 0, tzinfo=UTC
    )


def test_invalid_timezone_fails_fast():
    with pytest.raises(ValueError):
        Clock("Mars/Olympus")


def test_bad_wall_time_denies_instead_of_becoming_midnight():
    assert time_to_minutes("99:00") is None
    assert time_to_minutes("09:30") == 570
    assert time_to_minutes(None) is None


# --- Terms -----------------------------------------------------------------


async def test_current_term_uses_dates_and_source_not_is_current_flag(db):
    # Replace the seeded term with two overlapping terms that have distinct
    # (year, semester) keys. The stale row carries is_current=True; the
    # resolver must prefer the confirmed row by dates + source regardless.
    await db.delete(await db.get(AcademicTerm, "term_2026_1"))
    await db.flush()
    db.add(
        AcademicTerm(
            id="term_old",
            institution_id="mrcet",
            code="OLD",
            name="old",
            academic_year="2025-26",
            semester="II-Sem",
            starts_on=date(2026, 1, 1),
            ends_on=date(2026, 12, 31),
            source="convention",
            is_current=True,
        )
    )
    db.add(
        AcademicTerm(
            id="term_new",
            institution_id="mrcet",
            code="NEW",
            name="confirmed",
            academic_year="2026-27",
            semester="I-Sem",
            starts_on=date(2026, 6, 1),
            ends_on=date(2026, 12, 31),
            source="confirmed",
            is_current=False,
        )
    )
    await db.commit()
    term = await TermResolver(db).current("mrcet", date(2026, 11, 25))
    assert term and term.id == "term_new"


async def test_unbounded_term_is_not_current(db):
    db.add(
        AcademicTerm(
            id="term_unbounded",
            institution_id="mrcet",
            code="UB",
            name="unbounded",
            academic_year="2027-28",
            semester="I-Sem",
            source="confirmed",
        )
    )
    await db.commit()
    assert await TermResolver(db).current("mrcet", date(2027, 8, 1)) is None


async def test_term_rollover_at_local_midnight(db):
    db.add(
        AcademicTerm(
            id="term_2027_1",
            institution_id="mrcet",
            code="2027-28-I",
            name="next",
            academic_year="2027-28",
            semester="I-Sem",
            starts_on=date(2027, 1, 1),
            ends_on=date(2027, 6, 30),
            source="confirmed",
        )
    )
    await db.commit()
    resolver = TermResolver(db)
    # 18:30 UTC = 00:00 IST on 1 Jan 2027.
    local = clock_at("2026-12-31T18:30:00+00:00").today()
    term = await resolver.current("mrcet", local)
    assert term and term.id == "term_2027_1"


# --- Calendar --------------------------------------------------------------


async def test_sunday_is_weekly_off_by_default(db):
    day = await CalendarResolver(db).effective_day("mrcet", date(2026, 11, 29))
    assert day.kind == "regular"
    assert day.is_teaching_day is False  # 29 Nov 2026 is a Sunday
    assert day.timetable_weekday == 7


async def test_monday_to_saturday_are_working_days_by_default(db):
    resolver = CalendarResolver(db)
    # 23-28 Nov 2026: Monday through Saturday.
    for day in range(23, 29):
        effective = await resolver.effective_day("mrcet", date(2026, 11, day))
        assert effective.is_teaching_day is True, f"2026-11-{day} should be working"


async def test_working_override_turns_sunday_into_a_teaching_day(db):
    db.add(
        CalendarDeclaration(
            institution_id="mrcet",
            starts_on=date(2026, 11, 29),
            name="Special Sunday class",
            category_code="working",
            scope_type="institution",
        )
    )
    await db.commit()
    day = await CalendarResolver(db).effective_day("mrcet", date(2026, 11, 29))
    assert day.kind == "working"
    assert day.is_teaching_day is True


async def test_follows_day_uses_the_referenced_weekday(db):
    db.add(
        CalendarDeclaration(
            institution_id="mrcet",
            starts_on=date(2026, 12, 1),  # Tuesday
            name="Tuesday follows Monday",
            category_code="holiday",
            follows_day=1,
            scope_type="institution",
        )
    )
    await db.commit()
    day = await CalendarResolver(db).effective_day("mrcet", date(2026, 12, 1))
    assert day.is_teaching_day is True
    assert day.timetable_date == date(2026, 11, 30)
    assert day.timetable_weekday == 1


async def test_scoped_override_beats_institution_default(db):
    db.add(
        CalendarDeclaration(
            institution_id="mrcet",
            starts_on=date(2026, 11, 29),
            name="College holiday",
            category_code="holiday",
            scope_type="institution",
        )
    )
    db.add(
        CalendarDeclaration(
            institution_id="mrcet",
            starts_on=date(2026, 11, 29),
            name="CSE special class",
            category_code="working",
            scope_type="department",
            scope_id="cse",
        )
    )
    await db.commit()
    day = await CalendarResolver(db).effective_day(
        "mrcet", date(2026, 11, 29), (ScopeRef("department", "cse"),)
    )
    assert day.kind == "working" and day.matched_scope.scope_id == "cse"


async def test_exam_day_is_not_a_regular_teaching_day(db):
    db.add(
        CalendarDeclaration(
            institution_id="mrcet",
            starts_on=date(2026, 11, 26),
            name="Mid-semester exam",
            category_code="exam",
            scope_type="institution",
        )
    )
    await db.commit()
    day = await CalendarResolver(db).effective_day("mrcet", date(2026, 11, 26))
    assert day.kind == "exam" and day.is_teaching_day is False


async def test_multi_day_holiday_covers_every_day_in_the_range(db):
    db.add(
        CalendarDeclaration(
            institution_id="mrcet",
            starts_on=date(2026, 12, 10),
            ends_on=date(2026, 12, 12),
            name="Winter break",
            category_code="holiday",
            reason_code="institutional",
            scope_type="institution",
            source_module="authority",
            declared_at=datetime(2026, 11, 25, 6, 0, tzinfo=UTC),
        )
    )
    await db.commit()
    resolver = CalendarResolver(db)
    for day in (date(2026, 12, 10), date(2026, 12, 11), date(2026, 12, 12)):
        effective = await resolver.effective_day("mrcet", day)
        assert effective.kind == "holiday"
        assert effective.is_teaching_day is False
        assert effective.reason_code == "institutional"
    assert (await resolver.effective_day("mrcet", date(2026, 12, 13))).kind == "regular"


async def test_working_override_beats_a_covering_holiday_range(db):
    db.add(
        CalendarDeclaration(
            institution_id="mrcet",
            starts_on=date(2026, 12, 10),
            ends_on=date(2026, 12, 12),
            name="Winter break",
            category_code="holiday",
            scope_type="institution",
        )
    )
    db.add(
        CalendarDeclaration(
            institution_id="mrcet",
            starts_on=date(2026, 12, 11),
            name="Compensatory working day",
            category_code="working",
            scope_type="institution",
        )
    )
    await db.commit()
    effective = await CalendarResolver(db).effective_day("mrcet", date(2026, 12, 11))
    assert effective.kind == "working" and effective.is_teaching_day is True


async def test_half_day_holiday_only_allows_classes_after_the_boundary(db):
    db.add(
        CalendarDeclaration(
            institution_id="mrcet",
            starts_on=date(2026, 12, 15),
            name="Half-day: morning off",
            category_code="holiday",
            is_half_day=True,
            half_day_part="first",
            half_day_boundary_time=time(13, 0),
            reason_code="local",
            scope_type="institution",
        )
    )
    await db.commit()

    slot = SlotRef(day_of_week=2, start_time=time(9, 30), end_time=time(10, 20))

    morning = await SessionWindowResolver(
        db, clock_at("2026-12-15T04:10:00+00:00")  # 09:40 IST
    ).evaluate("mrcet", slot)
    assert morning.reason == "outside_half_day"

    afternoon = await SessionWindowResolver(
        db, clock_at("2026-12-15T08:40:00+00:00")  # 14:10 IST
    ).evaluate(
        "mrcet", SlotRef(day_of_week=2, start_time=time(14, 0), end_time=time(14, 50))
    )
    assert afternoon.allowed, afternoon


# --- Calendar engine categories --------------------------------------------


async def test_exam_declaration_suppresses_regular_teaching_and_keeps_payload(db):
    db.add(
        CalendarDeclaration(
            institution_id="mrcet",
            starts_on=date(2026, 11, 25),
            name="Mid-semester exam",
            category_code="exam",
            scope_type="institution",
            payload={
                "exam_name": "Mid-sem",
                "series": "I-Sem",
                "session": "FN",
                "syllabus": "R22",
                "seating_window_start": "09:00",
                "seating_window_end": "12:00",
            },
            source_module="examinations",
        )
    )
    await db.commit()
    profile = await CalendarEngine(db).resolve_day("mrcet", date(2026, 11, 25))
    assert profile.teaching_state == "exam"
    assert profile.is_teaching_day is False
    assert profile.primary.category_code == "exam"
    assert profile.primary.payload["exam_name"] == "Mid-sem"
    assert profile.primary.payload["seating_window_end"] == "12:00"


async def test_exam_and_holiday_coexist_on_the_same_day(db):
    db.add(
        CalendarDeclaration(
            institution_id="mrcet",
            starts_on=date(2026, 11, 26),
            name="College holiday",
            category_code="holiday",
            scope_type="institution",
        )
    )
    db.add(
        CalendarDeclaration(
            institution_id="mrcet",
            starts_on=date(2026, 11, 26),
            name="Exam day",
            category_code="exam",
            scope_type="institution",
            payload={"exam_name": "Mid-sem"},
        )
    )
    await db.commit()
    profile = await CalendarEngine(db).resolve_day("mrcet", date(2026, 11, 26))
    assert {d.category_code for d in profile.declarations} == {"holiday", "exam"}
    assert profile.is_teaching_day is False


async def test_academic_plan_is_informational(db):
    db.add(
        CalendarDeclaration(
            institution_id="mrcet",
            starts_on=date(2026, 11, 25),  # Wednesday
            name="Registration window opens",
            category_code="academic_plan",
            scope_type="institution",
            payload={"plan_type": "registration", "target": "B.Tech 2026"},
        )
    )
    await db.commit()
    profile = await CalendarEngine(db).resolve_day("mrcet", date(2026, 11, 25))
    assert profile.teaching_state == "plan"
    assert profile.is_teaching_day is True  # regular teaching continues


async def test_working_override_restores_teaching_on_an_exam_day(db):
    db.add(
        CalendarDeclaration(
            institution_id="mrcet",
            starts_on=date(2026, 11, 25),
            name="Exam day",
            category_code="exam",
            scope_type="institution",
            payload={"exam_name": "Mid-sem"},
        )
    )
    db.add(
        CalendarDeclaration(
            institution_id="mrcet",
            starts_on=date(2026, 11, 25),
            name="Special working day",
            category_code="working",
            scope_type="institution",
        )
    )
    await db.commit()
    profile = await CalendarEngine(db).resolve_day("mrcet", date(2026, 11, 25))
    assert profile.teaching_state == "working"
    assert profile.is_teaching_day is True


# --- Patterns --------------------------------------------------------------


async def test_department_pattern_overrides_institution_week(db):
    db.add(
        TimePattern(
            id="tp_inst",
            institution_id="mrcet",
            code="inst",
            name="inst",
            scope_type="institution",
            working_days=[1, 2, 3, 4, 5],
            source="confirmed",
        )
    )
    db.add(
        TimePattern(
            id="tp_cse",
            institution_id="mrcet",
            code="cse",
            name="cse",
            scope_type="department",
            scope_id="cse",
            working_days=[1, 2, 3, 4, 5, 6],
            source="confirmed",
        )
    )
    await db.commit()
    resolver = TimePatternResolver(db)
    inst = await resolver.pattern_for("mrcet", date(2026, 11, 25))
    dept = await resolver.pattern_for(
        "mrcet", date(2026, 11, 25), (ScopeRef("department", "cse"),)
    )
    assert inst.working_days == (1, 2, 3, 4, 5)
    assert dept.working_days == (1, 2, 3, 4, 5, 6)
    assert dept.matched_scope.scope_id == "cse"


# --- Session window (the fail-closed decision) -----------------------------


async def test_slot_window_accepts_a_live_class(db):
    resolver = SessionWindowResolver(db, clock_at("2026-11-25T03:40:00+00:00"))
    decision = await resolver.evaluate(
        "mrcet", SlotRef(day_of_week=3, start_time=time(9, 30), end_time=time(10, 20))
    )
    assert decision.allowed, decision
    assert decision.reason == "ok"
    assert decision.local_date == date(2026, 11, 25)
    assert decision.term.id == "term_2026_1"


async def test_slot_window_denies_a_sunday_even_if_the_slot_matches(db):
    resolver = SessionWindowResolver(db, clock_at("2026-11-29T03:40:00+00:00"))
    decision = await resolver.evaluate(
        "mrcet", SlotRef(day_of_week=7, start_time=time(9, 30), end_time=time(10, 20))
    )
    assert not decision.allowed
    assert decision.reason == "not_teaching_day"


async def test_slot_window_denies_wrong_weekday(db):
    resolver = SessionWindowResolver(db, clock_at("2026-11-25T03:40:00+00:00"))
    decision = await resolver.evaluate(
        "mrcet", SlotRef(day_of_week=2, start_time=time(9, 30), end_time=time(10, 20))
    )
    assert decision.reason == "wrong_day"


async def test_slot_window_denies_outside_grace_window(db):
    resolver = SessionWindowResolver(db, clock_at("2026-11-25T06:40:00+00:00"))
    decision = await resolver.evaluate(
        "mrcet", SlotRef(day_of_week=3, start_time=time(9, 30), end_time=time(10, 20))
    )
    assert decision.reason == "outside_window"


async def test_follows_day_slot_is_accepted_on_the_substituted_day(db):
    db.add(
        CalendarDeclaration(
            institution_id="mrcet",
            starts_on=date(2026, 12, 1),
            name="Tuesday follows Monday",
            category_code="holiday",
            follows_day=1,
            scope_type="institution",
        )
    )
    await db.commit()
    # 1 Dec 2026 is a Tuesday; the Monday slot must be valid.
    resolver = SessionWindowResolver(db, clock_at("2026-12-01T03:40:00+00:00"))
    decision = await resolver.evaluate(
        "mrcet", SlotRef(day_of_week=1, start_time=time(9, 30), end_time=time(10, 20))
    )
    assert decision.allowed, decision


async def test_missing_slot_times_fail_closed(db):
    resolver = SessionWindowResolver(db, clock_at("2026-11-25T03:40:00+00:00"))
    decision = await resolver.evaluate(
        "mrcet", SlotRef(day_of_week=3, start_time=None, end_time=time(10, 20))
    )
    assert decision.reason == "no_slot_times"


async def test_unknown_term_fails_closed(db):
    resolver = SessionWindowResolver(db, clock_at("2026-11-25T03:40:00+00:00"))
    decision = await resolver.evaluate(
        "mrcet",
        SlotRef(
            day_of_week=3,
            start_time=time(9, 30),
            end_time=time(10, 20),
            term_id="not-a-real-term",
        ),
    )
    assert decision.reason == "term_closed"


async def test_no_term_on_date_fails_closed(db):
    resolver = SessionWindowResolver(db, clock_at("2027-08-01T03:40:00+00:00"))
    decision = await resolver.evaluate(
        "mrcet", SlotRef(day_of_week=7, start_time=time(9, 30), end_time=time(10, 20))
    )
    assert decision.reason == "no_term"


def test_session_policy_validates_configuration():
    with pytest.raises(ValueError):
        SessionPolicy(start_grace_minutes=-1)


# --- Export calendar consumption ------------------------------------------


async def test_export_working_days_follow_the_calendar(db):
    from app.services.academic.attendance_export_service import get_resolved_working_days

    start, end = date(2026, 11, 25), date(2026, 11, 29)
    days = await get_resolved_working_days(db, "mrcet", start, end)
    assert date(2026, 11, 29) not in days  # Sunday is a weekly off-day

    db.add(
        CalendarDeclaration(
            institution_id="mrcet",
            starts_on=date(2026, 11, 29),
            name="Special working Sunday",
            category_code="working",
            scope_type="institution",
        )
    )
    db.add(
        CalendarDeclaration(
            institution_id="mrcet",
            starts_on=date(2026, 11, 26),
            name="College holiday",
            category_code="holiday",
            scope_type="institution",
        )
    )
    await db.commit()

    days = await get_resolved_working_days(db, "mrcet", start, end)
    assert date(2026, 11, 29) in days  # working override
    assert date(2026, 11, 26) not in days  # weekday holiday
