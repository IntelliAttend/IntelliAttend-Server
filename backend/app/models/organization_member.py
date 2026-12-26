from datetime import UTC, datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class OrganizationMember(Base):
    """Organization-level authority (Chairman, CFO, Group Admin)."""

    __tablename__ = "organization_members"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    firebase_uid: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    org_role: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default="active", default="active"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        CheckConstraint(
            "org_role IN ('org_owner', 'org_admin', 'org_finance_viewer')",
            name="ck_organization_members_role",
        ),
        CheckConstraint(
            "status IN ('active', 'suspended', 'revoked')",
            name="ck_organization_members_status",
        ),
        Index(
            "uq_organization_members_org_email",
            "organization_id",
            func.lower(email),
            unique=True,
        ),
        Index(
            "uq_organization_members_org_firebase_uid",
            "organization_id",
            "firebase_uid",
            unique=True,
            postgresql_where=text("firebase_uid IS NOT NULL"),
        ),
    )
