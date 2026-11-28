"""Per-surface function switches for one tenant.

A module says what a tenant bought. A client surface says which app exists.
This table says exactly which *functions* inside that app are switched on or
off for this tenant. It is the finest-grained feature toggle in the platform.

Absence of a row means "use the default" (the function's module is effective
and the client is enabled). An explicit row wins, including `enabled=False`.
"""

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _uuid() -> str:
    from uuid import uuid4

    return f"ifo_{uuid4().hex[:20]}"


class InstitutionFunctionOverride(Base):
    __tablename__ = "institution_function_overrides"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=_uuid)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    client_code: Mapped[str] = mapped_column(String(30), nullable=False)
    function_code: Mapped[str] = mapped_column(String(60), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    __table_args__ = (
        Index(
            "uq_institution_function_override",
            "institution_id",
            "client_code",
            "function_code",
            unique=True,
        ),
    )
