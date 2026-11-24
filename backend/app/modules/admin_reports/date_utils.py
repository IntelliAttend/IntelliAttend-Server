"""
Date utilities for admin reports.

Converts user-selected local dates (institution timezone) to UTC datetime
ranges for accurate DB queries against naive-UTC timestamps.

The timezone comes from `app.core.time` — the tenant context's
`institutions.timezone`, falling back to the platform default — so two
tenants in different timezones get correct day boundaries.
"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.core import time as time_mod


def _get_tz() -> ZoneInfo:
    return time_mod.current_zone()


def local_date_to_utc_range(d: date) -> tuple[datetime, datetime]:
    """Convert a local calendar date to a naive-UTC [start, end) range.

    Example for IST (UTC+5:30), date = 2026-09-13:
        local_start = 2026-09-13 00:00 IST  →  2026-09-12 18:30 UTC
        local_end   = 2026-09-14 00:00 IST  →  2026-09-13 18:30 UTC
    """
    tz = _get_tz()
    local_start = datetime.combine(d, datetime.min.time(), tzinfo=tz)
    local_end = datetime.combine(d + timedelta(days=1), datetime.min.time(), tzinfo=tz)
    utc_start = local_start.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    utc_end = local_end.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    return utc_start, utc_end


def utc_to_local_date(dt: datetime) -> date:
    """Convert a naive-UTC datetime to the local calendar date it belongs to."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo("UTC"))
    return dt.astimezone(_get_tz()).date()
