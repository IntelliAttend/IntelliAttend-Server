"""One-time handover record for a tenant's primary administrator.

The Firebase Auth project is the sole credential store. This table records
*that* a handover happened and which locked onboarding snapshot authorised it;
it never stores a password, hash, token or other secret. Rows are append-only
by design — the Alembic revision (P1-T3) adds the immutability trigger,
FORCE RLS and guarded grants.

Handover is one-time and idempotent: ``institution_id`` is UNIQUE. A replay
returns the original handover state without re-issuing credentials.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    return uuid4().hex


class TenantHandover(Base):
    __tablename__ = "tenant_handovers"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20),
        ForeignKey("institutions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    operator_user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    firebase_uid: Mapped[str] = mapped_column(String(128), nullable=False)
    operator_email: Mapped[str] = mapped_column(String(255), nullable=False)
    onboarding_record_id: Mapped[str] = mapped_column(
        String(40),
        ForeignKey("tenant_onboarding_records.id", ondelete="RESTRICT"),
        nullable=False,
    )
    payload_sha256_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    handed_over_by: Mapped[str] = mapped_column(String(128), nullable=False)
    delivered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint("institution_id", name="uq_tenant_handover_institution"),
        Index("ix_tenant_handover_onboarding_record", "onboarding_record_id"),
    )
