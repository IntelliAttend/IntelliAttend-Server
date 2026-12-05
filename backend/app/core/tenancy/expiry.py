"""Timezone-safe expiry comparisons.

Expiry columns from the ORM can be naive on SQLite and aware on PostgreSQL.
Treat naive values as UTC, never server-local, and compare only aware instants.
"""

from __future__ import annotations

from datetime import UTC, datetime


def as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def is_expired(value: datetime | None, *, now: datetime | None = None) -> bool:
    """True when an expiry instant has passed. Naive values are treated as UTC."""
    expiry = as_utc(value)
    if expiry is None:
        return False
    reference = as_utc(now) or datetime.now(UTC)
    return expiry <= reference
