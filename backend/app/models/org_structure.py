"""Organizational tree, composable role bundles and scoped assignments.

Identity, structure and authority are deliberately separate:

* a User is a human being, never a job title;
* an OrgUnit is a node in the institution's tree (campus > college >
  department > wing > section); the tree is per tenant and fully isolated;
* a RoleBundle is a named, editable set of atomic capabilities — not a fixed
  title;
* an OrgAssignment binds a user to a bundle AT a node. A person may hold
  several assignments at different nodes. Authority flows from a node to its
  descendants unless an assignment opts out of inheritance.

No fixed titles appear in this model. A "Principal", "Vice Principal", "HOD"
or "Exam Controller" are only bundle names an operator may create.
"""

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class OrgUnit(Base):
    __tablename__ = "org_units"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    parent_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("org_units.id", ondelete="CASCADE"), nullable=True, index=True
    )
    code: Mapped[str] = mapped_column(String(60), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    kind: Mapped[str] = mapped_column(String(30), nullable=False, default="unit")
    # Optional link to a real business resource (department, section, team).
    # When linked, scoped queries filter rows to this node's subtree.
    resource_type: Mapped[str | None] = mapped_column(String(30), nullable=True)
    resource_id: Mapped[str | None] = mapped_column(String(60), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class RoleBundle(Base):
    __tablename__ = "role_bundles"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(60), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    # JSON array of atomic capability codes.
    capabilities_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class OrgAssignment(Base):
    __tablename__ = "org_assignments"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    org_unit_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("org_units.id", ondelete="CASCADE"), nullable=False, index=True
    )
    bundle_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("role_bundles.id", ondelete="CASCADE"), nullable=False
    )
    inherit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
