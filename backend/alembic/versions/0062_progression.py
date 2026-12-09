"""progression and alumni - the last stages of the student spine

  student_promotions  a student's move to the next class
  student_transfers   a mid-course change of section, campus, programme, session
  alumni_records      the student who has left

Both progression tables follow the same shape - request, workflow, apply -
and the change itself is applied by a subscriber reacting to one event, so
every path that promotes a student takes the same code.

Revision ID: 0062_progression
Revises: 0061_exams
Create Date: 2026-11-11
"""

import sqlalchemy as sa

from alembic import op

revision = "0062_progression"
down_revision = "0061_exams"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "student_promotions",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("student_id", sa.String(128), nullable=False),
        sa.Column("from_section_id", sa.String(50), nullable=True),
        sa.Column("to_section_id", sa.String(50), nullable=True),
        sa.Column("from_programme_id", sa.String(20), nullable=True),
        sa.Column("to_programme_id", sa.String(20), nullable=True),
        sa.Column("from_academic_year", sa.String(9), nullable=True),
        sa.Column("to_academic_year", sa.String(9), nullable=True),
        sa.Column("new_roll_number", sa.String(30), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="proposed"),
        sa.Column("workflow_code", sa.String(80), nullable=False, server_default="student.promotion"),
        sa.Column("workflow_instance_id", sa.String(40), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("applied_by", sa.String(128), nullable=True),
        sa.Column("requested_by", sa.String(128), nullable=True),
        sa.Column(
            "requested_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["from_section_id"], ["sections.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["to_section_id"], ["sections.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["from_programme_id"], ["programs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["to_programme_id"], ["programs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["workflow_instance_id"], ["workflow_instances.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_student_promotions_institution_id", "student_promotions", ["institution_id"]
    )
    op.create_index("ix_student_promotions_student_id", "student_promotions", ["student_id"])
    op.create_index(
        "ix_student_promotions_from_section_id", "student_promotions", ["from_section_id"]
    )
    op.create_index(
        "ix_student_promotions_to_section_id", "student_promotions", ["to_section_id"]
    )
    op.create_index(
        "ix_student_promotions_from_programme_id", "student_promotions", ["from_programme_id"]
    )
    op.create_index(
        "ix_student_promotions_to_programme_id", "student_promotions", ["to_programme_id"]
    )
    op.create_index(
        "ix_student_promotions_to_academic_year", "student_promotions", ["to_academic_year"]
    )
    op.create_index(
        "ix_student_promotions_new_roll_number", "student_promotions", ["new_roll_number"]
    )
    op.create_index("ix_student_promotions_status", "student_promotions", ["status"])
    op.create_index(
        "ix_student_promotions_workflow_code", "student_promotions", ["workflow_code"]
    )
    op.create_index(
        "ix_student_promotions_workflow_instance_id",
        "student_promotions",
        ["workflow_instance_id"],
    )
    op.create_index(
        "ix_student_promotions_requested_at", "student_promotions", ["requested_at"]
    )

    op.create_table(
        "student_transfers",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("student_id", sa.String(128), nullable=False),
        sa.Column("kind", sa.String(30), nullable=False, server_default="section"),
        sa.Column("from_section_id", sa.String(50), nullable=True),
        sa.Column("to_section_id", sa.String(50), nullable=True),
        sa.Column("from_programme_id", sa.String(20), nullable=True),
        sa.Column("to_programme_id", sa.String(20), nullable=True),
        sa.Column("effective_from", sa.Date(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="requested"),
        sa.Column("workflow_code", sa.String(80), nullable=False, server_default="student.transfer"),
        sa.Column("workflow_instance_id", sa.String(40), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("applied_by", sa.String(128), nullable=True),
        sa.Column("requested_by", sa.String(128), nullable=True),
        sa.Column(
            "requested_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["from_section_id"], ["sections.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["to_section_id"], ["sections.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["from_programme_id"], ["programs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["to_programme_id"], ["programs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["workflow_instance_id"], ["workflow_instances.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_student_transfers_institution_id", "student_transfers", ["institution_id"]
    )
    op.create_index("ix_student_transfers_student_id", "student_transfers", ["student_id"])
    op.create_index("ix_student_transfers_kind", "student_transfers", ["kind"])
    op.create_index(
        "ix_student_transfers_from_section_id", "student_transfers", ["from_section_id"]
    )
    op.create_index(
        "ix_student_transfers_to_section_id", "student_transfers", ["to_section_id"]
    )
    op.create_index(
        "ix_student_transfers_from_programme_id", "student_transfers", ["from_programme_id"]
    )
    op.create_index(
        "ix_student_transfers_to_programme_id", "student_transfers", ["to_programme_id"]
    )
    op.create_index("ix_student_transfers_status", "student_transfers", ["status"])
    op.create_index(
        "ix_student_transfers_workflow_code", "student_transfers", ["workflow_code"]
    )
    op.create_index(
        "ix_student_transfers_workflow_instance_id",
        "student_transfers",
        ["workflow_instance_id"],
    )
    op.create_index(
        "ix_student_transfers_requested_at", "student_transfers", ["requested_at"]
    )

    op.create_table(
        "alumni_records",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("student_id", sa.String(128), nullable=False),
        sa.Column("full_name", sa.String(150), nullable=False),
        sa.Column("roll_number", sa.String(30), nullable=True),
        sa.Column("programme_id", sa.String(20), nullable=True),
        sa.Column("section_id", sa.String(50), nullable=True),
        sa.Column("academic_year", sa.String(9), nullable=True),
        sa.Column("batch_year", sa.Integer(), nullable=True),
        sa.Column("left_on", sa.Date(), nullable=True),
        sa.Column("leaving_reason", sa.Text(), nullable=True),
        sa.Column("destination", sa.String(150), nullable=True),
        sa.Column("email", sa.String(255), nullable=True),
        sa.Column("phone", sa.String(20), nullable=True),
        sa.Column("exit_request_id", sa.String(40), nullable=True),
        sa.Column("is_contactable", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["programme_id"], ["programs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["section_id"], ["sections.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_alumni_records_institution_id", "alumni_records", ["institution_id"])
    op.create_index("ix_alumni_records_student_id", "alumni_records", ["student_id"])
    op.create_index("ix_alumni_records_full_name", "alumni_records", ["full_name"])
    op.create_index("ix_alumni_records_roll_number", "alumni_records", ["roll_number"])
    op.create_index("ix_alumni_records_programme_id", "alumni_records", ["programme_id"])
    op.create_index("ix_alumni_records_section_id", "alumni_records", ["section_id"])
    op.create_index("ix_alumni_records_academic_year", "alumni_records", ["academic_year"])
    op.create_index("ix_alumni_records_left_on", "alumni_records", ["left_on"])
    op.create_index("ix_alumni_records_email", "alumni_records", ["email"])
    op.create_index("ix_alumni_records_exit_request_id", "alumni_records", ["exit_request_id"])
    op.create_index("ix_alumni_records_created_at", "alumni_records", ["created_at"])
    op.create_index(
        "uq_alumni_student", "alumni_records", ["institution_id", "student_id"], unique=True
    )


def downgrade() -> None:
    op.drop_index("uq_alumni_student", table_name="alumni_records")
    op.drop_index("ix_alumni_records_created_at", table_name="alumni_records")
    op.drop_index("ix_alumni_records_exit_request_id", table_name="alumni_records")
    op.drop_index("ix_alumni_records_email", table_name="alumni_records")
    op.drop_index("ix_alumni_records_left_on", table_name="alumni_records")
    op.drop_index("ix_alumni_records_academic_year", table_name="alumni_records")
    op.drop_index("ix_alumni_records_section_id", table_name="alumni_records")
    op.drop_index("ix_alumni_records_programme_id", table_name="alumni_records")
    op.drop_index("ix_alumni_records_roll_number", table_name="alumni_records")
    op.drop_index("ix_alumni_records_full_name", table_name="alumni_records")
    op.drop_index("ix_alumni_records_student_id", table_name="alumni_records")
    op.drop_index("ix_alumni_records_institution_id", table_name="alumni_records")
    op.drop_table("alumni_records")

    op.drop_index("ix_student_transfers_requested_at", table_name="student_transfers")
    op.drop_index(
        "ix_student_transfers_workflow_instance_id", table_name="student_transfers"
    )
    op.drop_index("ix_student_transfers_workflow_code", table_name="student_transfers")
    op.drop_index("ix_student_transfers_status", table_name="student_transfers")
    op.drop_index("ix_student_transfers_to_programme_id", table_name="student_transfers")
    op.drop_index("ix_student_transfers_from_programme_id", table_name="student_transfers")
    op.drop_index("ix_student_transfers_to_section_id", table_name="student_transfers")
    op.drop_index("ix_student_transfers_from_section_id", table_name="student_transfers")
    op.drop_index("ix_student_transfers_kind", table_name="student_transfers")
    op.drop_index("ix_student_transfers_student_id", table_name="student_transfers")
    op.drop_index("ix_student_transfers_institution_id", table_name="student_transfers")
    op.drop_table("student_transfers")

    op.drop_index("ix_student_promotions_requested_at", table_name="student_promotions")
    op.drop_index(
        "ix_student_promotions_workflow_instance_id", table_name="student_promotions"
    )
    op.drop_index("ix_student_promotions_workflow_code", table_name="student_promotions")
    op.drop_index("ix_student_promotions_status", table_name="student_promotions")
    op.drop_index(
        "ix_student_promotions_new_roll_number", table_name="student_promotions"
    )
    op.drop_index(
        "ix_student_promotions_to_academic_year", table_name="student_promotions"
    )
    op.drop_index("ix_student_promotions_to_programme_id", table_name="student_promotions")
    op.drop_index(
        "ix_student_promotions_from_programme_id", table_name="student_promotions"
    )
    op.drop_index("ix_student_promotions_to_section_id", table_name="student_promotions")
    op.drop_index("ix_student_promotions_from_section_id", table_name="student_promotions")
    op.drop_index("ix_student_promotions_student_id", table_name="student_promotions")
    op.drop_index("ix_student_promotions_institution_id", table_name="student_promotions")
    op.drop_table("student_promotions")
