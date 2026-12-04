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

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_WEEKDAY_NAMES = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)


def zone_for(name: str) -> ZoneInfo:
    """Resolve an IANA zone name, failing fast on a bad value."""
    if not name or not isinstance(name, str):
        raise ValueError(f"Invalid timezone: {name!r}")
    try:
        return ZoneInfo(name)
    except (ValueError, KeyError) as exc:
        raise ValueError(f"Invalid IANA timezone: {name!r}") from exc


def time_to_minutes(value: time | datetime | str | None) -> int | None:
    """Canonical wall-clock -> minutes-since-midnight conversion.

    Returns ``None`` for missing/unparseable input so callers fail closed
    instead of turning a bad value into 00:00.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.hour * 60 + value.minute
    if isinstance(value, time):
        return value.hour * 60 + value.minute
    if isinstance(value, str):
        parts = value.strip().split(":")
        try:
            hour, minute = int(parts[0]), int(parts[1])
        except (ValueError, IndexError):
            return None
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None
        return hour * 60 + minute
    return None


def weekday_name(dt: datetime) -> str:
    """Locale-independent English weekday name for a local datetime."""
    return _WEEKDAY_NAMES[dt.isoweekday() - 1]


class ClientEpochOutOfBoundsError(ValueError):
    """A device-supplied epoch is too far from the server's receipt instant."""


def validate_client_epoch(
    seconds: int | None, *, now: datetime | None = None
) -> datetime | None:
    """Bound a client epoch and convert it to an aware UTC instant.

    ``None``/0 means an unsynced device: there is no device instant to trust,
    so the result is NULL and the server's received-at remains authoritative.
    A bounded epoch is accepted only as *metadata* — decisions still use the
    server instant. Values too far in the future or unrealistically stale are
    rejected rather than silently stored.
    """
    if seconds is None or seconds == 0:
        return None
    if seconds < 0:
        raise ClientEpochOutOfBoundsError("client epoch cannot be negative")
    reference = now or utc_now()
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=UTC)
    delta = reference.timestamp() - seconds
    if delta > settings.TRANSPORT_EPOCH_MAX_AGE_SECONDS:
        raise ClientEpochOutOfBoundsError(
            f"client epoch is older than {settings.TRANSPORT_EPOCH_MAX_AGE_SECONDS}s"
        )
    if -delta > settings.TRANSPORT_EPOCH_FUTURE_SKEW_SECONDS:
        raise ClientEpochOutOfBoundsError(
            f"client epoch is more than {settings.TRANSPORT_EPOCH_FUTURE_SKEW_SECONDS}s in the future"
        )
    try:
        return EPOCH + timedelta(seconds=seconds)
    except OverflowError as exc:  # pragma: no cover - schema bounds this already
        raise ClientEpochOutOfBoundsError("client epoch is out of range") from exc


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
        return zone_for(tz)
    except ValueError:
        logger.warning("Invalid timezone %r; falling back to %s", tz, settings.TIMEZONE)
        return zone_for(settings.TIMEZONE)


def now() -> datetime:
    """Current instant in the tenant's timezone (tz-aware)."""
    return utc_now().astimezone(current_zone())


def today() -> date:
    """Current date in the tenant's timezone."""
    return now().date()


def minutes_since_midnight(dt: datetime | None = None) -> int:
    """Minutes since midnight of `dt` (or now) in the tenant's timezone."""
    if dt is None:
        dt = now()
    elif dt.tzinfo is not None:
        dt = dt.astimezone(current_zone())
    minutes = time_to_minutes(dt)
    return minutes if minutes is not None else 0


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
    """The one authoritative 'now': an aware UTC instant.

    Clock, tests and every conversion in this module route through here, so
    freezing this function freezes the whole stack.
    """
    return datetime.now(UTC)


def to_tenant_date(value: datetime, tz: str | None = None) -> date:
    """Resolve a UTC instant to the calendar date of a tenant's timezone.

    A naive datetime is interpreted as UTC rather than server-local time.
    """
    zone = zone_for(tz or current_timezone())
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
