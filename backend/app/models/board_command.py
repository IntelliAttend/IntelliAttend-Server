from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class BoardCommand(Base):
    """A persisted device command for one SmartBoard.

    Commands are issued by platform/tenant operators, delivered over the
    board WebSocket room when the board is online, and otherwise held
    `pending` until the board fetches them on reconnect
    (GET /api/v1/boards/{id}/commands/pending). Delivery and acknowledgement
    timestamps make every command auditable end to end.
    """

    __tablename__ = "board_commands"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    board_profile_id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        ForeignKey("board_profiles.id", ondelete="CASCADE"), nullable=False,
    )
    board_id: Mapped[str] = mapped_column(String(128), nullable=False)
    command: Mapped[str] = mapped_column(String(32), nullable=False)
    delay_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    issued_by: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ack_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
