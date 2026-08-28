"""
Row-Level Security (RLS) — PostgreSQL session variable injection.

This module provides:
1. A context var to carry request-scoped user identity to DB sessions
2. An event listener that sets PostgreSQL session variables on each new connection
3. RLS policy helpers for Alembic migrations

Usage:
    # In route handlers (automatic via authorize()):
    from app.core.authorization import authorize
    ctx = Depends(authorize())  # sets request.state.user_id, etc.

    # The RLS middleware reads request.state and stores in context var
    # The session event listener reads context var and sets PG session vars
    # PostgreSQL RLS policies use these vars for access control
"""

import logging
from contextvars import ContextVar
from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

# Context var to carry user identity from middleware to session listener
_current_user_id: ContextVar[str | None] = ContextVar("current_user_id", default=None)
_current_user_role: ContextVar[str | None] = ContextVar("current_user_role", default=None)
_current_institution_id: ContextVar[str | None] = ContextVar("current_institution_id", default=None)
_current_department_id: ContextVar[str | None] = ContextVar("current_department_id", default=None)


def set_rls_context(
    user_id: str | None = None,
    role: str | None = None,
    institution_id: str | None = None,
    department_id: str | None = None,
) -> None:
    """Set RLS context from request.state (called by middleware)."""
    _current_user_id.set(user_id)
    _current_user_role.set(role)
    _current_institution_id.set(institution_id)
    _current_department_id.set(department_id)


def get_rls_context() -> dict[str, str | None]:
    """Get current RLS context."""
    return {
        "user_id": _current_user_id.get(),
        "role": _current_user_role.get(),
        "institution_id": _current_institution_id.get(),
        "department_id": _current_department_id.get(),
    }


def install_rls_listener(session_factory) -> None:
    """Install an event listener that sets PG session variables on each new connection.

    Call this once at startup after session_factory is created.
    """
    @event.listens_for(session_factory, "after_begin")
    async def _set_session_vars(session: AsyncSession, transaction, connection):
        """Set PostgreSQL session variables for RLS policies."""
        user_id = _current_user_id.get()
        role = _current_user_role.get()
        institution_id = _current_institution_id.get()
        department_id = _current_department_id.get()

        if user_id:
            await connection.execute(
                __import__("sqlalchemy").text(
                    "SET LOCAL app.current_user_id = :uid"
                ),
                {"uid": user_id},
            )
        if role:
            await connection.execute(
                __import__("sqlalchemy").text(
                    "SET LOCAL app.current_user_role = :role"
                ),
                {"role": role},
            )
        if institution_id:
            await connection.execute(
                __import__("sqlalchemy").text(
                    "SET LOCAL app.current_institution_id = :inst"
                ),
                {"inst": institution_id},
            )
        if department_id:
            await connection.execute(
                __import__("sqlalchemy").text(
                    "SET LOCAL app.current_department_id = :dept"
                ),
                {"dept": department_id},
            )

        logger.debug(
            "RLS context set: user=%s role=%s inst=%s dept=%s",
            user_id, role, institution_id, department_id,
        )


# ═══════════════════════════════════════════════════════════════════════════
# RLS Policy SQL fragments for Alembic migrations
# ═══════════════════════════════════════════════════════════════════════════

def rls_policy_sql(table_name: str) -> str:
    """Generate the RLS policy SQL for a resource table.

    The policy allows access if:
    - User is super_admin (global access)
    - User is principal/admin (institution-wide)
    - User is hod (department-scoped)
    - User is faculty (class-scoped)
    - User is student (own records only)
    - User is board (room-scoped)

    Requires columns: institution_id, department_id (at minimum).
    Tables may also have: class_section_id, student_id, user_id, room_id.
    """
    return f"""
-- Enable RLS on {table_name}
ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY;

-- Drop existing policies if any
DROP POLICY IF EXISTS role_scoped_access ON {table_name};

-- Create comprehensive RLS policy
CREATE POLICY role_scoped_access ON {table_name}
    FOR ALL
    USING (
        -- super_admin: full access (no filter)
        current_setting('app.current_user_role', true) = 'super_admin'
        OR
        -- principal: institution-wide read
        (
            current_setting('app.current_user_role', true) IN ('principal', 'admin')
            AND institution_id = current_setting('app.current_institution_id', true)::text
        )
        OR
        -- hod: department-scoped
        (
            current_setting('app.current_user_role', true) = 'hod'
            AND department_id = current_setting('app.current_department_id', true)::text
        )
        OR
        -- faculty: institution-wide (further filtered by ScopeBuilder at app level)
        (
            current_setting('app.current_user_role', true) = 'faculty'
            AND institution_id = current_setting('app.current_institution_id', true)::text
        )
        OR
        -- student: own records only
        (
            current_setting('app.current_user_role', true) = 'student'
            AND (
                student_id = current_setting('app.current_user_id', true)::text
                OR user_id = current_setting('app.current_user_id', true)::text
            )
        )
        OR
        -- board: room-scoped (institution-wide at DB level, room-scoped at app level)
        (
            current_setting('app.current_user_role', true) = 'board'
            AND institution_id = current_setting('app.current_institution_id', true)::text
        )
        OR
        -- watchman: institution-wide (app-level restricts to perimeter ops)
        (
            current_setting('app.current_user_role', true) = 'watchman'
            AND institution_id = current_setting('app.current_institution_id', true)::text
        )
        OR
        -- infrastructure_admin: institution-wide (app-level restricts to room ops)
        (
            current_setting('app.current_user_role', true) = 'infrastructure_admin'
            AND institution_id = current_setting('app.current_institution_id', true)::text
        )
    );
"""


def rls_policy_user_owned_sql(table_name: str, owner_column: str = "user_id") -> str:
    """Generate RLS policy for user-owned tables (e.g., notifications, leave_requests)."""
    return f"""
ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS role_scoped_access ON {table_name};

CREATE POLICY role_scoped_access ON {table_name}
    FOR ALL
    USING (
        current_setting('app.current_user_role', true) = 'super_admin'
        OR
        (
            current_setting('app.current_user_role', true) IN ('principal', 'admin')
            AND institution_id = current_setting('app.current_institution_id', true)::text
        )
        OR
        (
            current_setting('app.current_user_role', true) = 'hod'
            AND department_id = current_setting('app.current_department_id', true)::text
        )
        OR
        (
            {owner_column} = current_setting('app.current_user_id', true)::text
        )
    );
"""
