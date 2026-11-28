"""The roles an institution defines, and who holds them.

Four tables, and together they answer the only question that matters for
access: *for this campus, who may do what, and how far does it reach?*

  institution_roles             what a role is
  institution_role_permissions  what it may do
  user_roles                    who holds it, and over what scope
  user_capability_overrides     the exception, for one person

Every table carries ``institution_id`` (I1), so a role is always a role
*of a campus* — there is no such thing as a global role. The platform's
catalogue of system roles is materialised into each institution rather than
being referenced from code, so an institution can rename a role or tune
what it grants without a deployment.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, and_
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class InstitutionRole(Base):
    """A role this institution defines.

    ``role_key`` is the stable identifier (lower-case, no spaces); ``name``
    is what the institution calls it on screen. An institution may rename a
    system role — "Principal" to "Director" — without changing a single
    grant, because the grants point at ``role_key``.

    ``scope_class`` is the *default* reach of the role. An assignment may
    narrow it (a dean of one department), never widen it.
    """

    __tablename__ = "institution_roles"

    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    role_key: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    # How far the role reaches by default.
    scope_class: Mapped[str] = mapped_column(String(20), nullable=False, default="institution")

    # UI partition this role lands in. The super admin chooses it; the client
    # reads it from /me/context instead of deriving it from a hardcoded map.
    axis: Mapped[str | None] = mapped_column(String(40), nullable=True)

    # When false, the role grants ONLY what is stored in
    # institution_role_permissions. When true, the platform's static role map
    # is folded in as a floor (legacy behaviour).
    use_static_floor: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    # True for the roles the platform seeded. An institution may rename one
    # and change what it grants; it may not delete one that people hold.
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    # Ordering hint for the console. Higher wins in a tie.
    rank: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    institution = relationship("Institution", back_populates="roles")
    # The child's key is (institution_id, role_key), and only institution_id
    # is a foreign key, so the join has to be spelled out.
    permissions = relationship(
        "InstitutionRolePermission",
        primaryjoin="and_(InstitutionRole.institution_id == foreign(InstitutionRolePermission.institution_id), "
        "InstitutionRole.role_key == foreign(InstitutionRolePermission.role_key))",
        back_populates="role",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
    assignments = relationship(
        "UserRole",
        primaryjoin="and_(InstitutionRole.institution_id == foreign(UserRole.institution_id), "
        "InstitutionRole.role_key == foreign(UserRole.role_key))",
        back_populates="role_definition",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    __table_args__ = (
        Index("ix_institution_roles_institution", "institution_id"),
        Index("ix_institution_roles_key", "institution_id", "role_key"),
    )


class InstitutionRolePermission(Base):
    """One permission this institution grants (or withholds) for a role."""

    __tablename__ = "institution_role_permissions"

    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    role_key: Mapped[str] = mapped_column(String(40), primary_key=True)
    permission: Mapped[str] = mapped_column(String(60), primary_key=True)

    # False means "this role may NOT do this" - an explicit withhold, so it
    # survives a later change to the template the role was seeded from.
    allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    updated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    role = relationship(
        "InstitutionRole",
        primaryjoin="and_(foreign(InstitutionRolePermission.institution_id) == InstitutionRole.institution_id, "
        "foreign(InstitutionRolePermission.role_key) == InstitutionRole.role_key)",
        back_populates="permissions",
    )

    __table_args__ = (
        Index("ix_institution_role_permissions_role", "institution_id", "role_key"),
    )


class UserRole(Base):
    """A person holds a role, over a scope.

    Several rows per person is the point: a principal and an exam-cell
    officer in one person, a dean of one department and a lecturer in
    another. ``scope_type``/``scope_id`` narrow the role's reach;
    ``None`` means the role's own ``scope_class`` applies unchanged.
    """

    __tablename__ = "user_roles"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    role_key: Mapped[str] = mapped_column(String(40), nullable=False)

    # Narrows the role's scope. Null = the role's default scope.
    scope_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    scope_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    granted_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    role_definition = relationship(
        "InstitutionRole",
        primaryjoin="and_(foreign(UserRole.institution_id) == InstitutionRole.institution_id, "
        "foreign(UserRole.role_key) == InstitutionRole.role_key)",
        back_populates="assignments",
    )
    user = relationship("User", back_populates="role_assignments")

    __table_args__ = (
        Index("ix_user_roles_user", "user_id"),
        Index("ix_user_roles_institution", "institution_id", "role_key"),
        Index("ix_user_roles_lookup", "institution_id", "user_id"),
    )


class UserCapabilityOverride(Base):
    """One person's exception.

    The institution's role configuration is the rule; this is the
    exception for a single person. A grant here cannot exceed the
    module ceiling — the institution must have bought the module that owns
    the permission — and a withhold always applies.
    """

    __tablename__ = "user_capability_overrides"

    user_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    permission: Mapped[str] = mapped_column(String(60), primary_key=True)
    allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    updated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    user = relationship("User", back_populates="capability_overrides")

    __table_args__ = (
        Index("ix_user_capability_overrides_institution", "institution_id"),
    )


def role_row(
    institution_id: str,
    role_key: str,
    name: str,
    scope_class: str,
    *,
    description: str | None = None,
    is_system: bool = True,
    rank: int = 0,
) -> dict[str, Any]:
    """A role row, for the seeders."""
    now = datetime.now(UTC)
    return {
        "institution_id": institution_id,
        "role_key": role_key,
        "name": name,
        "description": description,
        "scope_class": scope_class,
        "is_system": is_system,
        "rank": rank,
        "is_active": True,
        "created_at": now,
        "updated_at": now,
    }
