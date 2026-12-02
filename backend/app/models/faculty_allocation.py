import uuid
from datetime import UTC, datetime, timezone

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _utcnow():
    return datetime.now(UTC)


class FacultyAllocation(Base):
    __tablename__ = "faculty_allocations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id"), nullable=False
    )
    faculty_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    course_code: Mapped[str] = mapped_column(
        String(20), ForeignKey("courses.code", ondelete="RESTRICT"), nullable=False
    )
    section_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("sections.id", ondelete="RESTRICT"), nullable=False
    )
    academic_year: Mapped[str] = mapped_column(String(7), nullable=False)
    semester: Mapped[int] = mapped_column(Integer, nullable=False)
    term_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("academic_terms.id", ondelete="SET NULL"), nullable=True
    )
    regulation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("regulations.id", ondelete="RESTRICT"), nullable=False
    )
    is_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(nullable=False, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        UniqueConstraint(
            "faculty_id",
            "course_code",
            "section_id",
            "academic_year",
            "semester",
            name="uq_faculty_allocations",
        ),
        Index("ix_faculty_allocations_faculty", "faculty_id"),
        Index("ix_faculty_allocations_section", "section_id"),
        Index("ix_faculty_allocations_course", "course_code"),
        Index("ix_faculty_allocations_active", "is_active", "institution_id"),
    )
