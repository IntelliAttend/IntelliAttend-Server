"""examinations - assessment stage of the spine

  exam_types            the catalogue: unit test, midterm, final, public exam
  exam_cycles           one run of an exam for a section in an academic year
  exam_subjects         the subjects in that cycle, with max marks and weight
  exam_registrations    who is sitting it
  exam_seating          where each candidate sits (room, seat)
  exam_marks            the marks, per candidate per subject
  grade_scales          the grading scheme for a tenant
  grade_bands           the percentage ranges inside a scale

Grading is tenant-owned: the pass mark and the bands are rows, not
constants. Seating is what makes this ours - the exam hall's SmartBoard
displays the seat map for that session.

Revision ID: 0061_exams
Revises: 0060_exit
Create Date: 2026-11-11
"""

import sqlalchemy as sa

from alembic import op

revision = "0061_exams"
down_revision = "0060_exit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "exam_types",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("weight", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_exam_types_institution_id", "exam_types", ["institution_id"])
    op.create_index("ix_exam_types_code", "exam_types", ["code"])

    op.create_table(
        "exam_cycles",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("exam_type_id", sa.String(40), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("section_id", sa.String(50), nullable=True),
        sa.Column("programme_id", sa.String(20), nullable=True),
        sa.Column("academic_year", sa.String(9), nullable=True),
        sa.Column("term_id", sa.String(40), nullable=True),
        sa.Column("exam_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("workflow_code", sa.String(80), nullable=False, server_default="exam.publication"),
        sa.Column("workflow_instance_id", sa.String(40), nullable=True),
        sa.Column("passing_percentage", sa.Float(), nullable=True),
        sa.Column("created_by", sa.String(128), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(["exam_type_id"], ["exam_types.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["section_id"], ["sections.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["programme_id"], ["programs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["term_id"], ["academic_terms.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["workflow_instance_id"], ["workflow_instances.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_exam_cycles_institution_id", "exam_cycles", ["institution_id"])
    op.create_index("ix_exam_cycles_exam_type_id", "exam_cycles", ["exam_type_id"])
    op.create_index("ix_exam_cycles_section_id", "exam_cycles", ["section_id"])
    op.create_index("ix_exam_cycles_programme_id", "exam_cycles", ["programme_id"])
    op.create_index("ix_exam_cycles_academic_year", "exam_cycles", ["academic_year"])
    op.create_index("ix_exam_cycles_term_id", "exam_cycles", ["term_id"])
    op.create_index("ix_exam_cycles_exam_date", "exam_cycles", ["exam_date"])
    op.create_index("ix_exam_cycles_status", "exam_cycles", ["status"])
    op.create_index("ix_exam_cycles_workflow_code", "exam_cycles", ["workflow_code"])
    op.create_index(
        "ix_exam_cycles_workflow_instance_id", "exam_cycles", ["workflow_instance_id"]
    )
    op.create_index("ix_exam_cycles_created_at", "exam_cycles", ["created_at"])

    op.create_table(
        "exam_subjects",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("exam_cycle_id", sa.String(40), nullable=False),
        sa.Column("subject_code", sa.String(40), nullable=False),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("max_marks", sa.Float(), nullable=False, server_default="100"),
        sa.Column("weight", sa.Float(), nullable=False, server_default="1.0"),
        sa.Column("exam_date", sa.Date(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["exam_cycle_id"], ["exam_cycles.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "exam_cycle_id", "subject_code", name="uq_exam_subjects_cycle_subject"
        ),
    )
    op.create_index("ix_exam_subjects_institution_id", "exam_subjects", ["institution_id"])
    op.create_index("ix_exam_subjects_exam_cycle_id", "exam_subjects", ["exam_cycle_id"])
    op.create_index("ix_exam_subjects_subject_code", "exam_subjects", ["subject_code"])

    op.create_table(
        "exam_registrations",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("exam_cycle_id", sa.String(40), nullable=False),
        sa.Column("student_id", sa.String(128), nullable=False),
        sa.Column("roll_number", sa.String(30), nullable=True),
        sa.Column("is_absent", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("absent_reason", sa.String(120), nullable=True),
        sa.Column(
            "registered_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["exam_cycle_id"], ["exam_cycles.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "exam_cycle_id", "student_id", name="uq_exam_registrations_cycle_student"
        ),
    )
    op.create_index(
        "ix_exam_registrations_institution_id", "exam_registrations", ["institution_id"]
    )
    op.create_index("ix_exam_registrations_exam_cycle_id", "exam_registrations", ["exam_cycle_id"])
    op.create_index("ix_exam_registrations_student_id", "exam_registrations", ["student_id"])
    op.create_index("ix_exam_registrations_roll_number", "exam_registrations", ["roll_number"])

    op.create_table(
        "exam_seating",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("exam_cycle_id", sa.String(40), nullable=False),
        sa.Column("registration_id", sa.String(40), nullable=False),
        sa.Column("room_id", sa.String(50), nullable=False),
        sa.Column("seat_number", sa.String(20), nullable=False),
        sa.Column("row_label", sa.String(20), nullable=True),
        sa.Column("seat_label", sa.String(20), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["exam_cycle_id"], ["exam_cycles.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["registration_id"], ["exam_registrations.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["room_id"], ["rooms.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "exam_cycle_id", "room_id", "seat_number", name="uq_exam_seating_room_seat"
        ),
        sa.UniqueConstraint("registration_id", name="uq_exam_seating_registration"),
    )
    op.create_index("ix_exam_seating_institution_id", "exam_seating", ["institution_id"])
    op.create_index("ix_exam_seating_exam_cycle_id", "exam_seating", ["exam_cycle_id"])
    op.create_index("ix_exam_seating_registration_id", "exam_seating", ["registration_id"])
    op.create_index("ix_exam_seating_room_id", "exam_seating", ["room_id"])

    op.create_table(
        "exam_marks",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("exam_cycle_id", sa.String(40), nullable=False),
        sa.Column("registration_id", sa.String(40), nullable=False),
        sa.Column("exam_subject_id", sa.String(40), nullable=False),
        sa.Column("marks_obtained", sa.Float(), nullable=True),
        sa.Column("grade", sa.String(40), nullable=True),
        sa.Column("remarks", sa.String(255), nullable=True),
        sa.Column("entered_by", sa.String(128), nullable=True),
        sa.Column("entered_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["exam_cycle_id"], ["exam_cycles.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["registration_id"], ["exam_registrations.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["exam_subject_id"], ["exam_subjects.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "registration_id", "exam_subject_id", name="uq_exam_marks_registration_subject"
        ),
    )
    op.create_index("ix_exam_marks_institution_id", "exam_marks", ["institution_id"])
    op.create_index("ix_exam_marks_exam_cycle_id", "exam_marks", ["exam_cycle_id"])
    op.create_index("ix_exam_marks_registration_id", "exam_marks", ["registration_id"])
    op.create_index("ix_exam_marks_exam_subject_id", "exam_marks", ["exam_subject_id"])
    op.create_index("ix_exam_marks_grade", "exam_marks", ["grade"])

    op.create_table(
        "grade_scales",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("code", sa.String(60), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("scope_type", sa.String(20), nullable=False, server_default="institution"),
        sa.Column("scope_id", sa.String(40), nullable=True),
        sa.Column("passing_percentage", sa.Float(), nullable=False, server_default="33.0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_grade_scales_institution_id", "grade_scales", ["institution_id"])
    op.create_index("ix_grade_scales_code", "grade_scales", ["code"])
    op.create_index("ix_grade_scales_scope_id", "grade_scales", ["scope_id"])

    op.create_table(
        "grade_bands",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("grade_scale_id", sa.String(40), nullable=False),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("min_percentage", sa.Float(), nullable=False),
        sa.Column("max_percentage", sa.Float(), nullable=False),
        sa.Column("grade_point", sa.Float(), nullable=True),
        sa.Column("is_passing", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["grade_scale_id"], ["grade_scales.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("grade_scale_id", "code", name="uq_grade_bands_scale_code"),
    )
    op.create_index("ix_grade_bands_institution_id", "grade_bands", ["institution_id"])
    op.create_index("ix_grade_bands_grade_scale_id", "grade_bands", ["grade_scale_id"])
    op.create_index("ix_grade_bands_code", "grade_bands", ["code"])
    op.create_index("ix_grade_bands_range", "grade_bands", ["grade_scale_id", "min_percentage"])


def downgrade() -> None:
    op.drop_index("ix_grade_bands_range", table_name="grade_bands")
    op.drop_index("ix_grade_bands_code", table_name="grade_bands")
    op.drop_index("ix_grade_bands_grade_scale_id", table_name="grade_bands")
    op.drop_index("ix_grade_bands_institution_id", table_name="grade_bands")
    op.drop_table("grade_bands")

    op.drop_index("ix_grade_scales_scope_id", table_name="grade_scales")
    op.drop_index("ix_grade_scales_code", table_name="grade_scales")
    op.drop_index("ix_grade_scales_institution_id", table_name="grade_scales")
    op.drop_table("grade_scales")

    op.drop_index("ix_exam_marks_grade", table_name="exam_marks")
    op.drop_index("ix_exam_marks_exam_subject_id", table_name="exam_marks")
    op.drop_index("ix_exam_marks_registration_id", table_name="exam_marks")
    op.drop_index("ix_exam_marks_exam_cycle_id", table_name="exam_marks")
    op.drop_index("ix_exam_marks_institution_id", table_name="exam_marks")
    op.drop_table("exam_marks")

    op.drop_index("ix_exam_seating_room_id", table_name="exam_seating")
    op.drop_index("ix_exam_seating_registration_id", table_name="exam_seating")
    op.drop_index("ix_exam_seating_exam_cycle_id", table_name="exam_seating")
    op.drop_index("ix_exam_seating_institution_id", table_name="exam_seating")
    op.drop_table("exam_seating")

    op.drop_index("ix_exam_registrations_roll_number", table_name="exam_registrations")
    op.drop_index("ix_exam_registrations_student_id", table_name="exam_registrations")
    op.drop_index("ix_exam_registrations_exam_cycle_id", table_name="exam_registrations")
    op.drop_index(
        "ix_exam_registrations_institution_id", table_name="exam_registrations"
    )
    op.drop_table("exam_registrations")

    op.drop_index("ix_exam_subjects_subject_code", table_name="exam_subjects")
    op.drop_index("ix_exam_subjects_exam_cycle_id", table_name="exam_subjects")
    op.drop_index("ix_exam_subjects_institution_id", table_name="exam_subjects")
    op.drop_table("exam_subjects")

    op.drop_index("ix_exam_cycles_created_at", table_name="exam_cycles")
    op.drop_index(
        "ix_exam_cycles_workflow_instance_id", table_name="exam_cycles"
    )
    op.drop_index("ix_exam_cycles_workflow_code", table_name="exam_cycles")
    op.drop_index("ix_exam_cycles_status", table_name="exam_cycles")
    op.drop_index("ix_exam_cycles_exam_date", table_name="exam_cycles")
    op.drop_index("ix_exam_cycles_term_id", table_name="exam_cycles")
    op.drop_index("ix_exam_cycles_academic_year", table_name="exam_cycles")
    op.drop_index("ix_exam_cycles_programme_id", table_name="exam_cycles")
    op.drop_index("ix_exam_cycles_section_id", table_name="exam_cycles")
    op.drop_index("ix_exam_cycles_exam_type_id", table_name="exam_cycles")
    op.drop_index("ix_exam_cycles_institution_id", table_name="exam_cycles")
    op.drop_table("exam_cycles")

    op.drop_index("ix_exam_types_code", table_name="exam_types")
    op.drop_index("ix_exam_types_institution_id", table_name="exam_types")
    op.drop_table("exam_types")
