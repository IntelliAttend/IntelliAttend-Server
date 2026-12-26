"""Central-overhead allocation rules for an organization's wing-wise P&L."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class OrgCostAllocation(Base):
    __tablename__ = "org_cost_allocations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_institution_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("institutions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    target_institution_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("institutions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    cost_category: Mapped[str] = mapped_column(
        String(64), nullable=False, server_default="all", default="all"
    )
    allocation_method: Mapped[str] = mapped_column(String(32), nullable=False)
    weight_percent: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"), default=True)
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        CheckConstraint("source_institution_id <> target_institution_id", name="ck_org_cost_allocation_distinct"),
        CheckConstraint(
            "allocation_method IN ('fixed_percent', 'headcount_proportional', 'equal_split')",
            name="ck_org_cost_allocation_method",
        ),
        CheckConstraint(
            "weight_percent IS NULL OR (weight_percent > 0 AND weight_percent <= 100)",
            name="ck_org_cost_allocation_weight",
        ),
        Index(
            "uq_org_cost_allocation_active_rule",
            "organization_id", "source_institution_id", "target_institution_id", "cost_category",
            unique=True,
            postgresql_where=text("is_active = true"),
        ),
    )
