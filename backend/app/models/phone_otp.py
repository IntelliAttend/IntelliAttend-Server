"""Phone OTP challenges (guardian phone verification).

One row per issued code. Codes are salted hashes — plaintext codes are
never stored. A challenge moves sent -> verified -> consumed (consumed
when an admission creation/update claims it for guardian_phone).
"""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    return uuid4().hex


class PhoneOtpChallenge(Base):
    __tablename__ = "phone_otp_challenges"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    purpose: Mapped[str] = mapped_column(
        String(30), nullable=False, default="guardian_phone", index=True
    )
    # Admission-bound challenges (issued from the approval dialog) carry the
    # admission they were issued for; legacy pre-creation challenges are NULL.
    admission_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("admissions.id", ondelete="CASCADE"), nullable=True, index=True
    )
    # OpenWA message id returned on accepted send (None until accepted).
    # An accepted send is not a delivered message — see delivery_status notes
    # in the guardian OTP service.
    provider_message_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    phone: Mapped[str] = mapped_column(
        String(20), nullable=False, index=True, comment="Normalized digits incl. country code."
    )
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    salt: Mapped[str] = mapped_column(String(32), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    __table_args__ = (
        Index(
            "ix_phone_otp_lookup",
            "institution_id", "phone", "purpose", "created_at",
        ),
    )
