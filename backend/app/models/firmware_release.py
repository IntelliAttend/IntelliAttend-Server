from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class FirmwareRelease(Base):
    """One SmartBoard firmware release and its rollout state.

    The installer file itself lives on disk (served by the existing board
    update endpoints); this row is the control record: which version is
    staged/active/superseded, at what rollout percentage, and by whom.
    Activating a release applies its manifest as the global board update
    manifest — boards then pull it via the existing check-update flow,
    cohorted by `rollout_percentage`.
    """

    __tablename__ = "firmware_releases"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    version: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    flutter_version: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    release_notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    force: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    rollout_percentage: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="staged")
    created_by: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
