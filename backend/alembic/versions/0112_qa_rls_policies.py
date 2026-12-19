"""Arm tenant RLS on all hostel/kitchen/accounts tables added by QA branch.

Revision ID: qa0112_rls_policies
Revises: qa0111_payee_types
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "qa0112_rls_policies"
down_revision = "qa0111_payee_types"
branch_labels = None
depends_on = None

TABLES = (
    "daily_meal_counts", "hostel_allocation_history", "hostel_allocations",
    "hostel_attendance", "hostel_bed_allocation_history", "hostel_bed_temporary_availability",
    "hostel_blocks", "hostel_floors", "hostel_guest_allocations", "hostel_guest_records",
    "hostel_item_inventory", "hostel_items", "hostel_leave_records", "hostel_members",
    "hostel_plan_items", "hostel_plan_purchase_items", "hostel_plan_purchases", "hostel_plans",
    "hostel_rooms", "hostel_seat_blocks", "hostel_seats", "hostels",
    "ingredient_categories", "ingredient_unit_conversions", "ingredients",
    "kitchen_audit_events", "kitchen_consumption", "kitchen_consumption_items",
    "kitchen_issue_items", "kitchen_issues", "kitchen_stock_balances",
    "kitchen_stock_batches", "kitchen_stock_ledger", "kitchen_wastage",
    "kitchen_wastage_items", "meal_plan_items", "meal_plan_requirements", "meal_plans",
    "meal_sessions", "menu_items", "menus", "purchase_plan_items", "purchase_plans",
    "purchase_receipt_items", "purchase_receipts", "recipe_ingredients", "recipe_versions",
    "recipes", "room_categories", "stock_locations", "suppliers", "unit_conversions",
    "units", "user_role_assignments",
    "expense_categories",
    "fuel_masters",
    "item_categories",
    "mess_attendance",
    "store_customers",
    "store_document_items",
    "store_documents",
    "store_items",
    "store_stock_balances",
    "store_stock_batches",
    "store_stock_ledger",
    "store_tax_rates",
    "stores_audit_events",
    "student_deposits",
    "student_expense_accounts",
    "student_expense_items",
    "student_expense_ledger",
    "student_expense_transactions",
    "student_expenses_audit_events",
    "student_paybacks",
    "payee_types",

)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table in TABLES:
        if bind.execute(sa.text("SELECT to_regclass(:t)"), {"t": table}).scalar() is None:
            continue
        exists = bind.execute(
            sa.text(
                "SELECT 1 FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid "
                "WHERE c.relname = :t AND p.polname = 'tenant_isolation'"
            ),
            {"t": table},
        ).first()
        if not exists:
            bind.execute(
                sa.text(
                    f"CREATE POLICY tenant_isolation ON {table} FOR ALL USING ("
                    "current_setting('app.current_platform', true) = 'true' "
                    "OR institution_id = current_setting('app.current_institution_id', true))"
                )
            )
        bind.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
        bind.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return
    for table in TABLES:
        bind.execute(sa.text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
        bind.execute(sa.text(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY"))
