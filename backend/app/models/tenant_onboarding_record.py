"""Append-only, versioned record of a tenant's signed onboarding gates.

This table is the legally defensible proof of what an institution attested at
handover. Rows are never updated or deleted: a later legal or statutory change
appends a new version that supersedes the previous one. The database-level
immutability trigger, FORCE RLS and grants are added by the Alembic revision in
P1-T3; this model only defines the authoritative shape.

Runtime code must not read gate facts from ``tenant_setup_drafts`` — drafts are
a staging workspace. Operational values are projected to
``institution_settings`` and ``document_series`` at publish.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

_JSON = JSONB().with_variant(JSON, "sqlite")


def _uuid() -> str:
    return uuid4().hex


class TenantOnboardingRecord(Base):
    __tablename__ = "tenant_onboarding_records"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20),
        ForeignKey("institutions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    supersedes_id: Mapped[str | None] = mapped_column(
        String(40),
        ForeignKey("tenant_onboarding_records.id", ondelete="RESTRICT"),
        nullable=True,
    )

    # Full logical gate payload (legal, compliance, financial, comms, governance).
    payload_json: Mapped[dict] = mapped_column(_JSON, nullable=False, default=dict)
    # SHA-256 of canonical sorted-key JSON including every asset sha256 digest.
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    # Per-gate {status, verification_mode, verified_by, verified_at, evidence_ref}.
    attestation_json: Mapped[dict] = mapped_column(_JSON, nullable=False, default=dict)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint(
            "institution_id", "version",
            name="uq_tenant_onboarding_record_institution_version",
        ),
        Index("ix_tenant_onboarding_record_supersedes", "supersedes_id"),
    )
