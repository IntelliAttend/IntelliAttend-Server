"""CampusService - the physical sites of an institution.

An institution is the tenant; a campus is a site inside it. Every read is
tenant-scoped through the choke point, and every write is stamped with the
request's tenant. A campus is never deleted outright - it is deactivated,
because historical admissions and fee structures may still reference it.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.tenancy.ids import tenant_scoped_id
from app.core.tenancy.repository import (
    belongs_to_current_tenant,
    guard_fetch_or_none,
    scope_select,
    stamp_instance,
)
from app.models.campus import Campus

logger = logging.getLogger(__name__)


class CampusError(Exception):
    """Base class for campus failures."""


class CampusNotFoundError(CampusError):
    """No campus matched within the tenant."""


class CampusStateError(CampusError):
    """The requested operation is not legal in the current state."""


class CampusService:
    """Stateless helpers over the campuses table."""

    @staticmethod
    async def create(
        *,
        code: str,
        name: str,
        campus_id: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Create a campus. The id may be supplied to match legacy data."""
        if session is not None:
            return await CampusService._create_in(session, code=code, name=name, campus_id=campus_id)
        factory = get_session_factory()
        async with factory() as own:
            out = await CampusService._create_in(own, code=code, name=name, campus_id=campus_id)
            await own.commit()
            return out

    @staticmethod
    async def _create_in(
        session: AsyncSession, *, code: str, name: str, campus_id: str | None
    ) -> dict[str, Any]:
        code = code.strip().upper()
        name = name.strip()
        if not code or not name:
            raise CampusError("code and name are required")

        existing = (
            await session.execute(
                scope_select(select(Campus).where(Campus.code == code), Campus)
            )
        ).scalars().first()
        if existing is not None:
            raise CampusStateError(f"A campus with code {code!r} already exists")

        row = Campus(id=campus_id or code, code=code, name=name, is_active=True)
        stamp_instance(row)
        if not campus_id:
            # Bare codes are global under campuses_pkey; qualify the new id with
            # the tenant while leaving `code` clean for humans.
            row.id = tenant_scoped_id(str(row.institution_id), code, max_len=50)
        session.add(row)
        try:
            await session.flush()
        except Exception as exc:  # unique collision from another tenant's id
            raise CampusStateError(f"Campus id or code already in use: {exc}") from exc
        logger.info("campus created: %s (%s)", code, row.id)
        return {"id": row.id, "code": row.code, "name": row.name, "is_active": row.is_active}

    @staticmethod
    async def list_campuses(
        session: AsyncSession, *, active_only: bool = True
    ) -> list[dict[str, Any]]:
        stmt = scope_select(select(Campus), Campus)
        if active_only:
            stmt = stmt.where(Campus.is_active.is_(True))
        # Branch-scoped users only see the campuses assigned to them; an
        # institution-wide role has accessible_campus_ids = None (all).
        from sqlalchemy import false

        from app.core.tenancy.context import get_tenant_context

        ctx = get_tenant_context()
        accessible = getattr(ctx, "accessible_campus_ids", None) if ctx else None
        if accessible is not None:
            stmt = stmt.where(Campus.id.in_(accessible) if accessible else false())
        rows = (await session.execute(stmt.order_by(Campus.code))).scalars().all()
        return [
            {
                "id": r.id,
                "code": r.code,
                "name": r.name,
                "is_active": r.is_active,
                "institution_id": r.institution_id,
            }
            for r in rows
        ]

    @staticmethod
    async def deactivate(
        session: AsyncSession, campus_id: str
    ) -> dict[str, Any]:
        """Soft-disable. Historical rows keep their reference."""
        row = guard_fetch_or_none(await session.get(Campus, campus_id))
        if row is None or not belongs_to_current_tenant(row):
            raise CampusNotFoundError(f"No campus {campus_id!r}")
        if not row.is_active:
            return {"id": row.id, "is_active": False}
        row.is_active = False
        await session.flush()
        logger.info("campus deactivated: %s", campus_id)
        return {"id": row.id, "is_active": False}
