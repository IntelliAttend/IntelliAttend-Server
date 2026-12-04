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
from typing import Callable
from zoneinfo import ZoneInfo

from app.core import time as time_module
from app.core.config import settings
from app.core.time import time_to_minutes  # one conversion implementation


def validate_timezone(name: str) -> str:
    """Fail fast on a non-IANA timezone rather than silently using UTC."""
    time_module.zone_for(name)
    return name


@dataclass(frozen=True)
class Clock:
    """A tenant's clock. All conversions go through the IANA zone."""

    timezone_name: str
    _utc_now: Callable[[], datetime] = field(
        default=lambda: time_module.utc_now(), compare=False, repr=False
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
        minutes = time_to_minutes(local)
        return minutes if minutes is not None else 0

    def iso_weekday(self, instant: datetime | None = None) -> int:
        """ISO weekday: 1=Monday .. 7=Sunday, in the tenant's timezone."""
        local = self.now_local() if instant is None else self.to_local(instant)
        return local.isoweekday()

    def to_local(self, instant: datetime) -> datetime:
        """Convert an instant to tenant-local wall time (tz-aware)."""
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=UTC)
        return instant.astimezone(self.zone)

    def to_utc(
        self, local: datetime, *, fold: int = 0, strict: bool = False
    ) -> datetime:
        """Naive local wall time -> UTC in this tenant's zone, DST-safe.

        A spring-forward gap shifts to the first valid post-gap instant by
        default, or raises when ``strict``. A fall-back overlap uses
        ``fold=0`` (first occurrence) unless ``fold=1`` is requested.
        Delegates to :func:`app.core.time.local_to_utc` — the only conversion
        implementation. For instants use :meth:`now_utc` instead.
        """
        return time_module.local_to_utc(local, self.zone, fold=fold, strict=strict)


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
