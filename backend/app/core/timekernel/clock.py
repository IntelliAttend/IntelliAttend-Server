"""Tenant-local clock and the canonical units of time.

Rules (see TODO.md "Time & Calendar kernel"):

* an **instant** is always stored as UTC (``timestamptz``)
* a **date** and a **class time** are tenant-local, from ``institutions.timezone``
* a **weekday** is ISO: 1=Monday .. 7=Sunday (never ``date.weekday()``'s 0=Mon)
* a **duration** is an integer number of minutes

``Clock`` is injectable so tests can fix "now" and still exercise timezone
conversion. Production callers use :func:`context_clock`, which reads the
current tenant's timezone through :mod:`app.core.time`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from datetime import time as dt_time
from typing import Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.config import settings


def validate_timezone(name: str) -> str:
    """Fail fast on a non-IANA timezone rather than silently using UTC."""
    if not name or not isinstance(name, str):
        raise ValueError(f"Invalid timezone: {name!r}")
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"Invalid IANA timezone: {name!r}") from exc
    return name


def time_to_minutes(value: dt_time | datetime | str | None) -> int | None:
    """Convert a wall-clock time to minutes since local midnight.

    Accepts ``datetime.time``, ``datetime`` and ``"HH:MM[:SS]"``. Returns
    ``None`` for missing/unparseable input — callers must fail closed instead
    of turning a bad value into 00:00 and silently allowing a session.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.hour * 60 + value.minute
    if isinstance(value, dt_time):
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


@dataclass(frozen=True)
class Clock:
    """A tenant's clock. All conversions go through the IANA zone."""

    timezone_name: str
    _utc_now: Callable[[], datetime] = field(
        default=lambda: datetime.now(UTC), compare=False, repr=False
    )

    def __post_init__(self) -> None:
        validate_timezone(self.timezone_name)

    @property
    def zone(self) -> ZoneInfo:
        return ZoneInfo(self.timezone_name)

    def now_utc(self) -> datetime:
        """Current instant, always tz-aware UTC."""
        value = self._utc_now()
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def now_local(self) -> datetime:
        """Current instant in the tenant's timezone (tz-aware)."""
        return self.now_utc().astimezone(self.zone)

    def today(self) -> date:
        """Current *tenant-local* date."""
        return self.now_local().date()

    def local_date(self, instant: datetime) -> date:
        """Tenant-local date of an instant. Naive datetimes are treated as UTC."""
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=UTC)
        return instant.astimezone(self.zone).date()

    def minutes_since_midnight(self, instant: datetime | None = None) -> int:
        """Minutes since local midnight, in the tenant's timezone."""
        local = self.now_local() if instant is None else self.to_local(instant)
        return local.hour * 60 + local.minute

    def iso_weekday(self, instant: datetime | None = None) -> int:
        """ISO weekday: 1=Monday .. 7=Sunday, in the tenant's timezone."""
        local = self.now_local() if instant is None else self.to_local(instant)
        return local.isoweekday()

    def to_local(self, instant: datetime) -> datetime:
        """Convert an instant to tenant-local wall time (tz-aware)."""
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=UTC)
        return instant.astimezone(self.zone)

    def to_utc(self, local: datetime) -> datetime:
        """Attach the tenant zone to a naive wall time and convert to UTC.

        Around a DST gap the attached offset is the one in effect *before*
        the transition. This is deterministic and adequate for timetables;
        for instants always use :meth:`now_utc` instead.
        """
        if local.tzinfo is None:
            local = local.replace(tzinfo=self.zone)
        return local.astimezone(UTC)


def clock_for_timezone(timezone_name: str | None = None) -> Clock:
    """Clock for an explicit IANA zone, falling back to the platform default."""
    return Clock(validate_timezone(timezone_name or settings.TIMEZONE))


def server_time_payload(clock: Clock | None = None) -> dict:
    """One clock payload for every client (apps, boards and reports).

    The aliases exist because shipped clients read different field names; all
    of them carry the same server instant. Never derive this from device time.
    """
    active = clock or context_clock()
    now = active.now_utc()
    epoch_ms = int(now.timestamp() * 1000)
    return {
        "server_time": now.isoformat(),
        "server_now": now.isoformat(),
        "epoch_ms": epoch_ms,
        "timestamp_ms": epoch_ms,
        "server_time_ms": epoch_ms,
        "timezone": active.timezone_name,
        "local_time": active.to_local(now).isoformat(),
    }


def context_clock() -> Clock:
    """Clock for the current request's tenant, or the platform default.

    Background jobs must set the tenant context first (``set_tenant_context``);
    otherwise they get the platform clock, which is correct for jobs that are
    genuinely cross-tenant but wrong for a school-specific job.
    """
    from app.core.time import current_timezone

    return clock_for_timezone(current_timezone())
