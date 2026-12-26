"""WebSocket tenant binding.

The WebSocket handlers authenticate in the handler body (a Redis ticket, a
Firebase token, a platform JWT) rather than through a FastAPI dependency.
That is fine - but it means nothing sets a tenant context, and nothing
stops the client from naming a session or a section that belongs to
somebody else.

This module is the missing check: given an authenticated principal, is the
session or section it is asking about actually in its own tenant?

The rule
--------
  * a session belongs to the tenant that created it (``institution_id``);
  * a board may only watch the session running on that board;
  * a student may only watch their own section.

Anything that fails is refused at the socket, before a single row is read.
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


async def user_tenant(user_id: str, session: AsyncSession | None = None) -> str | None:
    """The tenant a user belongs to, or None if the user is unknown."""
    if not user_id:
        return None
    from app.core.database import get_session_factory
    from app.models.user import User

    if session is not None:
        row = (
            await session.execute(select(User.institution_id).where(User.id == user_id))
        ).scalar_one_or_none()
        return str(row) if row else None

    factory = get_session_factory()
    async with factory() as own:
        row = (
            await own.execute(select(User.institution_id).where(User.id == user_id))
        ).scalar_one_or_none()
    return str(row) if row else None


async def session_tenant(
    session_id: str, session: AsyncSession | None = None
) -> str | None:
    """The tenant a session belongs to, or None if the session is unknown."""
    if not session_id:
        return None
    from app.core.database import get_session_factory
    from app.models.attendance_session import AttendanceSession

    stmt = select(AttendanceSession.institution_id).where(
        AttendanceSession.id == session_id
    )
    if session is not None:
        row = (await session.execute(stmt)).scalar_one_or_none()
        return str(row) if row else None

    factory = get_session_factory()
    async with factory() as own:
        row = (await own.execute(stmt)).scalar_one_or_none()
    return str(row) if row else None


async def session_is_visible(
    session_id: str,
    *,
    tenant_id: str | None,
    board_id: str | None = None,
    section_id: str | None = None,
    session: AsyncSession | None = None,
) -> bool:
    """May this principal watch this session?

    ``tenant_id`` is the caller's own tenant. ``board_id`` and
    ``section_id`` narrow further: a board may only watch the session
    running on it, a student only the session in their section.

    A session with no institution recorded is not visible to anyone -
    fail closed, never fail open.
    """
    if not session_id:
        return False
    if not tenant_id:
        logger.warning("WS session visibility requires a tenant; refusing session=%s", session_id)
        return False

    from app.core.database import get_session_factory
    from app.models.attendance_session import AttendanceSession

    stmt = select(
        AttendanceSession.institution_id,
        AttendanceSession.board_id,
        AttendanceSession.section_id,
    ).where(AttendanceSession.id == session_id)

    if session is not None:
        row = (await session.execute(stmt)).first()
    else:
        factory = get_session_factory()
        async with factory() as own:
            row = (await own.execute(stmt)).first()

    if row is None:
        return False

    session_institution, session_board_id, session_section_id = row
    if not session_institution:
        logger.warning(
            "WS session %s has no institution recorded; refusing visibility",
            session_id,
        )
        return False
    if str(session_institution) != str(tenant_id):
        logger.warning(
            "WS cross-tenant session refused: session=%s session_tenant=%s caller_tenant=%s",
            session_id,
            session_institution,
            tenant_id,
        )
        return False
    if board_id and session_board_id and str(session_board_id) != str(board_id):
        logger.warning(
            "WS session %s is not running on board %s; refusing",
            session_id,
            board_id,
        )
        return False
    if section_id and session_section_id and str(session_section_id) != str(section_id):
        logger.warning(
            "WS session %s is not in section %s; refusing",
            session_id,
            section_id,
        )
        return False
    return True


async def section_is_visible(
    section_id: str,
    *,
    tenant_id: str | None,
    own_section_id: str | None,
    session: AsyncSession | None = None,
) -> bool:
    """May this principal watch this section?

    A student may only watch their own section. A caller with no section of
    their own (a platform admin) may watch any section inside its tenant.
    """
    if not section_id:
        return False
    if not tenant_id:
        logger.warning("WS section visibility requires a tenant; refusing section=%s", section_id)
        return False

    if own_section_id is not None:
        return str(own_section_id) == str(section_id)

    # No section of their own: fall back to the tenant check.
    from app.core.database import get_session_factory
    from app.models.department import Section

    stmt = select(Section.institution_id).where(Section.id == section_id)
    if session is not None:
        row = (await session.execute(stmt)).scalar_one_or_none()
    else:
        factory = get_session_factory()
        async with factory() as own:
            row = (await own.execute(stmt)).scalar_one_or_none()
    if row is None:
        return False
    if str(row) != str(tenant_id):
        return False
    return True


async def websocket_permissions(
    user_id: str,
    role: str = "",
    session: AsyncSession | None = None,
) -> set[str]:
    """Resolved permissions for a websocket principal.

    A socket authenticates in the handler body, so it never passes through
    ``authorize()``. Resolve the same authoritative set here (institution
    roles + grants + module ceiling) so a room grant is never decided by the
    legacy role name.
    """
    tenant_id = await user_tenant(user_id, session)
    if not tenant_id:
        return set()

    from datetime import UTC, datetime

    from app.core.tenancy.access import resolve_access
    from app.core.tenancy.entitlements import effective_modules
    from app.models.institution_module import InstitutionModule

    async def _resolve(active: AsyncSession) -> set[str]:
        from app.core.tenancy.repository import scope_select

        rows = (
            await active.execute(
                scope_select(
                    select(
                        InstitutionModule.module_code,
                        InstitutionModule.enabled,
                        InstitutionModule.expires_at,
                    ).where(InstitutionModule.institution_id == tenant_id),
                    InstitutionModule,
                )
            )
        ).all()
        modules = effective_modules(
            [(c, bool(e), x) for c, e, x in rows], now=datetime.now(UTC)
        )
        access = await resolve_access(
            user_id=user_id,
            role=role,
            institution_id=tenant_id,
            modules=frozenset(str(m) for m in modules),
            session=active,
        )
        return set(access.permissions)

    try:
        if session is not None:
            return await _resolve(session)
        from app.core.database import get_session_factory

        factory = get_session_factory()
        async with factory() as own:
            return await _resolve(own)
    except Exception:
        logger.exception(
            "WS permission resolution failed for user=%s; denying rooms", user_id
        )
        return set()


async def bind_tenant_context(
    user_id: str,
    role: str = "",
    session: AsyncSession | None = None,
) -> str | None:
    """Put the caller's tenant on the context for a websocket connection.

    A websocket handler authenticates in its body rather than through a
    FastAPI dependency, so nothing establishes a tenant context for it.
    That matters: every namespaced Redis key and every tenant-scoped
    query resolves its campus from this context, and without it the
    connection would read as "no tenant" and see nothing.

    A socket is one principal for its whole life, so the context is set
    once, at connect time.

    Returns the tenant id, or None when the user has no institution (a
    platform-level socket, which may read across tenants on purpose).
    """
    tenant_id = await user_tenant(user_id, session)
    if not tenant_id:
        return None

    from app.core.tenancy.context import TenantContext, set_tenant_context
    from app.core.tenancy.lifecycle_gate import assert_tenant_live

    # Every socket (including ticket redemption) binds through here. An
    # off-service campus must not keep streaming or marking attendance.
    status = await assert_tenant_live(tenant_id, session=session)
    set_tenant_context(
        TenantContext(
            tenant_id=tenant_id,
            user_id=user_id,
            role=role,
            status=status,
        )
    )
    return tenant_id


__all__ = [
    "bind_tenant_context",
    "section_is_visible",
    "session_is_visible",
    "session_tenant",
    "user_tenant",
    "websocket_permissions",
]
