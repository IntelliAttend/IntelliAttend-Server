"""Item 4 regression tests: one clock, tenant-local weekdays, unified freezer."""

from __future__ import annotations

from datetime import UTC, datetime, time
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

BACKEND = Path(__file__).resolve().parents[2]

# 02:00 UTC is already Wednesday in Kolkata but still Tuesday in New York.
SPLIT_INSTANT = datetime(2026, 11, 25, 2, 0, tzinfo=UTC)


def _tenant(tz: str):
    from app.core.tenancy.context import TenantContext, set_tenant_context

    set_tenant_context(TenantContext(tenant_id="tenant-x", timezone=tz))


def test_timetable_assignment_uses_tenant_timezone_not_ist(monkeypatch):
    from app.core.tenancy.context import clear_tenant_context
    from app.services.academic import timetable_assignment_service as tas

    monkeypatch.setattr("app.core.time.utc_now", lambda: SPLIT_INSTANT)
    try:
        _tenant("Asia/Kolkata")
        assert tas._current_weekday_name() == "Wednesday"

        _tenant("America/New_York")
        assert tas._current_weekday_name() == "Tuesday"
        assert tas._current_weekday_name() != "Wednesday"

        # The fallback query itself is scoped to that tenant-local weekday.
        captured: dict = {}
        monkeypatch.setattr(tas, "redis_client", None, raising=False)

        async def fake_find(*, filters):
            captured.update(filters)
            return []

        monkeypatch.setattr(tas.TimetableAssignmentService, "find", fake_find)
        import asyncio

        asyncio.run(tas.TimetableAssignmentService.get_distinct_section_ids())
        assert captured["day_of_week"] == "Tuesday"
    finally:
        clear_tenant_context()

    src = (
        BACKEND / "app" / "services" / "academic" / "timetable_assignment_service.py"
    ).read_text(encoding="utf-8")
    assert "hours=5, minutes=30" not in src
    assert "_current_weekday_name()" in src


@pytest.mark.asyncio
async def test_period_alert_scan_uses_injected_clock(monkeypatch):
    from app.services.notification import period_alert_service as pas

    # If the scan falls back to app.core.time, these raise and the test fails.
    def _forbidden(*args, **kwargs):
        raise AssertionError("period alert scan must use Clock, not app.core.time")

    monkeypatch.setattr("app.core.time.now", _forbidden)
    monkeypatch.setattr("app.core.time.today", _forbidden)

    fixed = pas.Clock(
        "Asia/Kolkata",
        _utc_now=lambda: datetime(2026, 11, 25, 4, 29, tzinfo=UTC),  # 09:59 IST
    )
    slot = SimpleNamespace(
        id=101,
        faculty_id="fac-1",
        course_code="CSE101",
        section_id="A",
        room_id="4114",
        start_time=time(10, 0),
    )

    class _Day:
        is_teaching_day = True
        teaching_window_start = None
        teaching_window_end = None
        timetable_weekday = 3

    class _Calendar:
        def __init__(self, session):
            pass

        async def effective_day(self, tenant_id, day):
            return _Day()

    class _Result:
        def scalars(self):
            return self

        def all(self):
            return [slot]

    class _Session:
        async def execute(self, stmt):
            return _Result()

    class _Factory:
        async def __aenter__(self):
            return _Session()

        async def __aexit__(self, *args):
            return False

    sent: list[tuple] = []

    async def fake_send(slot, institution_id, window, faculty):
        sent.append((institution_id, window, faculty))

    monkeypatch.setattr(pas, "CalendarResolver", _Calendar)
    monkeypatch.setattr(pas, "get_session_factory", lambda: _Factory)
    monkeypatch.setattr(
        pas.PeriodAlertService, "_fetch_today_overrides", lambda day: asyncio_empty_dict()
    )
    monkeypatch.setattr(pas.PeriodAlertService, "_get_redis", lambda: asyncio_none())
    monkeypatch.setattr(pas.PeriodAlertService, "_send_alert", fake_send)

    await pas.PeriodAlertService._scan_upcoming_periods("mrcet", fixed)
    assert sent == [("mrcet", 1, "fac-1")]

    src = (
        BACKEND / "app" / "services" / "notification" / "period_alert_service.py"
    ).read_text(encoding="utf-8")
    assert "from app.core import time as time_mod" not in src
    assert "context_clock()" in src


async def asyncio_empty_dict():
    return {}


async def asyncio_none():
    return None


def test_frozen_clock_controls_time_module_and_context_clock(frozen_clock):
    from app.core import time as time_module
    from app.core.tenancy.context import clear_tenant_context
    from app.core.timekernel import context_clock
    from app.core.timekernel.clock import Clock

    try:
        _tenant("America/New_York")
        assert time_module.utc_now() == frozen_clock.instant
        assert context_clock().now_utc() == frozen_clock.instant
        assert context_clock().timezone_name == "America/New_York"
        # A plain Clock also picks up the freeze through utc_now().
        assert Clock("Asia/Kolkata").now_utc() == frozen_clock.instant

        later = frozen_clock.advance(hours=1)
        assert context_clock().now_utc() == later
        assert time_module.utc_now() == later
        assert Clock("Asia/Kolkata").now_utc() == later
    finally:
        clear_tenant_context()


def test_clock_conversions_live_in_one_module():
    from app.core import time as time_module
    from app.core.timekernel.clock import time_to_minutes

    assert time_to_minutes is time_module.time_to_minutes
    assert time_module.time_to_minutes("09:30") == 570
    assert time_module.zone_for("Asia/Kolkata") == ZoneInfo("Asia/Kolkata")
    with pytest.raises(ValueError):
        time_module.zone_for("Mars/Olympus")
