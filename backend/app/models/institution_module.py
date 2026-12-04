"""Which modules a tenant has bought.

The catalog lives in app.core.tenancy.entitlements. This table is only the
activation. Disabling a row hides the module. It does not delete the module's
data; turning it back on restores the same rows.

See docs/architecture/MULTITENANCY.md §4 and §5.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class InstitutionModule(Base):
    __tablename__ = "institution_modules"

    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    module_code: Mapped[str] = mapped_column(String(40), primary_key=True)
    access_mode: Mapped[str] = mapped_column(
        String(20), nullable=False, default="active", server_default="active",
        comment="active | grace_read_only | disabled",
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    plan_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    config: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        # Literal `'{}'`, not `'{}'::jsonb`: PostgreSQL coerces the unknown
        # literal to jsonb anyway, while the cast is a syntax error on SQLite
        # (the test suite's engine).
        server_default=text("'{}'"),
    )
    activated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    institution = relationship("Institution", back_populates="modules")

    __table_args__ = (
        CheckConstraint(
            "access_mode IN ('active','grace_read_only','disabled')",
            name="ck_institution_modules_access_mode",
        ),
        CheckConstraint(
            "enabled = (access_mode = 'active')",
            name="ck_institution_modules_enabled_sync",
        ),
    )
