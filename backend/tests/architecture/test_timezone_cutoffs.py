"""Edge case #3: all operational dates come from the tenant's timezone."""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
FROZEN_UTC = datetime(2026, 12, 4, 20, 0, tzinfo=UTC)


def test_no_raw_server_local_dates_in_operational_paths():
    roots = [
        BACKEND / "app" / "core" / "timekernel",
        BACKEND / "app" / "modules" / "fees",
        BACKEND / "app" / "modules" / "admissions",
        BACKEND / "app" / "services" / "fee_service.py",
        BACKEND / "app" / "services" / "admission_service.py",
        BACKEND / "app" / "services" / "notification" / "period_alert_service.py",
    ]
    forbidden = ("date.today()", "datetime.now().date()", "datetime.utcnow().date()")
    offenders = []
    for root in roots:
        paths = root.rglob("*.py") if root.is_dir() else [root]
        for path in paths:
            for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if any(token in line for token in forbidden):
                    offenders.append(f"{path.relative_to(BACKEND)}:{i}: {line.strip()}")
    assert offenders == [], "raw server-local date usage in operational paths: " + "; ".join(offenders)


def test_midnight_boundary_resolves_different_calendar_days():
    from app.core.time import is_past_cutoff, to_tenant_date
    from app.core.timekernel.clock import Clock

    kolkata = to_tenant_date(FROZEN_UTC, "Asia/Kolkata")
    new_york = to_tenant_date(FROZEN_UTC, "America/New_York")
    assert kolkata == date(2026, 12, 5)
    assert new_york == date(2026, 12, 4)

    # Academic-day resolution uses the same tenant clock.
    assert Clock("Asia/Kolkata", _utc_now=lambda: FROZEN_UTC).today() == date(2026, 12, 5)
    assert Clock("America/New_York", _utc_now=lambda: FROZEN_UTC).today() == date(2026, 12, 4)

    # The same instant crosses a cutoff for Kolkata but not for New York.
    assert is_past_cutoff(date(2026, 12, 4), instant=FROZEN_UTC, tz="Asia/Kolkata") is True
    assert is_past_cutoff(date(2026, 12, 5), instant=FROZEN_UTC, tz="America/New_York") is False


def test_fee_structure_revision_uses_tenant_today():
    service = (BACKEND / "app" / "services" / "fee_service.py").read_text(encoding="utf-8")
    assert "from app.core.time import tenant_today" in service
    assert "effective_from or tenant_today()" in service
