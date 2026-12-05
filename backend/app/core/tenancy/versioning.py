"""Atomic entitlement version bumps.

Any change to module access or to role/capability grants increments the
tenant's entitlement_version in the SAME transaction, so caches keyed by
version cannot serve stale authority after a toggle or revocation.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import update

from app.models.institution import Institution


async def bump_entitlement_version(session: Any, institution_id: str) -> int:
    """Increment and return the new version. Caller owns commit/rollback."""
    current = await session.scalar(
        update(Institution)
        .where(Institution.id == institution_id)
        .values(entitlement_version=Institution.entitlement_version + 1)
        .returning(Institution.entitlement_version)
    )
    return int(current or 1)
