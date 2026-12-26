"""Authoritative backend role set for RFID credentials and zone policies."""

from __future__ import annotations

SUPPORTED_ROLES: frozenset[str] = frozenset(
    {"student", "faculty", "hod", "principal", "admin", "registrar", "watchman"}
)


def unsupported_roles(roles: list[str] | tuple[str, ...] | set[str] | None) -> list[str]:
    if not roles:
        return []
    return [role for role in roles if role not in SUPPORTED_ROLES]


def filter_supported_roles(roles: list[str] | None) -> list[str] | None:
    """Drop only unsupported values; preserve order and return None for None."""
    if roles is None:
        return None
    return [role for role in roles if role in SUPPORTED_ROLES]
