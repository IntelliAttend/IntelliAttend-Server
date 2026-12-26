"""
Attendance models — sessions, records, summary
"""

from datetime import UTC, datetime, timezone

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, UTCDateTime


class AttendanceSession(Base):
    __tablename__ = "attendance_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True
    )
    course_code: Mapped[str] = mapped_column(
        String(20), ForeignKey("courses.code", ondelete="RESTRICT"), nullable=False
    )
    section_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("sections.id", ondelete="RESTRICT"), nullable=False
    )
    faculty_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    room_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("rooms.id", ondelete="SET NULL"), nullable=True
    )
    slot_id: Mapped[int] = mapped_column(nullable=True)
    session_type: Mapped[str] = mapped_column(String(20), nullable=False, default="regular")
    academic_year: Mapped[str] = mapped_column(String(7), nullable=True)
    semester: Mapped[str] = mapped_column(String(20), nullable=True)
    term_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("academic_terms.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="scheduled")
    verification_policy: Mapped[dict] = mapped_column(JSON, nullable=True)
    otp_hash: Mapped[str] = mapped_column(String(64), nullable=True)
    qr_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_at: Mapped[datetime] = mapped_column(UTCDateTime(timezone=True), nullable=True)
    board_id: Mapped[str] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    version: Mapped[int] = mapped_column(nullable=False, default=0)
    attendance_category: Mapped[str | None] = mapped_column(
        String(20), nullable=True, default="academic", server_default="academic"
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    # Hot-path indexes: session lookups filter on these column pairs on every
    # student tap / board hydration; without them each lookup is a full table
    # scan that grows with total session history (see migration 0021).
    __table_args__ = (
        Index("ix_sessions_section_status", "section_id", "status"),
        Index("ix_sessions_room_status", "room_id", "status"),
        Index("ix_sessions_faculty_status", "faculty_id", "status"),
        Index("ix_sessions_status_created", "status", "created_at"),
        Index("ix_sessions_academic_semester", "academic_year", "semester"),
    )


class AttendanceRecord(Base):
    __tablename__ = "attendance_records"

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True
    )
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("attendance_sessions.id", ondelete="RESTRICT"), nullable=False
    )
    student_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="present")
    confidence_score: Mapped[float] = mapped_column(nullable=True, default=1.0)
    device_id: Mapped[str] = mapped_column(String(100), nullable=True)
    ip_address: Mapped[str] = mapped_column(String(45), nullable=True)
    user_agent: Mapped[str] = mapped_column(Text, nullable=True)
    scanned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint(
            "institution_id", "session_id", "student_id",
            name="uq_attendance_records_tenant_session_student",
        ),
    )

    student = relationship("User", back_populates="attendance_records")


class AttendanceRecordArchive(Base):
    """Immutable copy of a mark displaced by a deterministic-session reopen."""

    __tablename__ = "attendance_records_archive"

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True
    )
    institution_id: Mapped[str | None] = mapped_column(String(20), nullable=True)
    session_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    student_id: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    confidence_score: Mapped[float | None] = mapped_column(nullable=True)
    device_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(45), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(Text, nullable=True)
    scanned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    archived_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )


class AttendanceSummary(Base):
    __tablename__ = "attendance_summary"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=True
    )
    student_id: Mapped[str] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    course_code: Mapped[str] = mapped_column(
        String(20), ForeignKey("courses.code", ondelete="RESTRICT"), nullable=False
    )
    section_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("sections.id", ondelete="RESTRICT"), nullable=False
    )
    total_sessions: Mapped[int] = mapped_column(nullable=False, default=0)
    attended_sessions: Mapped[int] = mapped_column(nullable=False, default=0)
    attendance_percentage: Mapped[float] = mapped_column(nullable=False, default=0.0)
    academic_year: Mapped[str] = mapped_column(String(7), nullable=False)
    semester: Mapped[str] = mapped_column(String(20), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        UniqueConstraint(
            "institution_id",
            "student_id",
            "course_code",
            "section_id",
            "academic_year",
            "semester",
            name="uq_attendance_summary_tenant",
        ),
    )


class AttendanceAudit(Base):
    """Existing canonical audit trail for attendance marks and modifications."""

    __tablename__ = "attendance_audit"

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    attendance_record_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    event_type: Mapped[str] = mapped_column(String(30), nullable=False)
    trust_score: Mapped[float | None] = mapped_column(nullable=True)
    gps_latitude: Mapped[float | None] = mapped_column(nullable=True)
    gps_longitude: Mapped[float | None] = mapped_column(nullable=True)
    gps_accuracy: Mapped[float | None] = mapped_column(nullable=True)
    device_fingerprint: Mapped[str | None] = mapped_column(String(255), nullable=True)
    integrity_payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    is_offline: Mapped[bool] = mapped_column(nullable=False, default=False)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
