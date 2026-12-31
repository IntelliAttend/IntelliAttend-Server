"""Calendar administration: categories, typed payloads and authority."""

from __future__ import annotations

from datetime import date, time

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.timekernel.registry import CALENDAR_SOURCES
from app.models.base import Base
from app.models.calendar_day_task import CalendarDayTask
from app.models.calendar_declaration import CalendarDeclaration
from app.models.calendar_source import CalendarSource
from app.models.exam_session import ExamSession
from app.models.institution import Institution
from app.models.period_grid import PeriodGrid, TimePattern
from app.services.academic.calendar_admin_service import (
    CalendarAdminService,
    CalendarConflictError,
    CalendarDeclarationInput,
    assert_authority,
)
from app.services.academic.calendar_day_task_service import (
    CalendarDayTaskService,
    DayTaskInput,
)


class FakeCtx:
    def __init__(self, role: str, department_id: str | None = None, permissions=None) -> None:
        self.role = role
        self.department_id = department_id
        self.permissions = permissions if permissions is not None else frozenset()


@pytest.fixture
async def calendar_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(
            Base.metadata.create_all,
            tables=[
                Institution.__table__,
                CalendarDeclaration.__table__,
                CalendarDayTask.__table__,
                CalendarSource.__table__,
                ExamSession.__table__,
                PeriodGrid.__table__,
                TimePattern.__table__,
            ],
        )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(Institution(id="mrcet", name="MRCET", slug="mrcet", timezone="Asia/Kolkata"))
        session.add(Institution(id="west", name="West", slug="west", timezone="America/New_York"))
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


def declaration(**overrides) -> CalendarDeclarationInput:
    values = {
        "name": "Diwali",
        "start_date": date(2026, 11, 8),
        "category_code": "holiday",
        "reason_code": "festival",
        "notes": "College closed",
        "scope_type": "institution",
    }
    values.update(overrides)
    return CalendarDeclarationInput(**values)


async def test_create_stores_authority_and_full_metadata(calendar_db):
    row = await CalendarAdminService(calendar_db).create(
        "mrcet",
        declaration(
            end_date=date(2026, 11, 10),
            reason_code="government",
            is_half_day=True,
            half_day_part="second",
            half_day_boundary_time=time(13, 0),
        ),
        "admin-1",
    )
    assert row["end_date"] == "2026-11-10"
    assert row["category_code"] == "holiday"
    assert row["source_module"] == "attendance_core"
    assert row["is_half_day"] is True
    assert row["half_day_boundary_time"] == "13:00"
    assert row["declared_by"] == "admin-1"
    assert row["declared_at"] is not None


async def test_same_category_overlap_rejected_but_other_categories_allowed(calendar_db):
    service = CalendarAdminService(calendar_db)
    await service.create("mrcet", declaration(end_date=date(2026, 11, 10)), "admin-1")
    with pytest.raises(CalendarConflictError):
        await service.create(
            "mrcet", declaration(name="Other", start_date=date(2026, 11, 10)), "admin-1"
        )
    # Exam + holiday + plan can coexist on the same date and scope.
    exam = await service.create(
        "mrcet",
        declaration(
            name="Mid-semester exam",
            category_code="exam",
            payload={"exam_name": "Mid-sem", "series": "I-Sem"},
        ),
        "exam-cell-1",
    )
    assert exam["category_code"] == "exam"
    assert exam["payload"]["exam_name"] == "Mid-sem"
    assert len(await service.list("mrcet", year=2026)) == 2


async def test_day_profile_resolves_a_declaration_for_the_panel(calendar_db):
    service = CalendarAdminService(calendar_db)
    await service.create(
        "mrcet",
        declaration(
            name="Labour day",
            category_code="holiday",
            start_date=date(2026, 5, 1),
            reason_code="government",
        ),
        "admin-1",
    )
    profile = await service.day_profile("mrcet", date(2026, 5, 1))
    assert profile["teaching_state"] == "holiday"
    assert profile["is_teaching_day"] is False
    assert profile["declarations"][0]["name"] == "Labour day"
    assert set(profile["working_days"]) == {1, 2, 3, 4, 5, 6}


async def test_calendar_sources_can_be_toggled_without_deleting_items(calendar_db):
    service = CalendarAdminService(calendar_db)
    await service.create("mrcet", declaration(), "admin-1")
    sources = await service.list_sources("mrcet")
    assert {s["code"] for s in sources} == set(CALENDAR_SOURCES)
    updated = await service.update_source(
        "mrcet", "holiday", color="#ff0000", visible_by_default=False
    )
    assert updated["color"] == "#ff0000"
    assert updated["visible_by_default"] is False
    assert len(await service.list("mrcet", year=2026)) == 1


async def test_day_profile_returns_unified_agenda(calendar_db):
    service = CalendarAdminService(calendar_db)
    await service.create(
        "mrcet",
        declaration(name="College holiday", start_date=date(2026, 11, 25)),
        "admin-1",
    )
    task_service = CalendarDayTaskService(calendar_db)
    await task_service.create(
        "mrcet",
        DayTaskInput(target_date=date(2026, 11, 25), title="Staff meeting", start_time=time(9, 0)),
        "admin-1",
    )
    profile = await service.day_profile("mrcet", date(2026, 11, 25))
    assert [item["title"] for item in profile["agenda"]] == ["Staff meeting", "College holiday"]
    assert profile["agenda"][0]["source_code"] == "day_tasks"
    assert profile["agenda"][1]["source_code"] == "holiday"


async def test_admin_has_complete_access_to_exam_category(calendar_db):
    service = CalendarAdminService(calendar_db)
    created = await service.create(
        "mrcet",
        declaration(
            name="End-semester exam",
            category_code="exam",
            payload={"exam_name": "End-sem", "series": "II-Sem"},
        ),
        "admin-1",
    )
    assert created["category_code"] == "exam"
    assert created["declared_by"] == "admin-1"
    edited = await service.update(
        "mrcet",
        created["id"],
        declaration(
            name="End-semester exam (revised)",
            category_code="exam",
            payload={"exam_name": "End-sem", "series": "II-Sem", "session": "FN"},
        ),
        "admin-1",
    )
    assert edited["name"] == "End-semester exam (revised)"
    assert edited["payload"]["session"] == "FN"
    assert await service.delete("mrcet", created["id"]) is True


async def test_update_and_list_are_tenant_scoped(calendar_db):
    service = CalendarAdminService(calendar_db)
    created = await service.create("mrcet", declaration(), "admin-1")

    updated = await service.update(
        "mrcet",
        created["id"],
        declaration(name="Diwali (revised)", reason_code="local"),
        "principal-1",
    )
    assert updated["name"] == "Diwali (revised)"
    assert updated["declared_by"] == "principal-1"
    assert updated["version_no"] == 2

    assert len(await service.list("mrcet", year=2026)) == 1
    assert await service.list("west", year=2026) == []
    with pytest.raises(LookupError):
        await service.update("west", created["id"], declaration(), "admin-1")
    assert await service.delete("west", created["id"]) is False
    assert await service.delete("mrcet", created["id"]) is True


@pytest.mark.parametrize(
    "ctx,category,scope_type,scope_id,allowed",
    [
        (FakeCtx("principal", permissions=frozenset({"config:update"})), "exam", "institution", None, True),
        (FakeCtx("exam_cell", permissions=frozenset({"timetable:publish"})), "exam", "institution", None, True),
        (FakeCtx("admin", permissions=frozenset({"config:update"})), "exam", "institution", None, True),
        (FakeCtx("exam_cell", permissions=frozenset({"timetable:publish"})), "holiday", "institution", None, False),
        (FakeCtx("hod", "cse", permissions=frozenset()), "exam", "department", "cse", False),
        (FakeCtx("admin", permissions=frozenset({"config:update"})), "holiday", "institution", None, True),
        (FakeCtx("principal", permissions=frozenset({"config:update"})), "working", "campus", "main", True),
        (FakeCtx("hod", "cse", permissions=frozenset()), "department", "department", "cse", False),
        (FakeCtx("hod", "cse", permissions=frozenset({"curriculum:update"})), "academic_plan", "department", "cse", True),
        (FakeCtx("hod", "cse", permissions=frozenset({"curriculum:update"})), "academic_plan", "department", "ece", False),
        (FakeCtx("faculty", permissions=frozenset()), "holiday", "institution", None, False),
        (FakeCtx("super_admin", permissions=frozenset()), "holiday", "institution", None, False),
        (FakeCtx("admin", permissions=frozenset()), "holiday", "institution", None, False),
    ],
)
def test_authority_is_category_specific(ctx, category, scope_type, scope_id, allowed):
    if allowed:
        assert_authority(ctx, category, scope_type, scope_id)
    else:
        with pytest.raises(PermissionError):
            assert_authority(ctx, category, scope_type, scope_id)


@pytest.mark.parametrize(
    "bad",
    [
        {"end_date": date(2026, 11, 7)},
        {"is_half_day": True, "half_day_part": "first"},
        {"is_half_day": True, "half_day_boundary_time": time(13, 0)},
        {"scope_type": "department"},
        {"category_code": "not-a-category"},
        {"reason_code": "not-a-reason"},
        {"follows_day": 9},
        {"category_code": "exam", "follows_day": 1},
        {"category_code": "exam", "payload": {"series": "I-Sem"}},
        {"category_code": "exam", "payload": {"exam_name": "Mid", "bogus": 1}},
        {"category_code": "academic_plan", "payload": {}},
    ],
)
def test_invalid_declarations_are_rejected(bad):
    with pytest.raises(ValueError):
        declaration(**bad).validate()
