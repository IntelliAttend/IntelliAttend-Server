"""Shared field validators used by student and admission schemas.

STUDENT-001/003: a plain ``date`` accepted future dates of birth, and a
length-only ``str`` accepted garbage emails that were then stored as the
account's login identity — making the student unfindable by that email.
"""

import re
from datetime import date
from typing import Any

from app.core.time import today as tenant_today

EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")


def past_date(value: Any) -> Any:
    """Reject a future date of birth. ``None`` is allowed (not supplied)."""
    # A server-local tenant_today() can reject a birthdate that is still in the
    # past in the institution's own timezone; use the tenant-local clock.
    if isinstance(value, date) and not isinstance(value, bool) and value > tenant_today():
        raise ValueError("Date of birth cannot be in the future")
    return value


def email_format(value: Any) -> Any:
    """Reject malformed emails while allowing an omitted/blank optional value."""
    if value is None:
        return value
    if not isinstance(value, str):
        raise ValueError("Email must be a string")
    stripped = value.strip()
    if stripped and not EMAIL_PATTERN.match(stripped):
        raise ValueError("Invalid email address")
    return value
