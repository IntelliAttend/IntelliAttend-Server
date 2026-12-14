"""One definition of an "active person" for people counters.

ADMIN-003: HOD, principal, dashboard and section screens used five different
predicates, so the same department showed different totals. All profile-based
headline counts should use this helper: tenant-scoped profile, not deleted,
backed by an active, non-deleted User account.
"""

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy.repository import scope_select
from app.models.user import User


async def count_active_people(
    session: AsyncSession,
    profile_model,
    *,
    department_id: str | None = None,
) -> int:
    """Count non-deleted, active users with a profile of ``profile_model``."""
    stmt = (
        select(func.count())
        .select_from(profile_model)
        .join(User, User.id == profile_model.user_id)
        .where(
            profile_model.deleted_at.is_(None),
            User.is_active.is_(True),  # noqa: E712
            User.deleted_at.is_(None),
        )
    )
    stmt = scope_select(stmt, profile_model)
    if department_id:
        stmt = stmt.where(profile_model.department_id == department_id)
    return int(await session.scalar(stmt) or 0)
