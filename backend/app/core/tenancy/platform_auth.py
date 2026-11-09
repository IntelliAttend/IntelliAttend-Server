"""Resolve a Firebase UID against the platform identity store.

Platform operators live in `platform_admins` — a separate table with no
institution_id column — never in `users`. A UID that exists in `users` is
a school identity, not a platform identity; the two stores never merge.
"""

from __future__ import annotations

import logging
from typing import Any

from app.core.tenancy.errors import TenantMismatchError

logger = logging.getLogger(__name__)


async def resolve_platform_admin(uid: str) -> Any | None:
    """Return the active PlatformAdmin row for a Firebase UID, else None.

    Suspended or missing rows return None: the caller must fail closed.
    """
    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.platform_admin import PlatformAdmin

    factory = get_session_factory()
    try:
        async with factory() as session:
            row = (
                await session.execute(
                    select(PlatformAdmin).where(PlatformAdmin.firebase_uid == uid)
                )
            ).scalar_one_or_none()
    except Exception as exc:
        # Legacy dev DB without the table (pre-0050): fail closed.
        logger.warning("Platform identity lookup failed: %s", exc)
        return None
    if row is None or getattr(row, "status", "active") != "active":
        return None
    return row


__all__ = ["resolve_platform_admin", "TenantMismatchError"]
