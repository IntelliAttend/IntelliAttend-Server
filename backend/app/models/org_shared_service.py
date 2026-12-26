"""Provider -> Consumer links for shared transport/hostel/kitchen/stores."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class OrgSharedService(Base):
    __tablename__ = "org_shared_services"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    service_domain: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_institution_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("institutions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    consumer_institution_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("institutions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default="active", default="active"
    )
    billing_mode: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default="wing_collected", default="wing_collected"
    )
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        CheckConstraint(
            "service_domain IN ('transport', 'hostel', 'kitchen', 'stores')",
            name="ck_org_shared_service_domain",
        ),
        CheckConstraint(
            "status IN ('active', 'suspended', 'revoked')",
            name="ck_org_shared_service_status",
        ),
        CheckConstraint(
            "billing_mode IN ('wing_collected', 'provider_direct')",
            name="ck_org_shared_service_billing",
        ),
        CheckConstraint(
            "provider_institution_id <> consumer_institution_id",
            name="ck_org_shared_service_distinct",
        ),
        Index(
            "uq_org_shared_service_pair",
            "organization_id", "service_domain", "provider_institution_id", "consumer_institution_id",
            unique=True,
        ),
    )
