"""Add hostel joining plans, item stock and purchase records.

Revision ID: qa0061_hostel_joining_plans
Revises: qa0060_fix_snack_issue_check
Create Date: 2026-11-25

This feature is deliberately separate from seat allocation: a purchase is
linked to an existing hostel allocation, but issuing a package never changes
seat state. Purchase rows snapshot the plan name/price and every item's
name/code/quantity so later plan edits cannot rewrite history.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0061_hostel_joining_plans"
down_revision = "qa0060_fix_snack_issue_check"
branch_labels = None
depends_on = None


def _audit_columns() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "hostel_items",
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
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("code", sa.String(50), nullable=False),
        sa.Column("category", sa.String(40), nullable=False, server_default="OTHER"),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("unit", sa.String(30), nullable=False, server_default="PIECE"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        *_audit_columns(),
        sa.UniqueConstraint(
            "institution_id", "hostel_id", "code", name="uq_hostel_items_scope_code"
        ),
    )
    op.create_index("ix_hostel_items_institution", "hostel_items", ["institution_id"])
    op.create_index("ix_hostel_items_hostel", "hostel_items", ["hostel_id"])

    op.create_table(
        "hostel_item_inventory",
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
            "item_id",
            sa.String(36),
            sa.ForeignKey("hostel_items.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("quantity_on_hand", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reorder_level", sa.Integer(), nullable=False, server_default="0"),
        *_audit_columns(),
        sa.UniqueConstraint(
            "institution_id", "hostel_id", "item_id", name="uq_hostel_inventory_scope_item"
        ),
        sa.CheckConstraint("quantity_on_hand >= 0", name="ck_hostel_inventory_non_negative"),
    )
    op.create_index("ix_hostel_inventory_institution", "hostel_item_inventory", ["institution_id"])
    op.create_index("ix_hostel_inventory_hostel", "hostel_item_inventory", ["hostel_id"])

    op.create_table(
        "hostel_plans",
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
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("code", sa.String(50), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("image_url", sa.String(500), nullable=True),
        sa.Column("image_data", sa.LargeBinary(), nullable=True),
        sa.Column("image_content_type", sa.String(100), nullable=True),
        sa.Column("price", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        *_audit_columns(),
        sa.UniqueConstraint(
            "institution_id", "hostel_id", "code", name="uq_hostel_plans_scope_code"
        ),
        sa.CheckConstraint("price >= 0", name="ck_hostel_plans_price_non_negative"),
    )
    op.create_index("ix_hostel_plans_institution", "hostel_plans", ["institution_id"])
    op.create_index("ix_hostel_plans_hostel", "hostel_plans", ["hostel_id"])

    op.create_table(
        "hostel_plan_items",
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
            "plan_id",
            sa.String(36),
            sa.ForeignKey("hostel_plans.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "item_id",
            sa.String(36),
            sa.ForeignKey("hostel_items.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("quantity", sa.Integer(), nullable=False),
        *_audit_columns(),
        sa.UniqueConstraint("plan_id", "item_id", name="uq_hostel_plan_items_plan_item"),
        sa.CheckConstraint("quantity > 0", name="ck_hostel_plan_items_positive"),
    )
    op.create_index("ix_hostel_plan_items_plan", "hostel_plan_items", ["plan_id"])

    op.create_table(
        "hostel_plan_purchases",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "institution_id",
            sa.String(20),
            sa.ForeignKey("institutions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "hostel_id",
            sa.String(36),
            sa.ForeignKey("hostels.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "plan_id",
            sa.String(36),
            sa.ForeignKey("hostel_plans.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "student_id",
            sa.String(128),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "allocation_id",
            sa.String(36),
            sa.ForeignKey("hostel_allocations.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("plan_name", sa.String(150), nullable=False),
        sa.Column("plan_code", sa.String(50), nullable=False),
        sa.Column("plan_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="ISSUED"),
        sa.Column(
            "purchased_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        *_audit_columns(),
        sa.UniqueConstraint("allocation_id", name="uq_hostel_plan_purchase_allocation"),
    )
    op.create_index("ix_hostel_plan_purchases_institution", "hostel_plan_purchases", ["institution_id"])
    op.create_index("ix_hostel_plan_purchases_hostel", "hostel_plan_purchases", ["hostel_id"])
    op.create_index("ix_hostel_plan_purchases_plan", "hostel_plan_purchases", ["plan_id"])
    op.create_index("ix_hostel_plan_purchases_student", "hostel_plan_purchases", ["student_id"])

    op.create_table(
        "hostel_plan_purchase_items",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "institution_id",
            sa.String(20),
            sa.ForeignKey("institutions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "purchase_id",
            sa.String(36),
            sa.ForeignKey("hostel_plan_purchases.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "item_id",
            sa.String(36),
            sa.ForeignKey("hostel_items.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("item_name", sa.String(150), nullable=False),
        sa.Column("item_code", sa.String(50), nullable=False),
        sa.Column("unit", sa.String(30), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("purchase_id", "item_id", name="uq_hostel_purchase_items_purchase_item"),
        sa.CheckConstraint("quantity > 0", name="ck_hostel_purchase_items_positive"),
    )
    op.create_index("ix_hostel_purchase_items_purchase", "hostel_plan_purchase_items", ["purchase_id"])


def downgrade() -> None:
    op.drop_table("hostel_plan_purchase_items")
    op.drop_table("hostel_plan_purchases")
    op.drop_table("hostel_plan_items")
    op.drop_table("hostel_plans")
    op.drop_table("hostel_item_inventory")
    op.drop_table("hostel_items")
