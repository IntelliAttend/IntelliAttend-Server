"""fees - catalogue, structures, agreements, receipts, adjustments, refunds

The money side of the student spine.

  fee_firms / fee_heads              the catalogue: billing families and components
  fee_structures / fee_structure_lines   reusable templates of (head, amount)
  fee_agreements / fee_agreement_lines  what each student was agreed to pay
  fee_receipts                       money in
  fee_adjustments                    waivers and other non-payment corrections
  fee_refunds                        money out, always through a workflow

There is deliberately no stored "due" column anywhere. Dues are computed:
agreed - paid - adjustments. A stored due goes stale the moment a receipt
lands.

Revision ID: 0058_fees
Revises: 0057_admissions
Create Date: 2026-11-11
"""

import sqlalchemy as sa

from alembic import op

revision = "0058_fees"
down_revision = "0057_admissions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "fee_firms",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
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
    op.create_index("ix_fee_firms_institution_id", "fee_firms", ["institution_id"])
    op.create_index("ix_fee_firms_code", "fee_firms", ["code"])

    op.create_table(
        "fee_heads",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("firm_id", sa.String(40), nullable=False),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("recurrence", sa.String(20), nullable=False, server_default="once"),
        sa.Column("is_mandatory", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(["firm_id"], ["fee_firms.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_fee_heads_institution_id", "fee_heads", ["institution_id"])
    op.create_index("ix_fee_heads_firm_id", "fee_heads", ["firm_id"])
    op.create_index("ix_fee_heads_code", "fee_heads", ["code"])

    op.create_table(
        "fee_structures",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("code", sa.String(60), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("programme_id", sa.String(20), nullable=True),
        sa.Column("campus_id", sa.String(20), nullable=True),
        sa.Column("academic_year", sa.String(9), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(["programme_id"], ["programs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_fee_structures_institution_id", "fee_structures", ["institution_id"])
    op.create_index("ix_fee_structures_code", "fee_structures", ["code"])
    op.create_index("ix_fee_structures_programme_id", "fee_structures", ["programme_id"])
    op.create_index("ix_fee_structures_campus_id", "fee_structures", ["campus_id"])
    op.create_index("ix_fee_structures_academic_year", "fee_structures", ["academic_year"])

    op.create_table(
        "fee_structure_lines",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("structure_id", sa.String(40), nullable=False),
        sa.Column("head_id", sa.String(40), nullable=False),
        sa.Column("amount", sa.Float(), nullable=False, server_default="0"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["structure_id"], ["fee_structures.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["head_id"], ["fee_heads.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_fee_structure_lines_institution_id", "fee_structure_lines", ["institution_id"]
    )
    op.create_index("ix_fee_structure_lines_structure_id", "fee_structure_lines", ["structure_id"])
    op.create_index("ix_fee_structure_lines_head_id", "fee_structure_lines", ["head_id"])

    op.create_table(
        "fee_agreements",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("student_id", sa.String(128), nullable=False),
        sa.Column("structure_id", sa.String(40), nullable=True),
        sa.Column("admission_id", sa.String(40), nullable=True),
        sa.Column("academic_year", sa.String(9), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("agreed_total", sa.Float(), nullable=False, server_default="0"),
        sa.Column(
            "agreed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column("agreed_by", sa.String(128), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["structure_id"], ["fee_structures.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_fee_agreements_institution_id", "fee_agreements", ["institution_id"])
    op.create_index("ix_fee_agreements_student_id", "fee_agreements", ["student_id"])
    op.create_index("ix_fee_agreements_structure_id", "fee_agreements", ["structure_id"])
    op.create_index("ix_fee_agreements_admission_id", "fee_agreements", ["admission_id"])
    op.create_index("ix_fee_agreements_academic_year", "fee_agreements", ["academic_year"])
    op.create_index("ix_fee_agreements_status", "fee_agreements", ["status"])

    op.create_table(
        "fee_agreement_lines",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("agreement_id", sa.String(40), nullable=False),
        sa.Column("head_id", sa.String(40), nullable=False),
        sa.Column("agreed_amount", sa.Float(), nullable=False, server_default="0"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["agreement_id"], ["fee_agreements.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["head_id"], ["fee_heads.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_fee_agreement_lines_institution_id", "fee_agreement_lines", ["institution_id"]
    )
    op.create_index(
        "ix_fee_agreement_lines_agreement_id", "fee_agreement_lines", ["agreement_id"]
    )
    op.create_index("ix_fee_agreement_lines_head_id", "fee_agreement_lines", ["head_id"])

    op.create_table(
        "fee_receipts",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("student_id", sa.String(128), nullable=False),
        sa.Column("agreement_id", sa.String(40), nullable=True),
        sa.Column("head_id", sa.String(40), nullable=True),
        sa.Column("number", sa.String(40), nullable=False),
        sa.Column("amount", sa.Float(), nullable=False),
        sa.Column("mode", sa.String(20), nullable=False, server_default="cash"),
        sa.Column("reference", sa.String(80), nullable=True),
        sa.Column("received_from", sa.String(150), nullable=True),
        sa.Column("received_by", sa.String(128), nullable=True),
        sa.Column(
            "received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column("period_label", sa.String(40), nullable=True),
        sa.Column("remarks", sa.Text(), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_by", sa.String(128), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["agreement_id"], ["fee_agreements.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["head_id"], ["fee_heads.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_fee_receipts_institution_id", "fee_receipts", ["institution_id"])
    op.create_index("ix_fee_receipts_student_id", "fee_receipts", ["student_id"])
    op.create_index("ix_fee_receipts_agreement_id", "fee_receipts", ["agreement_id"])
    op.create_index("ix_fee_receipts_head_id", "fee_receipts", ["head_id"])
    op.create_index("ix_fee_receipts_number", "fee_receipts", ["number"])
    op.create_index("ix_fee_receipts_received_at", "fee_receipts", ["received_at"])
    op.create_index("ix_fee_receipts_period_label", "fee_receipts", ["period_label"])

    op.create_table(
        "fee_adjustments",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("student_id", sa.String(128), nullable=False),
        sa.Column("agreement_id", sa.String(40), nullable=True),
        sa.Column("head_id", sa.String(40), nullable=True),
        sa.Column("kind", sa.String(20), nullable=False, server_default="credit"),
        sa.Column("amount", sa.Float(), nullable=False, server_default="0"),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("approved_by", sa.String(128), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(128), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["agreement_id"], ["fee_agreements.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["head_id"], ["fee_heads.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_fee_adjustments_institution_id", "fee_adjustments", ["institution_id"])
    op.create_index("ix_fee_adjustments_student_id", "fee_adjustments", ["student_id"])
    op.create_index("ix_fee_adjustments_agreement_id", "fee_adjustments", ["agreement_id"])
    op.create_index("ix_fee_adjustments_head_id", "fee_adjustments", ["head_id"])
    op.create_index("ix_fee_adjustments_created_at", "fee_adjustments", ["created_at"])

    op.create_table(
        "fee_refunds",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("student_id", sa.String(128), nullable=False),
        sa.Column("agreement_id", sa.String(40), nullable=True),
        sa.Column("receipt_id", sa.String(40), nullable=True),
        sa.Column("head_id", sa.String(40), nullable=True),
        sa.Column("amount", sa.Float(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="requested"),
        sa.Column("workflow_code", sa.String(80), nullable=False, server_default="fee.refund"),
        sa.Column("workflow_instance_id", sa.String(40), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paid_by", sa.String(128), nullable=True),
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
            ["agreement_id"], ["fee_agreements.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(["receipt_id"], ["fee_receipts.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["head_id"], ["fee_heads.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["workflow_instance_id"], ["workflow_instances.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_fee_refunds_institution_id", "fee_refunds", ["institution_id"])
    op.create_index("ix_fee_refunds_student_id", "fee_refunds", ["student_id"])
    op.create_index("ix_fee_refunds_agreement_id", "fee_refunds", ["agreement_id"])
    op.create_index("ix_fee_refunds_receipt_id", "fee_refunds", ["receipt_id"])
    op.create_index("ix_fee_refunds_head_id", "fee_refunds", ["head_id"])
    op.create_index("ix_fee_refunds_workflow_code", "fee_refunds", ["workflow_code"])
    op.create_index(
        "ix_fee_refunds_workflow_instance_id", "fee_refunds", ["workflow_instance_id"]
    )
    op.create_index("ix_fee_refunds_status", "fee_refunds", ["status"])
    op.create_index("ix_fee_refunds_requested_at", "fee_refunds", ["requested_at"])


def downgrade() -> None:
    op.drop_index("ix_fee_refunds_requested_at", table_name="fee_refunds")
    op.drop_index("ix_fee_refunds_status", table_name="fee_refunds")
    op.drop_index("ix_fee_refunds_workflow_instance_id", table_name="fee_refunds")
    op.drop_index("ix_fee_refunds_workflow_code", table_name="fee_refunds")
    op.drop_index("ix_fee_refunds_head_id", table_name="fee_refunds")
    op.drop_index("ix_fee_refunds_receipt_id", table_name="fee_refunds")
    op.drop_index("ix_fee_refunds_agreement_id", table_name="fee_refunds")
    op.drop_index("ix_fee_refunds_student_id", table_name="fee_refunds")
    op.drop_index("ix_fee_refunds_institution_id", table_name="fee_refunds")
    op.drop_table("fee_refunds")

    op.drop_index("ix_fee_adjustments_created_at", table_name="fee_adjustments")
    op.drop_index("ix_fee_adjustments_head_id", table_name="fee_adjustments")
    op.drop_index("ix_fee_adjustments_agreement_id", table_name="fee_adjustments")
    op.drop_index("ix_fee_adjustments_student_id", table_name="fee_adjustments")
    op.drop_index("ix_fee_adjustments_institution_id", table_name="fee_adjustments")
    op.drop_table("fee_adjustments")

    op.drop_index("ix_fee_receipts_period_label", table_name="fee_receipts")
    op.drop_index("ix_fee_receipts_received_at", table_name="fee_receipts")
    op.drop_index("ix_fee_receipts_number", table_name="fee_receipts")
    op.drop_index("ix_fee_receipts_head_id", table_name="fee_receipts")
    op.drop_index("ix_fee_receipts_agreement_id", table_name="fee_receipts")
    op.drop_index("ix_fee_receipts_student_id", table_name="fee_receipts")
    op.drop_index("ix_fee_receipts_institution_id", table_name="fee_receipts")
    op.drop_table("fee_receipts")

    op.drop_index("ix_fee_agreement_lines_head_id", table_name="fee_agreement_lines")
    op.drop_index("ix_fee_agreement_lines_agreement_id", table_name="fee_agreement_lines")
    op.drop_index(
        "ix_fee_agreement_lines_institution_id", table_name="fee_agreement_lines"
    )
    op.drop_table("fee_agreement_lines")

    op.drop_index("ix_fee_agreements_status", table_name="fee_agreements")
    op.drop_index("ix_fee_agreements_academic_year", table_name="fee_agreements")
    op.drop_index("ix_fee_agreements_admission_id", table_name="fee_agreements")
    op.drop_index("ix_fee_agreements_structure_id", table_name="fee_agreements")
    op.drop_index("ix_fee_agreements_student_id", table_name="fee_agreements")
    op.drop_index("ix_fee_agreements_institution_id", table_name="fee_agreements")
    op.drop_table("fee_agreements")

    op.drop_index("ix_fee_structure_lines_head_id", table_name="fee_structure_lines")
    op.drop_index("ix_fee_structure_lines_structure_id", table_name="fee_structure_lines")
    op.drop_index(
        "ix_fee_structure_lines_institution_id", table_name="fee_structure_lines"
    )
    op.drop_table("fee_structure_lines")

    op.drop_index("ix_fee_structures_academic_year", table_name="fee_structures")
    op.drop_index("ix_fee_structures_campus_id", table_name="fee_structures")
    op.drop_index("ix_fee_structures_programme_id", table_name="fee_structures")
    op.drop_index("ix_fee_structures_code", table_name="fee_structures")
    op.drop_index("ix_fee_structures_institution_id", table_name="fee_structures")
    op.drop_table("fee_structures")

    op.drop_index("ix_fee_heads_code", table_name="fee_heads")
    op.drop_index("ix_fee_heads_firm_id", table_name="fee_heads")
    op.drop_index("ix_fee_heads_institution_id", table_name="fee_heads")
    op.drop_table("fee_heads")

    op.drop_index("ix_fee_firms_code", table_name="fee_firms")
    op.drop_index("ix_fee_firms_institution_id", table_name="fee_firms")
    op.drop_table("fee_firms")
