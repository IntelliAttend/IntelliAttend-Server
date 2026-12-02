"""Campus - a physical site owned by an institution.

An institution is the tenant (the legal school or college). A campus is a
physical site within it: "Sanjeeva Nagar", "Kranthi Nagar", and so on. One
institution may have one campus or many (TODO A9).

Before this table, `campus_id` was a bare string on four tables with two
different column widths, so nothing guaranteed the value named a real place.
`id` is deliberately a string matching the legacy values (e.g. "70") so the
existing data can become a real foreign key without rewriting it.
"""

from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class Campus(Base):
    __tablename__ = "campuses"

    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    __table_args__ = (
        # The (institution_id, id) pair is the target of the composite FKs on
        # admissions, fee_structures, rooms and user_campuses. The tenant
        # discriminator is part of the key so a campus id can never point at
        # another institution's row.
        UniqueConstraint("institution_id", "id", name="uq_campuses_tenant_id"),
        UniqueConstraint("institution_id", "code", name="uq_campuses_tenant_code"),
        CheckConstraint("trim(code) <> ''", name="ck_campuses_code"),
        CheckConstraint("trim(name) <> ''", name="ck_campuses_name"),
        Index("ix_campuses_tenant_active", "institution_id", "is_active"),
    )
