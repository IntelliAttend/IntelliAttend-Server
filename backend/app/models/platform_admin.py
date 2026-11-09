"""Platform operators — the company's own identity store.

Deliberately a SEPARATE table from `users`, and deliberately with NO
`institution_id` column. A platform admin cannot belong to a school by
construction: the column does not exist, so no query, migration, or
accidental join can couple the two worlds.

School identities live in `users` (institution_id NOT NULL for live rows).
Platform identities live here. The only bridge is the Firebase custom
claim `platform_admin: true`, issued by scripts/create_platform_admin.py.

See TODO.md §P0 Super admin platform; MULTITENANCY.md I5.
"""

from datetime import UTC, datetime

from sqlalchemy import CheckConstraint, DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class PlatformAdmin(Base):
    __tablename__ = "platform_admins"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    firebase_uid: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    mfa_enrolled: Mapped[bool] = mapped_column(nullable=False, default=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        CheckConstraint("status IN ('active', 'suspended')", name="ck_platform_admins_status"),
    )
