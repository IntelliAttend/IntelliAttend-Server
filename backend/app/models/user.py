from datetime import UTC, datetime, timezone

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="RESTRICT"), nullable=True
    )
    department_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("departments.id", ondelete="SET NULL"), nullable=True
    )
    # Uniqueness is tenant-scoped via ix_users_tenant_email (migration 0110).
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    phone: Mapped[str] = mapped_column(String(20), nullable=True)
    firebase_uid: Mapped[str | None] = mapped_column(String(255), nullable=True)
    auth_status: Mapped[str] = mapped_column(String(20), nullable=True, default="pending")

    # Stamped when authority is revoked. Any token issued before this instant
    # is refused immediately, without waiting for natural token expiry.
    permission_revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    first_login_completed: Mapped[bool] = mapped_column(Boolean, nullable=True, default=True)
    is_test_account: Mapped[bool] = mapped_column(Boolean, nullable=True, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(UTC)
    )

    __table_args__ = (
        CheckConstraint(
            "role IN ('student', 'faculty', 'admin', 'super_admin', 'hod', 'principal', "
            "'board', 'watchman', 'institution_admin', 'warden', 'hostel_admin', 'kitchen_manager', "
            "'store_keeper', 'accountant', 'viewer', 'registrar', 'accounts', 'exam_cell', "
            "'dean', 'accounts_admin', 'accounts_accountant', 'accounts_manager', "
            "'accounts_auditor', 'accounts_read_only', 'student_expenses_admin', 'staff')",
            name="ck_users_role",
        ),
        Index("ix_users_institution_role", "institution_id", "role"),
        Index("ix_users_department_role", "department_id", "role"),
    )

    institution = relationship("Institution", back_populates="users")
    department = relationship("Department", back_populates="users")
    role_assignments = relationship(
        "UserRole", back_populates="user", cascade="all, delete-orphan", lazy="selectin"
    )
    capability_overrides = relationship(
        "UserCapabilityOverride", back_populates="user", cascade="all, delete-orphan"
    )
    student_profile = relationship("StudentProfile", back_populates="user", uselist=False)
    faculty_profile = relationship("FacultyProfile", back_populates="user", uselist=False)
    board_profile = relationship("BoardProfile", back_populates="user", uselist=False)
    devices = relationship("Device", back_populates="user")
    enrollments = relationship("Enrollment", back_populates="student")
    attendance_records = relationship("AttendanceRecord", back_populates="student")
    notifications = relationship("StoredNotification", back_populates="user")
