"""Regression tests for the faculty period alert clock.

The old service used ``date.today()`` (server-local), a 0-index weekday and
``datetime.now(UTC).time()`` against local slot times. These tests pin the
new tenant-local, calendar-aware behaviour.
"""

from __future__ import annotations

from datetime import date, datetime, time

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.timekernel import Clock
from app.models.base import Base
from app.models.calendar_declaration import CalendarDeclaration
from app.models.enrollment import TimetableOverride, TimetableSlot
from app.models.institution import Institution
from app.models.period_grid import PeriodGrid, TimePattern
from app.services.notification import period_alert_service as alerts


@pytest.fixture
async def alert_db(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [
        Institution.__table__,
        TimetableSlot.__table__,
        TimetableOverride.__table__,
        CalendarDeclaration.__table__,
        PeriodGrid.__table__,
        TimePattern.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(Institution(id="mrcet", name="MRCET", slug="mrcet", timezone="Asia/Kolkata"))
        session.add(
            Institution(id="west", name="West", slug="west", timezone="America/New_York")
        )
        await session.commit()
    monkeypatch.setattr(alerts, "get_session_factory", lambda: factory)

    sent: list[tuple[str, int]] = []

    async def fake_send(slot, institution_id, window, effective_faculty=None):
        sent.append((institution_id, window))

    monkeypatch.setattr(alerts.PeriodAlertService, "_send_alert", fake_send)
    monkeypatch.setattr(alerts.PeriodAlertService, "_send_reminder", fake_send)

    async def no_redis():
        return None

    monkeypatch.setattr(alerts.PeriodAlertService, "_get_redis", no_redis)
    yield factory, sent
    await engine.dispose()


def fixed_clock(instant: str) -> Clock:
    return Clock("Asia/Kolkata", _utc_now=lambda: datetime.fromisoformat(instant))


async def add_slot(factory, institution_id: str, day: int, start: time) -> None:
    async with factory() as session:
        session.add(
            TimetableSlot(
                institution_id=institution_id,
                course_code="TEST",
                faculty_id="faculty-1",
                section_id="4A",
                slot_type="regular",
                day_of_week=day,
                start_time=start,
                end_time=time(10, 50),
            )
        )
        await session.commit()


async def run_scan(monkeypatch, clock: Clock) -> None:
    async def clocks():
        return [("mrcet", clock)]

    monkeypatch.setattr(alerts.PeriodAlertService, "_tenant_clocks", clocks)
    await alerts.PeriodAlertService._scan_upcoming_periods()


async def test_local_10am_is_not_interpreted_as_utc(alert_db, monkeypatch):
    factory, sent = alert_db
    # 04:29 UTC == 09:59 IST: one minute before a 10:00 local class.
    await add_slot(factory, "mrcet", 3, time(10, 0))  # Wednesday, ISO 3
    await run_scan(monkeypatch, fixed_clock("2026-11-25T04:29:00+00:00"))
    assert ("mrcet", 1) in sent


async def test_sunday_slot_is_skipped(alert_db, monkeypatch):
    factory, sent = alert_db
    await add_slot(factory, "mrcet", 7, time(10, 0))  # Sunday, ISO 7
    await run_scan(monkeypatch, fixed_clock("2026-11-29T04:29:00+00:00"))
    assert sent == []


async def test_follows_day_slot_is_alerted(alert_db, monkeypatch):
    factory, sent = alert_db
    async with factory() as session:
        session.add(
            CalendarDeclaration(
                institution_id="mrcet",
                starts_on=date(2026, 12, 1),  # Tuesday
                name="Tuesday follows Monday",
                category_code="holiday",
                follows_day=1,
                scope_type="institution",
            )
        )
        await session.commit()
    await add_slot(factory, "mrcet", 1, time(10, 0))  # Monday slot
    await run_scan(monkeypatch, fixed_clock("2026-12-01T04:29:00+00:00"))
    assert ("mrcet", 1) in sent


async def test_tenant_clocks_come_from_institution_timezones(alert_db):
    clocks = await alerts.PeriodAlertService._tenant_clocks()
    by_tenant = dict(clocks)
    assert by_tenant["mrcet"].timezone_name == "Asia/Kolkata"
    assert by_tenant["west"].timezone_name == "America/New_York"


async def test_alerts_are_tenant_scoped(alert_db, monkeypatch):
    factory, sent = alert_db
    await add_slot(factory, "mrcet", 3, time(10, 0))
    # The other tenant has no slot: it must not produce an alert, and no
    # institution_id from a faculty lookup may leak in.
    await run_scan(monkeypatch, fixed_clock("2026-11-25T04:29:00+00:00"))
    assert all(institution_id == "mrcet" for institution_id, _ in sent)
