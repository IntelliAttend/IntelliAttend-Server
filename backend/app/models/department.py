from datetime import UTC, datetime, timezone

from sqlalchemy import JSON, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class Department(Base):
    __tablename__ = "departments"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    code: Mapped[str] = mapped_column(String(10), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    institution = relationship("Institution", back_populates="departments")
    programs = relationship("Program", back_populates="department")
    users = relationship("User", back_populates="department")


class Program(Base):
    __tablename__ = "programs"

    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True
    )
    department_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("departments.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    code: Mapped[str] = mapped_column(String(20), nullable=True)
    duration_years: Mapped[int] = mapped_column(nullable=False, default=4)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    department = relationship("Department", back_populates="programs")


class Section(Base):
    __tablename__ = "sections"

    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True
    )
    program_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("programs.id", ondelete="RESTRICT"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    # The institution's own class level (Class 10 / Inter I / 1st Year ...),
    # chosen from tenant-owned class_levels. Distinct from the intake batch.
    class_level: Mapped[str | None] = mapped_column(
        String(60), nullable=True, index=True,
        comment="Institution-defined class level / year of study, not a batch",
    )
    # A2 (legacy): academic_year/semester are kept until the offering engine
    # (A8) exists, because enrolment still reads them. They are NOT the
    # authority for "which term is current" — term_id + academic_terms are.
    # Do not add new writers that treat these as canonical.
    academic_year: Mapped[str] = mapped_column(String(7), nullable=False)
    semester: Mapped[str] = mapped_column(String(20), nullable=False)
    # Links to the term row; nullable for expand/contract (migration 0048
    # backfills it). Once no writer leaves it NULL, make it NOT NULL (0049).
    term_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("academic_terms.id", ondelete="SET NULL"), nullable=True
    )
    # Stable intake cohort; sections stay A/B/C while the term changes.
    batch_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("admission_batches.id", ondelete="SET NULL"), nullable=True
    )
    capacity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Accent colour shown on the section allotment box (hex like #0d9488).
    color: Mapped[str | None] = mapped_column(String(20), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class Course(Base):
    __tablename__ = "courses"

    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    short_name: Mapped[str] = mapped_column(String(20), nullable=True)
    department_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("departments.id", ondelete="SET NULL"), nullable=True
    )
    credits: Mapped[int] = mapped_column(nullable=True)
    regulation_code: Mapped[str] = mapped_column(String(20), nullable=True)
    deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    institution = relationship("Institution", back_populates="courses")


class CourseOffering(Base):
    """A subject as offered to a real programme/class level/term.

    A Course is the subject catalogue entry; an offering says who it is taught
    to. Without this row a timetable cannot know which subjects belong to a
    class — a department alone is not an offering.
    """

    __tablename__ = "course_offerings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    course_code: Mapped[str] = mapped_column(
        String(20), ForeignKey("courses.code", ondelete="CASCADE"), nullable=False, index=True
    )
    program_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("programs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    class_level: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    term_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("academic_terms.id", ondelete="SET NULL"), nullable=True, index=True
    )
    is_active: Mapped[bool] = mapped_column(nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        Index(
            "uq_course_offerings_scope",
            "institution_id", "course_code", "program_id", "class_level", "term_id",
            unique=True,
        ),
    )


class Room(Base):
    __tablename__ = "rooms"

    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True
    )
    department_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("departments.id", ondelete="SET NULL"), nullable=True
    )
    room_number: Mapped[str] = mapped_column(String(20), nullable=False)
    building: Mapped[str] = mapped_column(String(50), nullable=True)
    floor: Mapped[str] = mapped_column(String(20), nullable=True)
    campus_id: Mapped[str] = mapped_column(String(50), nullable=True)
    latitude: Mapped[float] = mapped_column(nullable=True)
    longitude: Mapped[float] = mapped_column(nullable=True)
    geofence_radius: Mapped[int] = mapped_column(nullable=False, default=100)
    capacity: Mapped[int] = mapped_column(nullable=False, default=60)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    institution = relationship("Institution", back_populates="rooms")
    boards = relationship("BoardProfile", back_populates="room")

    __table_args__ = (
        ForeignKeyConstraint(
            ["institution_id", "campus_id"],
            ["campuses.institution_id", "campuses.id"],
            name="fk_rooms_campus",
            ondelete="RESTRICT",
        ),
    )


class Device(Base):
    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True
    )
    user_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    device_fingerprint: Mapped[str] = mapped_column(String(255), nullable=False)
    device_info: Mapped[dict] = mapped_column(JSON, nullable=True)
    platform: Mapped[str] = mapped_column(String(20), nullable=True)
    fcm_token: Mapped[str] = mapped_column(String(512), nullable=True)
    is_trusted: Mapped[bool] = mapped_column(nullable=False, default=False)
    is_rooted: Mapped[bool] = mapped_column(nullable=False, default=False)
    last_seen_at: Mapped[datetime] = mapped_column(nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    # Hot-path indexes: device-trust verification filters on (user_id,
    # device_fingerprint) and (user_id, status) on every student scan.
    __table_args__ = (
        Index("ix_devices_user_fingerprint", "user_id", "device_fingerprint"),
        Index("ix_devices_user_status", "user_id", "status"),
    )

    user = relationship("User", back_populates="devices")
