from datetime import UTC, datetime
from typing import Any

from sqlalchemy import DateTime
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.types import TypeDecorator

from app.core.database import metadata


class UTCDateTime(TypeDecorator):
    """DateTime that never lets an aware/naive mismatch reach asyncpg.

    Background
    ----------
    asyncpg raises ``TypeError: can't subtract offset-naive and offset-aware
    datetimes`` when a timezone-aware ``datetime`` is bound to a
    ``TIMESTAMP WITHOUT TIME ZONE`` column, and PostgreSQL silently reinterprets
    naive values as the session timezone (Asia/Kolkata) for timestamptz columns.
    Because the ORM's ``timezone`` flag had drifted away from the real column
    type, ordinary writes such as ``row.updated_at = datetime.now(UTC)`` failed
    with a 500 (see the SmartBoard admin panel provision/reset/delete paths).

    Behaviour
    ---------
    * ``timezone=True``  -> declared column is ``TIMESTAMP WITH TIME ZONE``:
      naive values are assumed to be UTC and tagged as UTC; aware values are
      converted to UTC.
    * ``timezone=False`` -> declared column is ``TIMESTAMP WITHOUT TIME ZONE``:
      naive values are assumed to be UTC; aware values are converted to UTC and
      then stripped of tzinfo, so naive UTC is stored, never IST wall clock.

    Values are returned to the caller exactly as the driver produces them, so
    this type never changes read behaviour — it only makes writes safe.
    """

    impl = DateTime
    cache_ok = True

    def __init__(self, timezone: bool = True) -> None:
        super().__init__(timezone=timezone)

    def process_bind_param(self, value: Any, dialect: Any) -> datetime | None:
        if value is None or not isinstance(value, datetime):
            return value

        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        else:
            value = value.astimezone(UTC)

        if self.timezone:
            return value
        return value.replace(tzinfo=None)

    def process_result_value(self, value: Any, dialect: Any) -> datetime | None:
        return value


class Base(DeclarativeBase):
    metadata = metadata
