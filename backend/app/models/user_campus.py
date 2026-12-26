"""User-campus assignment (explicit multi-campus access).

Replaces the SKOOL4U anti-pattern of a `Campuses` CSV column plus a separate
`UserCampuses` list tracking the same fact twice. One row per (user, campus)
assignment; `is_default` marks the campus selected on login.

See: 00_MULTITENANT_CORRECTIONS_AND_ADOPTIONS.md A-03.

DEPRECATED (Phase 0): no live code reads or writes `user_campuses`; active
campus/scope selection is served by `scope_nodes` / `scope_assignments` and
the `X-Org-Unit` header. Keep the ORM model only so the physical table remains
representable until an explicit Phase 1 migration decides whether to drop it.
"""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import Boolean, DateTime, ForeignKey, ForeignKeyConstraint, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    return uuid4().hex


class UserCampus(Base):
    __tablename__ = "user_campuses"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    campus_id: Mapped[str] = mapped_column(
        String(50), nullable=False, index=True
    )
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    created_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        UniqueConstraint("user_id", "campus_id", name="uq_user_campuses_user_campus"),
        ForeignKeyConstraint(
            ["institution_id", "campus_id"],
            ["campuses.institution_id", "campuses.id"],
            name="fk_user_campuses_campus",
            ondelete="RESTRICT",
        ),
    )
