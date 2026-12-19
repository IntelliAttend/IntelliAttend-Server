"""Add daily hostel attendance, leave records and guest bed allocation.

Revision ID: qa0063_hostel_attendance_guests
Revises: qa0062_widen_plan_student_id
Create Date: 2026-11-25

Attendance and bed availability are deliberately separate: an absent student
never frees their seat. A guest may only use an occupied seat when a leave
record covering the requested window has been approved, and temporary guest
allocations are blocked by a database exclusion constraint on seat + window.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0063_hostel_attendance_guests"
down_revision = "qa0062_widen_plan_student_id"
branch_labels = None
depends_on = None


def _audit() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    ]


def _actor(name: str, nullable: bool = True) -> sa.Column:
    return sa.Column(
        name,
        sa.String(128),
        sa.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=nullable,
    )


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")

    op.create_table(
        "hostel_attendance",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("hostel_id", sa.String(36), sa.ForeignKey("hostels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("student_id", sa.String(128), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("seat_id", sa.String(36), sa.ForeignKey("hostel_seats.id", ondelete="SET NULL"), nullable=True),
        sa.Column("room_id", sa.String(36), sa.ForeignKey("hostel_rooms.id", ondelete="SET NULL"), nullable=True),
        sa.Column("room_number", sa.String(30), nullable=True),
        sa.Column("seat_code", sa.String(30), nullable=True),
        sa.Column("attendance_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(30), nullable=False, server_default="NOT_MARKED"),
        sa.Column("check_in_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("check_out_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expected_return_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=True),
        _actor("marked_by"),
        *_audit(),
        sa.UniqueConstraint("institution_id", "hostel_id", "student_id", "attendance_date", name="uq_hostel_attendance_scope_student_date"),
        sa.CheckConstraint(
            "status IN ('PRESENT','ABSENT','ON_LEAVE','OUTSIDE_HOSTEL','NOT_MARKED')",
            name="ck_hostel_attendance_status",
        ),
    )
    op.create_index("ix_hostel_attendance_scope_date", "hostel_attendance", ["institution_id", "hostel_id", "attendance_date"])

    op.create_table(
        "hostel_leave_records",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("hostel_id", sa.String(36), sa.ForeignKey("hostels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("student_id", sa.String(128), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("leave_type", sa.String(40), nullable=False, server_default="OTHER"),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="PENDING"),
        _actor("created_by"),
        _actor("approved_by"),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        *_audit(),
        sa.CheckConstraint("valid_until > valid_from", name="ck_hostel_leave_range"),
        sa.CheckConstraint("status IN ('PENDING','APPROVED','REJECTED','CANCELLED')", name="ck_hostel_leave_status"),
    )
    op.create_index("ix_hostel_leave_scope_student", "hostel_leave_records", ["institution_id", "hostel_id", "student_id"])

    op.create_table(
        "hostel_guest_records",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("hostel_id", sa.String(36), sa.ForeignKey("hostels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("full_name", sa.String(150), nullable=False),
        sa.Column("contact_number", sa.String(30), nullable=False),
        sa.Column("id_reference", sa.String(100), nullable=True),
        sa.Column("purpose", sa.String(200), nullable=False),
        sa.Column("person_visited", sa.String(150), nullable=True),
        sa.Column("arrival_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expected_departure_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="REGISTERED"),
        _actor("created_by"),
        _actor("approved_by"),
        sa.Column("remarks", sa.Text(), nullable=True),
        *_audit(),
        sa.CheckConstraint("expected_departure_at > arrival_at", name="ck_hostel_guest_window"),
    )
    op.create_index("ix_hostel_guests_scope_status", "hostel_guest_records", ["institution_id", "hostel_id", "status"])

    op.create_table(
        "hostel_bed_temporary_availability",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("hostel_id", sa.String(36), sa.ForeignKey("hostels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("seat_id", sa.String(36), sa.ForeignKey("hostel_seats.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("student_id", sa.String(128), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column(
            "leave_record_id",
            sa.String(36),
            sa.ForeignKey("hostel_leave_records.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="PENDING"),
        _actor("requested_by"),
        _actor("approved_by"),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        *_audit(),
        sa.CheckConstraint("valid_until > valid_from", name="ck_hostel_temp_bed_window"),
        sa.CheckConstraint("status IN ('PENDING','APPROVED','REJECTED','RELEASED','EXPIRED')", name="ck_hostel_temp_bed_status"),
    )
    op.create_index("ix_hostel_temp_beds_scope_seat", "hostel_bed_temporary_availability", ["institution_id", "hostel_id", "seat_id"])

    op.create_table(
        "hostel_guest_allocations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("hostel_id", sa.String(36), sa.ForeignKey("hostels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("guest_id", sa.String(36), sa.ForeignKey("hostel_guest_records.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("seat_id", sa.String(36), sa.ForeignKey("hostel_seats.id", ondelete="RESTRICT"), nullable=False),
        sa.Column(
            "availability_id",
            sa.String(36),
            sa.ForeignKey("hostel_bed_temporary_availability.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="PENDING"),
        _actor("created_by"),
        _actor("approved_by"),
        _actor("checked_in_by"),
        _actor("checked_out_by"),
        sa.Column("checked_in_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("checked_out_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=True),
        *_audit(),
        sa.CheckConstraint("valid_until > valid_from", name="ck_hostel_guest_allocation_window"),
        sa.CheckConstraint(
            "status IN ('PENDING','APPROVED','CHECKED_IN','CHECKED_OUT','EXPIRED','CANCELLED')",
            name="ck_hostel_guest_allocation_status",
        ),
    )
    op.create_index("ix_hostel_guest_alloc_scope_status", "hostel_guest_allocations", ["institution_id", "hostel_id", "status"])
    op.execute(
        """
        ALTER TABLE hostel_guest_allocations
        ADD CONSTRAINT excl_hostel_guest_allocations_seat_window
        EXCLUDE USING gist (
            seat_id WITH =,
            tstzrange(valid_from, valid_until, '[)') WITH &&
        )
        WHERE (status IN ('APPROVED', 'CHECKED_IN'))
        """
    )

    op.create_table(
        "hostel_bed_allocation_history",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("institution_id", sa.String(20), sa.ForeignKey("institutions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("hostel_id", sa.String(36), sa.ForeignKey("hostels.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("seat_id", sa.String(36), sa.ForeignKey("hostel_seats.id", ondelete="SET NULL"), nullable=True),
        sa.Column("allocation_type", sa.String(20), nullable=False),
        sa.Column("reference_id", sa.String(36), nullable=False),
        sa.Column("student_id", sa.String(128), nullable=True),
        sa.Column("guest_id", sa.String(36), nullable=True),
        sa.Column("action", sa.String(30), nullable=False),
        sa.Column("from_status", sa.String(20), nullable=True),
        sa.Column("to_status", sa.String(20), nullable=True),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=True),
        _actor("actor_id"),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint(
            "allocation_type IN ('PERMANENT','TEMPORARY_GUEST')",
            name="ck_hostel_bed_history_type",
        ),
    )
    op.create_index("ix_hostel_bed_history_scope_ref", "hostel_bed_allocation_history", ["institution_id", "hostel_id", "reference_id"])


def downgrade() -> None:
    op.execute("ALTER TABLE hostel_guest_allocations DROP CONSTRAINT IF EXISTS excl_hostel_guest_allocations_seat_window")
    op.drop_table("hostel_bed_allocation_history")
    op.drop_table("hostel_guest_allocations")
    op.drop_table("hostel_bed_temporary_availability")
    op.drop_table("hostel_guest_records")
    op.drop_table("hostel_leave_records")
    op.drop_table("hostel_attendance")
