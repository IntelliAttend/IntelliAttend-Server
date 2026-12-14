"""Platform-level ID Card governance tables.

These tables deliberately have NO institution_id: they describe who may govern
the ID Card platform and what those administrators changed. Tenant card/RFID
records stay in the existing id_card_* / rfid_* tables and are never queried
from platform routes.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

BigIntegerPK = BigInteger().with_variant(Integer, "sqlite")


class IdcardPlatformAdminRole(Base):
    """Dedicated ID Card platform authority on an existing platform admin."""

    __tablename__ = "idcard_platform_admin_roles"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    platform_admin_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("platform_admins.id", ondelete="CASCADE"), nullable=False, index=True
    )
    scope: Mapped[str] = mapped_column(String(40), nullable=False, default="idcard")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    granted_by: Mapped[str | None] = mapped_column(String(40), nullable=True)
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
        UniqueConstraint(
            "platform_admin_id", "scope", name="uq_idcard_platform_admin_role_admin_scope"
        ),
        CheckConstraint(
            "status IN ('ACTIVE', 'REVOKED')", name="ck_idcard_platform_admin_role_status"
        ),
    )


class IdcardConfigurationAudit(Base):
    """Append-only ledger of platform configuration and access changes."""

    __tablename__ = "idcard_configuration_audit"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    actor_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    action: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    target_type: Mapped[str] = mapped_column(String(40), nullable=False)
    target_id: Mapped[str | None] = mapped_column(String(60), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    detail: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC), index=True
    )


class IdcardTemplateBlueprint(Base):
    """Platform-owned master template. No institution_id by design."""

    __tablename__ = "idcard_template_blueprints"
    __table_args__ = (
        UniqueConstraint("template_code", name="uq_idcard_template_blueprint_code"),
        CheckConstraint(
            "status IN ('DRAFT', 'PUBLISHED', 'ARCHIVED')",
            name="ck_idcard_template_blueprint_status",
        ),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    template_code: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    audience: Mapped[str] = mapped_column(String(30), nullable=False)
    orientation: Mapped[str] = mapped_column(String(10), nullable=False, default="PORTRAIT")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class IdcardTemplateVersion(Base):
    """Immutable snapshot of a blueprint. Published rows are never edited."""

    __tablename__ = "idcard_template_versions"
    __table_args__ = (
        UniqueConstraint("blueprint_id", "version", name="uq_idcard_template_version"),
        CheckConstraint(
            "status IN ('DRAFT', 'PUBLISHED', 'ARCHIVED')",
            name="ck_idcard_template_version_status",
        ),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    blueprint_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("idcard_template_blueprints.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'")
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class IdcardInstitutionTemplate(Base):
    """Institution's explicit selection of a published blueprint version.

    Tenant-scoped. The pinned version never changes when a newer version is
    published, so existing bookings and issued cards keep their design.
    """

    __tablename__ = "idcard_institution_templates"
    __table_args__ = (
        UniqueConstraint(
            "institution_id", "blueprint_version_id", name="uq_idcard_institution_template_version"
        ),
    )

    id: Mapped[int] = mapped_column(BigIntegerPK, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    blueprint_version_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("idcard_template_versions.id", ondelete="RESTRICT"), nullable=False
    )
    tenant_template_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("id_card_templates.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    selected_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    selected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class IdcardInstitutionSettings(Base):
    """Tenant-owned ID Card settings, inheriting platform defaults."""

    __tablename__ = "idcard_institution_settings"

    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    id_code_prefix: Mapped[str] = mapped_column(String(6), nullable=False, default="IC")
    enabled_audiences: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'")
    )
    qr_settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'")
    )
    # flower_new_one card branding. Nullable/empty for every other tenant, so
    # existing cards and settings are unchanged.
    card_address: Mapped[str | None] = mapped_column(String(300), nullable=True)
    card_phone: Mapped[str | None] = mapped_column(String(40), nullable=True)
    card_mottos: Mapped[list[Any]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class IdcardWorkflowConfig(Base):
    """Tenant-owned workflow; presets are optional starting points only."""

    __tablename__ = "idcard_workflow_configs"

    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    workflow: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'")
    )
    adopted_preset_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("idcard_workflow_presets.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class IdcardRfidSettings(Base):
    """Tenant-owned RFID enablement and per-zone control."""

    __tablename__ = "idcard_rfid_settings"

    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    rfid_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    zone_settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class IdcardInstitutionAudit(Base):
    """Append-only tenant audit for institution configuration changes."""

    __tablename__ = "idcard_institution_audit"

    id: Mapped[int] = mapped_column(BigIntegerPK, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    actor_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    action: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    detail: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC), index=True
    )


class IdcardFeatureCatalog(Base):
    """Platform-wide master list of ID Card features."""

    __tablename__ = "idcard_feature_catalog"
    __table_args__ = (
        UniqueConstraint("feature_code", name="uq_idcard_feature_catalog_code"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    feature_code: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    category: Mapped[str] = mapped_column(String(40), nullable=False, default="Workflow")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    configurable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class IdcardInstitutionFeature(Base):
    """Institution availability of a platform feature. Tenant-scoped."""

    __tablename__ = "idcard_institution_features"
    __table_args__ = (
        UniqueConstraint("institution_id", "feature_code", name="uq_idcard_institution_feature"),
    )

    id: Mapped[int] = mapped_column(BigIntegerPK, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    feature_code: Mapped[str] = mapped_column(String(50), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    configured_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class IdcardQrConfiguration(Base):
    """Platform QR standard. Published versions are immutable."""

    __tablename__ = "idcard_qr_configurations"
    __table_args__ = (
        UniqueConstraint("config_key", "version", name="uq_idcard_qr_configuration_version"),
        CheckConstraint(
            "status IN ('DRAFT', 'PUBLISHED', 'ARCHIVED')",
            name="ck_idcard_qr_configuration_status",
        ),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    config_key: Mapped[str] = mapped_column(String(50), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'")
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class IdcardShortToken(Base):
    """Short /v/<token> alias for the flower_new_one QR.

    Deliberately contains no personal data. Resolution re-checks the live
    card's status fingerprint, so blocked or reissued cards stop resolving
    immediately. One row per card; a new fingerprint replaces the old token.
    """

    __tablename__ = "idcard_short_tokens"
    __table_args__ = (
        UniqueConstraint("card_id", name="uq_idcard_short_token_card"),
    )

    token: Mapped[str] = mapped_column(String(24), primary_key=True)
    card_id: Mapped[int] = mapped_column(BigIntegerPK, nullable=False, index=True)
    tenant_id: Mapped[str] = mapped_column(String(20), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class IdcardWorkflowPreset(Base):
    """Optional starting workflow for institutions. Published rows are immutable."""

    __tablename__ = "idcard_workflow_presets"
    __table_args__ = (
        UniqueConstraint("code", "version", name="uq_idcard_workflow_preset_version"),
        CheckConstraint(
            "status IN ('DRAFT', 'PUBLISHED', 'ARCHIVED')",
            name="ck_idcard_workflow_preset_status",
        ),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'")
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
