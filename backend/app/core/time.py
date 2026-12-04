"""Tenant-local time — the single place "now" and "today" come from.

I9 (MULTITENANCY.md): a scheduler, an export and a SmartBoard must agree on
what today is, and "today" is a property of the institution's timezone, not
of the server's. Every call site that previously inlined
`Asia/Kolkata` goes through here instead.

Resolution order:
  1. the request's TenantContext timezone (set by `authorize()`, from
     `institutions.timezone`)
  2. `settings.TIMEZONE` — the platform default for background jobs and
     anything running without a request

Background jobs that belong to one institution should set the tenant
context first (`set_tenant_context`), not pass a timezone around.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.core.config import settings

logger = logging.getLogger(__name__)


def current_timezone() -> str:
    """IANA timezone for the current tenant, else the platform default."""
    try:
        from app.core.tenancy.context import get_tenant_context

        ctx = get_tenant_context()
        if ctx is not None and getattr(ctx, "timezone", None):
            return ctx.timezone  # type: ignore[return-value]
    except Exception:  # pragma: no cover - tenancy import failure must not break time
        pass
    return settings.TIMEZONE


def current_zone() -> ZoneInfo:
    tz = current_timezone()
    try:
        return ZoneInfo(tz)
    except Exception:
        logger.warning("Invalid timezone %r; falling back to %s", tz, settings.TIMEZONE)
        return ZoneInfo(settings.TIMEZONE)


def now() -> datetime:
    """Current instant in the tenant's timezone (tz-aware)."""
    return datetime.now(current_zone())


def today() -> date:
    """Current date in the tenant's timezone."""
    return now().date()


def minutes_since_midnight(dt: datetime | None = None) -> int:
    """Minutes since midnight of `dt` (or now) in the tenant's timezone."""
    if dt is None:
        dt = now()
    elif dt.tzinfo is not None:
        dt = dt.astimezone(current_zone())
    return dt.hour * 60 + dt.minute


def day_of_week(dt: datetime | None = None) -> int:
    """ISO day of week (1=Mon..7=Sun) for `dt` (or now) in the tenant timezone."""
    if dt is None:
        dt = now()
    elif dt.tzinfo is not None:
        dt = dt.astimezone(current_zone())
    return dt.isoweekday()


def to_utc(dt: datetime) -> datetime:
    """Convert a tenant-local (or naive-as-tenant) datetime to UTC."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=current_zone())
    return dt.astimezone(UTC)


def utc_now() -> datetime:
    """Current instant in UTC — for storing timestamptz values."""
    return datetime.now(UTC)


def to_tenant_date(value: datetime, tz: str | None = None) -> date:
    """Resolve a UTC instant to the calendar date of a tenant's timezone.

    A naive datetime is interpreted as UTC rather than server-local time.
    """
    zone = ZoneInfo(tz or current_timezone())
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(zone).date()


def tenant_today(tz: str | None = None) -> date:
    """Current tenant-local date, explicit timezone optional."""
    return to_tenant_date(utc_now(), tz)


def is_past_cutoff(
    cutoff: date,
    *,
    instant: datetime | None = None,
    tz: str | None = None,
) -> bool:
    """Cutoff evaluation for late fees and similar date gates.

    Uses the tenant-local date of ``instant`` (default: now), never the
    server's local date.
    """
    resolved = to_tenant_date(instant or utc_now(), tz)
    return resolved > cutoff


def date_range(start: date, end: date) -> list[date]:
    """Inclusive list of dates — used by holiday/calendar walks."""
    out: list[date] = []
    d = start
    while d <= end:
        out.append(d)
        d += timedelta(days=1)
    return out
