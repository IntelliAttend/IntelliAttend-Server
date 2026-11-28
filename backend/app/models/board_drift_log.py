from datetime import UTC, datetime, timezone

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class BoardDriftLog(Base):
    __tablename__ = "board_drift_logs"

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True
    )
    board_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    room_id: Mapped[str] = mapped_column(String(50), nullable=True, index=True)
    server_received_at_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    board_timestamp_ms: Mapped[int] = mapped_column(BigInteger, nullable=False)
    drift_ms: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    uptime_seconds: Mapped[int] = mapped_column(Integer, nullable=True)
    app_version: Mapped[str] = mapped_column(String(20), nullable=True)
    screen_state: Mapped[str] = mapped_column(String(30), nullable=True)
    drift_detected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        index=True,
    )
