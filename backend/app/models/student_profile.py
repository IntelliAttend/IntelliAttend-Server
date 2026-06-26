from datetime import datetime, timezone

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, SmallInteger, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class StudentProfile(Base):
    __tablename__ = "student_profiles"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(128), ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    roll_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    section_id: Mapped[str] = mapped_column(String(50), ForeignKey("sections.id", ondelete="RESTRICT"), nullable=True)
    department_id: Mapped[str] = mapped_column(String(20), ForeignKey("departments.id", ondelete="RESTRICT"), nullable=True)
    program_id: Mapped[str] = mapped_column(String(20), ForeignKey("programs.id", ondelete="RESTRICT"), nullable=True)
    year: Mapped[int] = mapped_column(SmallInteger, nullable=True)
    enrollment_year: Mapped[int] = mapped_column(SmallInteger, nullable=True)
    deleted_at: Mapped[datetime] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))
    updated_at: Mapped[datetime] = mapped_column(nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))

    __table_args__ = (
        CheckConstraint("year BETWEEN 1 AND 5", name="ck_student_profiles_year"),
    )

    user = relationship("User", back_populates="student_profile")
