"""Institution domain names — every host a tenant answers on.

`institutions.domain` is the legacy single value. Hostnames now live here:
the default `{slug}.intelliattend.app` row is written at tenant creation and
vanity domains are added unverified until the DNS ownership check passes.
See docs/architecture/MULTITENANCY.md §8.5.
"""

from datetime import UTC, datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class InstitutionDomain(Base):
    __tablename__ = "institution_domains"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    domain: Mapped[str] = mapped_column(String(253), unique=True, nullable=False)
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    tls_status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    institution = relationship("Institution", back_populates="domains")

    __table_args__ = (
        CheckConstraint(
            "tls_status IN ('pending', 'issued', 'failed')",
            name="ck_institution_domains_tls_status",
        ),
        Index(
            "uq_institution_domains_primary",
            "institution_id",
            unique=True,
            postgresql_where=text("is_primary"),
        ),
        Index("ix_institution_domains_institution", "institution_id"),
    )
