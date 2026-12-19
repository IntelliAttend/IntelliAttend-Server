"""Integrate hostel attendance with the canonical Attendance Engine.

Revision ID: qa0064_hostel_attendance_engine
Revises: qa0063_hostel_attendance_guests
Create Date: 2026-11-27

Hostel attendance is now a category of the existing attendance_sessions /
attendance_records tables. This migration removes the duplicate hostel
attendance and hostel leave tables, adds optional category/scope columns to
the canonical session table, and seeds the sentinel academic rows needed by
the existing session/report joins.
"""

from datetime import UTC, datetime

import sqlalchemy as sa

from alembic import op

revision = "qa0064_hostel_attendance_engine"
down_revision = "qa0063_hostel_attendance_guests"
branch_labels = None
depends_on = None

_HOSTEL_CATEGORY = "hostel"
_ACADEMIC_CATEGORY = "academic"


def upgrade() -> None:
    op.add_column(
        "attendance_sessions",
        sa.Column(
            "attendance_category",
            sa.String(20),
            nullable=True,
            server_default=_ACADEMIC_CATEGORY,
        ),
    )
    op.add_column("attendance_sessions", sa.Column("hostel_id", sa.String(36), nullable=True))
    op.add_column(
        "attendance_sessions", sa.Column("hostel_room_id", sa.String(36), nullable=True)
    )
    op.create_check_constraint(
        "ck_attendance_sessions_category",
        "attendance_sessions",
        "attendance_category IS NULL OR attendance_category IN ('academic', 'hostel')",
    )
    op.create_index(
        "ix_attendance_sessions_category_created",
        "attendance_sessions",
        ["institution_id", "attendance_category", "created_at"],
    )
    op.create_index(
        "ix_attendance_sessions_hostel_room",
        "attendance_sessions",
        ["institution_id", "hostel_id", "hostel_room_id", "created_at"],
    )

    # Existing rows are academic by definition.
    op.execute(
        sa.text(
            "UPDATE attendance_sessions SET attendance_category = :academic "
            "WHERE attendance_category IS NULL"
        ).bindparams(academic=_ACADEMIC_CATEGORY)
    )

    # Sentinel rows satisfy the existing NOT NULL course/section FKs without
    # duplicating academic enrollments. Hostel rosters come from allocations.
    # The rehearsal/empty DB may have no institution rows; create a neutral
    # tenant so thetenant-scoped seed rows satisfy NOT NULL constraints.
    op.execute(
        "INSERT INTO institutions (id, name, slug, status, timezone, isolation_mode, "
        "legal_name, display_name, institution_type) "
        "SELECT 'qa-hostel-tenant', 'QA Hostel Tenant', 'qa-hostel', 'active', "
        "'Asia/Kolkata', 'pool', '', '', 'college' "
        "WHERE NOT EXISTS (SELECT 1 FROM institutions LIMIT 1)"
    )
    now = datetime.now(UTC)
    op.execute(
        sa.text(
            "INSERT INTO courses (code, name, short_name, credits, created_at, updated_at, institution_id) "
            "SELECT 'HOSTEL', 'Hostel Attendance', 'HOSTEL', 1, CAST(:now AS timestamptz), CAST(:now AS timestamptz), COALESCE((SELECT id FROM institutions LIMIT 1), 'qa-hostel-tenant') "
            "WHERE NOT EXISTS (SELECT 1 FROM courses WHERE code = 'HOSTEL')"
        ).bindparams(now=now)
    )
    op.execute(
        sa.text(
            "INSERT INTO sections "
            "(id, name, academic_year, semester, created_at, updated_at, institution_id) "
            "SELECT 'HOSTEL', 'Hostel Attendance', 'HOSTEL', 'HOSTEL', CAST(:now AS timestamptz), CAST(:now AS timestamptz), COALESCE((SELECT id FROM institutions LIMIT 1), 'qa-hostel-tenant') "
            "WHERE NOT EXISTS (SELECT 1 FROM sections WHERE id = 'HOSTEL')"
        ).bindparams(now=now)
    )

    # Guest-bed temporary availability no longer points at a hostel-only leave
    # table; approved leave is read from the existing leave_requests module.
    op.execute(
        "ALTER TABLE hostel_bed_temporary_availability "
        "DROP CONSTRAINT IF EXISTS fk_hostel_bed_temporary_availability_leave_record_id_ho_7a5c"
    )
    op.execute("UPDATE hostel_bed_temporary_availability SET leave_record_id = NULL")
    op.create_foreign_key(
        "fk_hostel_temp_bed_leave_request",
        "hostel_bed_temporary_availability",
        "leave_requests",
        ["leave_record_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.drop_table("hostel_attendance")
    op.drop_table("hostel_leave_records")


def downgrade() -> None:
    op.create_table(
        "hostel_leave_records",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "institution_id",
            sa.String(20),
            sa.ForeignKey("institutions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "hostel_id",
            sa.String(36),
            sa.ForeignKey("hostels.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "student_id",
            sa.String(128),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("leave_type", sa.String(40), nullable=False, server_default="OTHER"),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="PENDING"),
        sa.Column("created_by", sa.String(128), nullable=True),
        sa.Column("approved_by", sa.String(128), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("valid_until > valid_from", name="ck_hostel_leave_range"),
        sa.CheckConstraint(
            "status IN ('PENDING','APPROVED','REJECTED','CANCELLED')",
            name="ck_hostel_leave_status",
        ),
    )
    op.create_table(
        "hostel_attendance",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "institution_id",
            sa.String(20),
            sa.ForeignKey("institutions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "hostel_id",
            sa.String(36),
            sa.ForeignKey("hostels.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "student_id",
            sa.String(128),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("seat_id", sa.String(36), nullable=True),
        sa.Column("room_id", sa.String(36), nullable=True),
        sa.Column("room_number", sa.String(30), nullable=True),
        sa.Column("seat_code", sa.String(30), nullable=True),
        sa.Column("attendance_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(30), nullable=False, server_default="NOT_MARKED"),
        sa.Column("check_in_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("check_out_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expected_return_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("marked_by", sa.String(128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint(
            "institution_id",
            "hostel_id",
            "student_id",
            "attendance_date",
            name="uq_hostel_attendance_scope_student_date",
        ),
        sa.CheckConstraint(
            "status IN ('PRESENT','ABSENT','ON_LEAVE','OUTSIDE_HOSTEL','NOT_MARKED')",
            name="ck_hostel_attendance_status",
        ),
    )
    op.execute(
        "ALTER TABLE hostel_bed_temporary_availability "
        "DROP CONSTRAINT IF EXISTS fk_hostel_temp_bed_leave_request"
    )
    op.execute(
        "ALTER TABLE hostel_bed_temporary_availability "
        "ADD CONSTRAINT fk_hostel_bed_temporary_availability_leave_record_id_ho_7a5c "
        "FOREIGN KEY (leave_record_id) REFERENCES hostel_leave_records(id) ON DELETE SET NULL"
    )
    op.drop_index("ix_attendance_sessions_hostel_room", table_name="attendance_sessions")
    op.drop_index("ix_attendance_sessions_category_created", table_name="attendance_sessions")
    op.drop_constraint("ck_attendance_sessions_category", "attendance_sessions", type_="check")
    op.drop_column("attendance_sessions", "hostel_room_id")
    op.drop_column("attendance_sessions", "hostel_id")
    op.drop_column("attendance_sessions", "attendance_category")
