"""admissions - the head of the student spine

One record carries a student from enquiry to enrolment: application number,
applicant/guardian/academic/medical/office-use field groups, fee agreement,
seat, admission number, and the enrolled student id.

The flow itself is a WorkflowEngine instance ('admission.approval'); this
table mirrors the state so lists can filter without joining, but the workflow
stays the authority.

Revision ID: 0057_admissions
Revises: 0056_checklists
Create Date: 2026-11-11
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0057_admissions"
down_revision = "0056_checklists"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "admissions",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("application_no", sa.String(40), nullable=False),
        sa.Column("admission_no", sa.String(40), nullable=True),
        sa.Column("workflow_code", sa.String(80), nullable=False, server_default="admission.approval"),
        sa.Column("workflow_instance_id", sa.String(40), nullable=True),
        sa.Column("state", sa.String(40), nullable=False, server_default="draft"),
        # applicant
        sa.Column("student_name", sa.String(150), nullable=False),
        sa.Column("dob", sa.Date(), nullable=True),
        sa.Column("gender", sa.String(10), nullable=True),
        sa.Column("blood_group", sa.String(10), nullable=True),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("city", sa.String(80), nullable=True),
        sa.Column("state_name", sa.String(80), nullable=True),
        sa.Column("pincode", sa.String(12), nullable=True),
        sa.Column("photo_url", sa.String(255), nullable=True),
        # guardian
        sa.Column("guardian_name", sa.String(150), nullable=True),
        sa.Column("guardian_relation", sa.String(30), nullable=True),
        sa.Column("guardian_phone", sa.String(20), nullable=True),
        sa.Column("guardian_email", sa.String(255), nullable=True),
        sa.Column("guardian_occupation", sa.String(80), nullable=True),
        # previous education
        sa.Column("previous_school", sa.String(200), nullable=True),
        sa.Column("previous_class", sa.String(60), nullable=True),
        sa.Column("previous_board", sa.String(80), nullable=True),
        sa.Column("previous_percentage", sa.Float(), nullable=True),
        sa.Column("previous_year", sa.Integer(), nullable=True),
        # medical
        sa.Column("allergies", sa.Text(), nullable=True),
        sa.Column("chronic_conditions", sa.Text(), nullable=True),
        sa.Column("medication", sa.Text(), nullable=True),
        sa.Column("medical_notes", sa.Text(), nullable=True),
        # office use
        sa.Column("source", sa.String(60), nullable=True),
        sa.Column("campaign", sa.String(80), nullable=True),
        sa.Column("counsellor", sa.String(128), nullable=True),
        sa.Column("enquiry_fee", sa.Float(), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("approved_by", sa.String(128), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        # placement
        sa.Column("programme_id", sa.String(20), nullable=True),
        sa.Column("campus_id", sa.String(20), nullable=True),
        sa.Column("section_id", sa.String(50), nullable=True),
        sa.Column("roll_number", sa.String(30), nullable=True),
        sa.Column("batch_year", sa.Integer(), nullable=True),
        sa.Column("admission_type", sa.String(30), nullable=True),
        # fee
        sa.Column("fee_structure_id", sa.String(40), nullable=True),
        sa.Column("fee_agreed_at", sa.DateTime(timezone=True), nullable=True),
        # enrolment
        sa.Column("student_id", sa.String(128), nullable=True),
        sa.Column("enrolled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "checklist_instance_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column("created_by", sa.String(128), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["workflow_instance_id"], ["workflow_instances.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["programme_id"], ["programs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["section_id"], ["sections.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_admissions_institution_id", "admissions", ["institution_id"])
    op.create_index("ix_admissions_application_no", "admissions", ["application_no"])
    op.create_index("ix_admissions_admission_no", "admissions", ["admission_no"])
    op.create_index("ix_admissions_workflow_code", "admissions", ["workflow_code"])
    op.create_index("ix_admissions_workflow_instance_id", "admissions", ["workflow_instance_id"])
    op.create_index("ix_admissions_state", "admissions", ["state"])
    op.create_index("ix_admissions_student_name", "admissions", ["student_name"])
    op.create_index("ix_admissions_guardian_phone", "admissions", ["guardian_phone"])
    op.create_index("ix_admissions_source", "admissions", ["source"])
    op.create_index("ix_admissions_programme_id", "admissions", ["programme_id"])
    op.create_index("ix_admissions_campus_id", "admissions", ["campus_id"])
    op.create_index("ix_admissions_section_id", "admissions", ["section_id"])
    op.create_index("ix_admissions_roll_number", "admissions", ["roll_number"])
    op.create_index("ix_admissions_fee_structure_id", "admissions", ["fee_structure_id"])
    op.create_index("ix_admissions_student_id", "admissions", ["student_id"])
    op.create_index("ix_admissions_created_at", "admissions", ["created_at"])
    op.create_index(
        "uq_admissions_application_no",
        "admissions",
        ["institution_id", "application_no"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_admissions_application_no", table_name="admissions")
    op.drop_index("ix_admissions_created_at", table_name="admissions")
    op.drop_index("ix_admissions_student_id", table_name="admissions")
    op.drop_index("ix_admissions_fee_structure_id", table_name="admissions")
    op.drop_index("ix_admissions_roll_number", table_name="admissions")
    op.drop_index("ix_admissions_section_id", table_name="admissions")
    op.drop_index("ix_admissions_campus_id", table_name="admissions")
    op.drop_index("ix_admissions_programme_id", table_name="admissions")
    op.drop_index("ix_admissions_source", table_name="admissions")
    op.drop_index("ix_admissions_guardian_phone", table_name="admissions")
    op.drop_index("ix_admissions_student_name", table_name="admissions")
    op.drop_index("ix_admissions_state", table_name="admissions")
    op.drop_index("ix_admissions_workflow_instance_id", table_name="admissions")
    op.drop_index("ix_admissions_workflow_code", table_name="admissions")
    op.drop_index("ix_admissions_admission_no", table_name="admissions")
    op.drop_index("ix_admissions_application_no", table_name="admissions")
    op.drop_index("ix_admissions_institution_id", table_name="admissions")
    op.drop_table("admissions")
