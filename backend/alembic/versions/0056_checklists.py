"""checklist templates, instances and items

One generic checklist machinery for every place a school hands something over
or takes something back:

  checklist_templates   a reusable list of items (issue / collect families)
  checklist_instances   one worked-through checklist against a subject
  checklist_items       one line of that checklist, with who/when/remark

SKOOL4U hard-codes these two families inside the admission page; here they
are one module, so onboarding, the fee counter, the hostel desk and the exam
hall all share it.

Revision ID: 0056_checklists
Revises: 0055_domain_events
Create Date: 2026-11-11
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0056_checklists"
down_revision = "0055_domain_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "checklist_templates",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("code", sa.String(60), nullable=False),
        sa.Column("family", sa.String(20), nullable=False, server_default="issue"),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("module_code", sa.String(40), nullable=False, server_default="attendance_core"),
        sa.Column(
            "items",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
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
    op.create_index("ix_checklist_templates_institution_id", "checklist_templates", ["institution_id"])
    op.create_index("ix_checklist_templates_code", "checklist_templates", ["code"])
    op.create_index("ix_checklist_templates_family", "checklist_templates", ["family"])
    op.create_index("ix_checklist_templates_module_code", "checklist_templates", ["module_code"])

    op.create_table(
        "checklist_instances",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("template_code", sa.String(60), nullable=False),
        sa.Column("family", sa.String(20), nullable=False, server_default="issue"),
        sa.Column("subject_type", sa.String(60), nullable=False),
        sa.Column("subject_id", sa.String(80), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("closed_by", sa.String(128), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(128), nullable=True),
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
    op.create_index("ix_checklist_instances_institution_id", "checklist_instances", ["institution_id"])
    op.create_index("ix_checklist_instances_template_code", "checklist_instances", ["template_code"])
    op.create_index("ix_checklist_instances_family", "checklist_instances", ["family"])
    op.create_index("ix_checklist_instances_subject_type", "checklist_instances", ["subject_type"])
    op.create_index("ix_checklist_instances_subject_id", "checklist_instances", ["subject_id"])
    op.create_index("ix_checklist_instances_status", "checklist_instances", ["status"])
    op.create_index("ix_checklist_instances_created_at", "checklist_instances", ["created_at"])

    op.create_table(
        "checklist_items",
        sa.Column("id", sa.String(40), nullable=False),
        sa.Column("institution_id", sa.String(20), nullable=True),
        sa.Column("instance_id", sa.String(40), nullable=False),
        sa.Column("item_key", sa.String(60), nullable=False),
        sa.Column("label", sa.String(160), nullable=False),
        sa.Column("is_required", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("remark", sa.Text(), nullable=True),
        sa.Column("completed_by", sa.String(128), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["institution_id"], ["institutions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["instance_id"], ["checklist_instances.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_checklist_items_institution_id", "checklist_items", ["institution_id"])
    op.create_index("ix_checklist_items_instance_id", "checklist_items", ["instance_id"])
    op.create_index("ix_checklist_items_status", "checklist_items", ["status"])


def downgrade() -> None:
    op.drop_index("ix_checklist_items_status", table_name="checklist_items")
    op.drop_index("ix_checklist_items_instance_id", table_name="checklist_items")
    op.drop_index("ix_checklist_items_institution_id", table_name="checklist_items")
    op.drop_table("checklist_items")

    op.drop_index("ix_checklist_instances_created_at", table_name="checklist_instances")
    op.drop_index("ix_checklist_instances_status", table_name="checklist_instances")
    op.drop_index("ix_checklist_instances_subject_id", table_name="checklist_instances")
    op.drop_index("ix_checklist_instances_subject_type", table_name="checklist_instances")
    op.drop_index("ix_checklist_instances_family", table_name="checklist_instances")
    op.drop_index("ix_checklist_instances_template_code", table_name="checklist_instances")
    op.drop_index("ix_checklist_instances_institution_id", table_name="checklist_instances")
    op.drop_table("checklist_instances")

    op.drop_index("ix_checklist_templates_module_code", table_name="checklist_templates")
    op.drop_index("ix_checklist_templates_family", table_name="checklist_templates")
    op.drop_index("ix_checklist_templates_code", table_name="checklist_templates")
    op.drop_index("ix_checklist_templates_institution_id", table_name="checklist_templates")
    op.drop_table("checklist_templates")
