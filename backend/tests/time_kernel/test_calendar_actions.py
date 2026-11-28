"""Calendar action tests — precise time triggers, module gating, idempotency."""

from __future__ import annotations

from datetime import date, time

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.base import Base
from app.models.calendar_action import CalendarAction
from app.models.institution import Institution
from app.services.academic.calendar_action_service import (
    CalendarActionError,
    CalendarActionInput,
    CalendarActionService,
    assert_action_authority,
)


class FakeCtx:
    def __init__(self, role: str) -> None:
        self.role = role


@pytest.fixture
async def action_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=[Institution.__table__, CalendarAction.__table__])
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(Institution(id="mrcet", name="MRCET", slug="mrcet", timezone="Asia/Kolkata"))
        session.add(Institution(id="west", name="West", slug="west", timezone="America/New_York"))
        await session.commit()
        yield session
    await engine.dispose()


def action(**overrides) -> CalendarActionInput:
    values = {
        "name": "Release results at midnight",
        "action_type": "result.release",
        "module_code": "admin_console",
        "trigger_type": "time",
        "trigger_date": date(2026, 12, 16),
        "trigger_time": time(0, 0),
        "payload": {"exam_name": "End-sem", "audience": "students"},
    }
    values.update(overrides)
    return CalendarActionInput(**values)


async def test_precise_time_triggers_and_module_gating(action_db):
    service = CalendarActionService(action_db)
    await service.create("mrcet", action(), "admin-1")
    await service.create(
        "mrcet",
        action(name="Release at noon", trigger_time=time(12, 0)),
        "admin-1",
    )
    await service.create("west", action(), "admin-1")

    midnight = await service.due(
        "mrcet", date(2026, 12, 16), time(0, 0), None, {"admin_console"}
    )
    noon = await service.due("mrcet", date(2026, 12, 16), time(12, 0), None, {"admin_console"})
    wrong_module = await service.due("mrcet", date(2026, 12, 16), time(12, 0), None, {"notifications"})

    assert len(midnight) == 1
    assert midnight[0]["trigger_time"] == "00:00"
    assert {item["trigger_time"] for item in noon} == {"00:00", "12:00"}
    assert wrong_module == []
    west_due = await service.due("west", date(2026, 12, 16), time(0, 0), None, {"admin_console"})
    assert len(west_due) == 1
    assert all(item["institution_id"] == "west" for item in west_due)


async def test_disabled_and_calendar_event_and_threshold_triggers(action_db):
    service = CalendarActionService(action_db)
    await service.create("mrcet", action(enabled=False), "admin-1")

    event = action(
        name="Board exam announcement",
        action_type="calendar.announce",
        module_code="notifications",
        trigger_type="calendar_event",
        trigger_date=None,
        trigger_time=None,
        source_code="exam",
        payload={"title": "Exam tomorrow", "body": "Check seating"},
    )
    await service.create("mrcet", event, "admin-1")

    await service.create(
        "mrcet",
        action(
            name="Reorder stock",
            action_type="inventory.reorder",
            module_code="resources",
            trigger_type="threshold",
            trigger_date=None,
            trigger_time=None,
            payload={"item_code": "PAPER-A4", "threshold": 10, "quantity": 50},
        ),
        "admin-1",
    )

    no_profile = await service.due(
        "mrcet", date(2026, 12, 16), time(9, 0), None, {"admin_console", "notifications", "resources"}
    )
    assert no_profile == []

    profile = {
        "agenda": [{"source_code": "exam"}],
        "declarations": [],
    }
    with_event = await service.due(
        "mrcet", date(2026, 12, 16), time(9, 0), profile, {"notifications"}
    )
    assert [item["action_type"] for item in with_event] == ["calendar.announce"]


async def test_dispatch_is_idempotent_per_local_date(action_db):
    service = CalendarActionService(action_db)
    created = await service.create("mrcet", action(), "admin-1")
    first = await service.dispatch("mrcet", created["id"], date(2026, 12, 16))
    second = await service.dispatch("mrcet", created["id"], date(2026, 12, 16))
    next_day = await service.dispatch("mrcet", created["id"], date(2026, 12, 17))
    assert first["dispatch_count"] == 1
    assert second["dispatch_count"] == 1
    assert next_day["dispatch_count"] == 2


def test_action_authority_and_validation():
    assert_action_authority(FakeCtx("admin"), "result.release")
    assert_action_authority(FakeCtx("exam_cell"), "smartboard.exam_context")
    with pytest.raises(PermissionError):
        assert_action_authority(FakeCtx("faculty"), "result.release")

    with pytest.raises(CalendarActionError):
        action(payload={"exam_name": "End-sem", "bogus": 1}).validate()
    with pytest.raises(CalendarActionError):
        action(module_code="smartboard").validate()
    with pytest.raises(CalendarActionError):
        action(trigger_type="calendar_event").validate()
