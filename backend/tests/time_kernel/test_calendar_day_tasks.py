"""Day task service tests — tenant scope, validation and authority."""

from __future__ import annotations

from datetime import date, time

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.base import Base
from app.models.calendar_day_task import CalendarDayTask
from app.models.institution import Institution
from app.services.academic.calendar_day_task_service import (
    CalendarDayTaskService,
    DayTaskError,
    DayTaskInput,
    assert_day_task_authority,
)


class FakeCtx:
    def __init__(self, role: str, permissions=None) -> None:
        self.role = role
        self.permissions = permissions if permissions is not None else frozenset()


@pytest.fixture
async def task_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(
            Base.metadata.create_all,
            tables=[Institution.__table__, CalendarDayTask.__table__],
        )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(Institution(id="mrcet", name="MRCET", slug="mrcet", timezone="Asia/Kolkata"))
        session.add(Institution(id="west", name="West", slug="west", timezone="America/New_York"))
        await session.commit()
        yield session
    await engine.dispose()


def task(**overrides) -> DayTaskInput:
    values = {
        "target_date": date(2026, 11, 25),
        "title": "Invigilation briefing",
        "task_type": "task",
        "status": "planned",
        "start_time": time(9, 0),
        "end_time": time(9, 30),
    }
    values.update(overrides)
    return DayTaskInput(**values)


async def test_create_list_update_status_and_delete(task_db):
    service = CalendarDayTaskService(task_db)
    created = await service.create("mrcet", task(), "admin-1")
    assert created["task_type"] == "task"
    assert created["start_time"] == "09:00"

    assert len(await service.list_for_date("mrcet", date(2026, 11, 25))) == 1
    assert await service.list_for_date("mrcet", date(2026, 11, 26)) == []
    assert await service.list_for_date("west", date(2026, 11, 25)) == []

    updated = await service.update("mrcet", created["id"], task(title="Briefing (revised)"), "admin-1")
    assert updated["title"] == "Briefing (revised)"

    done = await service.set_status("mrcet", created["id"], "done")
    assert done["status"] == "done"

    assert await service.delete("west", created["id"]) is False
    assert await service.delete("mrcet", created["id"]) is True


async def test_marker_counts_for_month_grid(task_db):
    service = CalendarDayTaskService(task_db)
    await service.create("mrcet", task(title="A"), "admin-1")
    await service.create("mrcet", task(title="B"), "admin-1")
    await service.create("mrcet", task(title="C", target_date=date(2026, 11, 26)), "admin-1")
    await service.create("west", task(title="Other tenant"), "admin-1")
    markers = await service.marker_counts("mrcet", date(2026, 11, 1), date(2026, 11, 30))
    assert markers == {"2026-11-25": 2, "2026-11-26": 1}


async def test_all_task_types_are_supported(task_db):
    service = CalendarDayTaskService(task_db)
    for task_type in ("task", "event", "reminder", "follow_up"):
        created = await service.create(
            "mrcet", task(title=task_type, task_type=task_type), "admin-1"
        )
        assert created["task_type"] == task_type
    assert len(await service.list_for_date("mrcet", date(2026, 11, 25))) == 4


def test_day_task_authority_is_admin_only():
    assert_day_task_authority(FakeCtx("admin", permissions=frozenset({"config:update"})))
    for role in ("principal", "exam_cell", "hod", "faculty"):
        with pytest.raises(PermissionError):
            assert_day_task_authority(FakeCtx(role, permissions=frozenset()))
    # fail-closed: admin role with empty permissions is denied
    with pytest.raises(PermissionError):
        assert_day_task_authority(FakeCtx("admin", permissions=frozenset()))


@pytest.mark.parametrize(
    "bad",
    [
        {"title": ""},
        {"task_type": "holiday"},
        {"status": "unknown"},
        {"end_time": time(10, 0), "start_time": None},
        {"start_time": time(10, 0), "end_time": time(9, 0)},
    ],
)
def test_invalid_day_tasks_are_rejected(bad):
    with pytest.raises(DayTaskError):
        task(**bad).validate()
