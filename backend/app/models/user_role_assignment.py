"""One active role + scope per email, assigned by the institution.

The tenant is never inferred from the email. It is stored explicitly and is
verified against the authenticated user on every request. A warden points at
one hostel; a store_keeper points at one stock location.
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


class UserRoleAssignment(Base):
    __tablename__ = "user_role_assignments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    persona: Mapped[str] = mapped_column(String(30), nullable=False)
    hostel_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="SET NULL"), nullable=True
    )
    stock_location_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("stock_locations.id", ondelete="SET NULL"), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    granted_by: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        Index(
            "uq_user_role_assignments_active_user",
            "institution_id",
            "user_id",
            unique=True,
            postgresql_where=(is_active.is_(True)),
            sqlite_where=(is_active.is_(True)),
        ),
        Index("ix_user_role_assignments_persona", "institution_id", "persona"),
        Index("ix_user_role_assignments_hostel", "hostel_id"),
        Index("ix_user_role_assignments_location", "stock_location_id"),
        CheckConstraint(
            "persona IN ('principal', 'admin', 'hod', 'faculty', 'student', 'registrar', "
            "'accounts', 'exam_cell', 'watchman', 'store_keeper', 'warden', "
            "'accounts_admin', 'accounts_accountant', 'accounts_manager', "
            "'accounts_auditor', 'accounts_read_only', 'hostel_admin', "
            "'kitchen_manager', 'viewer', 'student_expenses_admin')",
            name="ck_user_role_assignments_persona",
        ),
        CheckConstraint(
            "(persona = 'warden' AND hostel_id IS NOT NULL AND stock_location_id IS NULL) OR "
            "(persona = 'store_keeper' AND stock_location_id IS NOT NULL AND hostel_id IS NULL) OR "
            "(persona NOT IN ('warden', 'store_keeper') AND "
            "hostel_id IS NULL AND stock_location_id IS NULL)",
            name="ck_user_role_assignments_scope",
        ),
    )
