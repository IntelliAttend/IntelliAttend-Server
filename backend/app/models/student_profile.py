from datetime import UTC, datetime, timezone

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    SmallInteger,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class StudentProfile(Base):
    __tablename__ = "student_profiles"

    # SQLite only auto-increments an INTEGER PRIMARY KEY, so the bigint
    # key gets a sqlite variant. PostgreSQL behaviour is unchanged.
    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True
    )
    user_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    roll_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    class_level: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    section_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("sections.id", ondelete="RESTRICT"), nullable=True
    )
    department_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("departments.id", ondelete="RESTRICT"), nullable=True
    )
    program_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("programs.id", ondelete="RESTRICT"), nullable=True
    )
    transport_zone_id: Mapped[str | None] = mapped_column(
        String(40), ForeignKey("transport_zones.id", ondelete="SET NULL"), nullable=True
    )
    year: Mapped[int] = mapped_column(SmallInteger, nullable=True)
    enrollment_year: Mapped[int] = mapped_column(SmallInteger, nullable=True)

    # ── Personal info ──────────────────────────────────────────────
    dob: Mapped[datetime] = mapped_column(Date, nullable=True)
    gender: Mapped[str] = mapped_column(String(10), nullable=True)
    personal_email: Mapped[str] = mapped_column(String(255), nullable=True)

    # ── Guardian info ──────────────────────────────────────────────
    father_name: Mapped[str] = mapped_column(String(150), nullable=True)
    father_phone: Mapped[str] = mapped_column(String(20), nullable=True)
    permanent_address: Mapped[str] = mapped_column(Text, nullable=True)

    # ── Admission info ─────────────────────────────────────────────
    admission_type: Mapped[str] = mapped_column(String(30), nullable=True)
    entrance_rank: Mapped[int] = mapped_column(nullable=True)

    # ── SSC (10th) ─────────────────────────────────────────────────
    ssc_school: Mapped[str] = mapped_column(String(250), nullable=True)
    ssc_score: Mapped[float] = mapped_column(Float, nullable=True)
    ssc_passout_year: Mapped[int] = mapped_column(SmallInteger, nullable=True)

    # ── Intermediate (12th) ────────────────────────────────────────
    inter_college: Mapped[str] = mapped_column(String(250), nullable=True)
    inter_score: Mapped[float] = mapped_column(Float, nullable=True)
    inter_passout_year: Mapped[int] = mapped_column(SmallInteger, nullable=True)

    # ── Diploma ────────────────────────────────────────────────────
    diploma_college: Mapped[str] = mapped_column(String(250), nullable=True)
    diploma_score: Mapped[float] = mapped_column(Float, nullable=True)
    diploma_passout_year: Mapped[int] = mapped_column(SmallInteger, nullable=True)

    # ── B.Tech performance ─────────────────────────────────────────
    btech_cgpa: Mapped[float] = mapped_column(Float, nullable=True)
    backlogs_count: Mapped[int] = mapped_column(SmallInteger, nullable=True)

    # ── ID card (flower_new_one) — optional, additive ───────────────
    photo_url: Mapped[str] = mapped_column(String(512), nullable=True)
    village: Mapped[str] = mapped_column(String(120), nullable=True)
    category: Mapped[str] = mapped_column(String(60), nullable=True)

    deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )

    __table_args__ = (
        # K-12 grades run 1..12; higher education runs years 1..5. One range
        # covers both, so a school may hold Class 8 and an engineering
        # college year 3 in the same table.
        CheckConstraint("year BETWEEN 1 AND 12", name="ck_student_profiles_year"),
    )

    user = relationship("User", back_populates="student_profile")
