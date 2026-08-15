from datetime import UTC, datetime

from sqlalchemy import CheckConstraint, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class Institution(Base):
    __tablename__ = "institutions"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    code: Mapped[str] = mapped_column(String(20), unique=True, nullable=True)
    domain: Mapped[str] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(
        nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    updated_at: Mapped[datetime] = mapped_column(
        nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'suspended', 'archived')", name="ck_institutions_status"
        ),
    )

    users = relationship("User", back_populates="institution")
    departments = relationship("Department", back_populates="institution")
    courses = relationship("Course", back_populates="institution")
    rooms = relationship("Room", back_populates="institution")
    slot_definitions = relationship("SlotDefinition", back_populates="institution")
