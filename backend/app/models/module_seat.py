"""Per-person licences for high-value modules.

A plan can require that only named staff consume a module's seat. The plan's
`seat_licensing` flag turns the requirement on; absence of a row then denies
the licensed action for everyone except the platform operator.
"""

from datetime import UTC, datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ModuleSeat(Base):
    __tablename__ = "module_seats"

    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[str] = mapped_column(
        String(40), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    module_code: Mapped[str] = mapped_column(String(40), primary_key=True)
    assigned_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
