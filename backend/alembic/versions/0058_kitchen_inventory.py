"""kitchen inventory, planning and consumption schema

Revision ID: qa0058_kitchen_inventory
Revises: qa0057_retire_legacy_store
Create Date: 2026-11-22

Creates the tenant-owned hostel kitchen domain. Recipe versions are immutable
after publication, meal plans freeze their requirement snapshots, stock is
moved only through the append-only ledger, and purchase receipts add stock only
when approved.

Every table carries ``institution_id``, an index and an RLS policy. Operational
rows also carry ``hostel_id`` and/or ``stock_location_id`` for contextual scope.
"""

import sqlalchemy as sa

from alembic import op

revision = "qa0058_kitchen_inventory"
down_revision = "qa0057_retire_legacy_store"
branch_labels = None
depends_on = None

_KITCHEN_TABLES = (
    "ingredient_categories",
    "ingredients",
    "ingredient_unit_conversions",
    "hostel_members",
    "daily_meal_counts",
    "menus",
    "recipes",
    "recipe_versions",
    "recipe_ingredients",
    "menu_items",
    "meal_plans",
    "meal_plan_items",
    "meal_plan_requirements",
    "kitchen_stock_batches",
    "kitchen_stock_balances",
    "kitchen_stock_ledger",
    "purchase_plans",
    "purchase_plan_items",
    "purchase_receipts",
    "purchase_receipt_items",
    "kitchen_issues",
    "kitchen_issue_items",
    "kitchen_consumption",
    "kitchen_consumption_items",
    "kitchen_wastage",
    "kitchen_wastage_items",
    "kitchen_audit_events",
)


def _enable_rls(table: str) -> None:
    op.execute(
        f"""
        ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
        DROP POLICY IF EXISTS tenant_isolation ON {table};
        CREATE POLICY tenant_isolation ON {table}
            FOR ALL
            USING (
                current_setting('app.current_user_role', true) = 'super_admin'
                OR institution_id = current_setting('app.current_institution_id', true)
            )
            WITH CHECK (
                current_setting('app.current_user_role', true) = 'super_admin'
                OR institution_id = current_setting('app.current_institution_id', true)
            );
        """
    )


def upgrade() -> None:
    op.create_table(
        "ingredient_categories",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('name', sa.String(150), nullable=False),
        sa.Column('code', sa.String(30), nullable=False),
        sa.Column('description', sa.String(500), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('institution_id', 'code', name='uq_ingredient_categories_scope_code'),
    )
    op.create_index('ix_ingredient_categories_institution_id', "ingredient_categories", ['institution_id'])

    op.create_table(
        "ingredients",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('category_id', sa.String(36), nullable=True),
        sa.Column('name', sa.String(200), nullable=False),
        sa.Column('code', sa.String(50), nullable=False),
        sa.Column('base_unit_id', sa.String(36), nullable=False),
        sa.Column('purchase_unit_id', sa.String(36), nullable=True),
        sa.Column('description', sa.String(500), nullable=True),
        sa.Column('minimum_stock', sa.Numeric(16, 4), nullable=False),
        sa.Column('reorder_level', sa.Numeric(16, 4), nullable=False),
        sa.Column('maximum_stock', sa.Numeric(16, 4), nullable=False),
        sa.Column('standard_cost', sa.Numeric(14, 4), nullable=False),
        sa.Column('shelf_life_days', sa.Integer(), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['base_unit_id'], ['units.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['category_id'], ['ingredient_categories.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['purchase_unit_id'], ['units.id'], ondelete='SET NULL'),
        sa.UniqueConstraint('institution_id', 'code', name='uq_ingredients_scope_code'),
        sa.CheckConstraint('minimum_stock >= 0 AND reorder_level >= 0 AND maximum_stock >= 0 AND standard_cost >= 0', name='ck_ingredients_ck_ingredients_non_negative'),
    )
    op.create_index('ix_ingredients_category_id', "ingredients", ['category_id'])
    op.create_index('ix_ingredients_institution_id', "ingredients", ['institution_id'])

    op.create_table(
        "ingredient_unit_conversions",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('ingredient_id', sa.String(36), nullable=False),
        sa.Column('from_unit_id', sa.String(36), nullable=False),
        sa.Column('to_unit_id', sa.String(36), nullable=False),
        sa.Column('factor', sa.Numeric(18, 6), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['ingredient_id'], ['ingredients.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('institution_id', 'ingredient_id', 'from_unit_id', 'to_unit_id', name='uq_ingredient_unit_conversions_scope'),
        sa.CheckConstraint('factor > 0', name='ck_ingredient_unit_conversions_ck_ingredient_unit_conversions_factor'),
        sa.ForeignKeyConstraint(['from_unit_id'], ['units.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['to_unit_id'], ['units.id'], ondelete='RESTRICT'),
    )
    op.create_index('ix_ingredient_unit_conversions_institution_id', "ingredient_unit_conversions", ['institution_id'])
    op.create_index('ix_ingredient_unit_conversions_ingredient_id', "ingredient_unit_conversions", ['ingredient_id'])

    op.create_table(
        "hostel_members",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('hostel_id', sa.String(36), nullable=False),
        sa.Column('user_id', sa.String(128), nullable=True),
        sa.Column('full_name', sa.String(150), nullable=False),
        sa.Column('member_code', sa.String(60), nullable=False),
        sa.Column('member_type', sa.String(30), nullable=False),
        sa.Column('room_id', sa.String(36), nullable=True),
        sa.Column('seat_id', sa.String(36), nullable=True),
        sa.Column('joined_on', sa.Date(), nullable=False),
        sa.Column('left_on', sa.Date(), nullable=True),
        sa.Column('breakfast_enabled', sa.Boolean(), nullable=False),
        sa.Column('lunch_enabled', sa.Boolean(), nullable=False),
        sa.Column('dinner_enabled', sa.Boolean(), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('notes', sa.String(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['room_id'], ['hostel_rooms.id'], ondelete='SET NULL'),
        sa.UniqueConstraint('institution_id', 'member_code', name='uq_hostel_members_scope_code'),
        sa.CheckConstraint('left_on IS NULL OR left_on >= joined_on', name='ck_hostel_members_ck_hostel_members_dates'),
        sa.CheckConstraint("member_type IN ('STUDENT', 'STAFF', 'GUEST')", name='ck_hostel_members_ck_hostel_members_member_type'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['hostel_id'], ['hostels.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['seat_id'], ['hostel_seats.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
    )
    op.create_index('ix_hostel_members_institution_id', "hostel_members", ['institution_id'])
    op.create_index('ix_hostel_members_user_id', "hostel_members", ['user_id'])
    op.create_index('ix_hostel_members_scope_active', "hostel_members", ['institution_id', 'hostel_id', 'is_active'])
    op.create_index('ix_hostel_members_hostel_id', "hostel_members", ['hostel_id'])

    op.create_table(
        "daily_meal_counts",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('hostel_id', sa.String(36), nullable=False),
        sa.Column('count_date', sa.Date(), nullable=False),
        sa.Column('meal_type', sa.String(20), nullable=False),
        sa.Column('expected_count', sa.Integer(), nullable=False),
        sa.Column('confirmed_count', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('notes', sa.String(500), nullable=True),
        sa.Column('created_by', sa.String(128), nullable=True),
        sa.Column('updated_by', sa.String(128), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
        sa.CheckConstraint("meal_type IN ('BREAKFAST', 'LUNCH', 'DINNER')", name='ck_daily_meal_counts_ck_daily_meal_counts_meal_type'),
        sa.CheckConstraint('expected_count >= 0 AND (confirmed_count IS NULL OR confirmed_count >= 0)', name='ck_daily_meal_counts_ck_daily_meal_counts_non_negative'),
        sa.CheckConstraint("status IN ('DRAFT', 'CONFIRMED')", name='ck_daily_meal_counts_ck_daily_meal_counts_status'),
        sa.UniqueConstraint('institution_id', 'hostel_id', 'count_date', 'meal_type', name='uq_daily_meal_counts_scope_date_meal'),
        sa.ForeignKeyConstraint(['hostel_id'], ['hostels.id'], ondelete='RESTRICT'),
    )
    op.create_index('ix_daily_meal_counts_hostel_id', "daily_meal_counts", ['hostel_id'])
    op.create_index('ix_daily_meal_counts_institution_id', "daily_meal_counts", ['institution_id'])
    op.create_index('ix_daily_meal_counts_count_date', "daily_meal_counts", ['count_date'])

    op.create_table(
        "menus",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('hostel_id', sa.String(36), nullable=True),
        sa.Column('name', sa.String(150), nullable=False),
        sa.Column('day_of_week', sa.Integer(), nullable=False),
        sa.Column('meal_type', sa.String(20), nullable=False),
        sa.Column('notes', sa.String(500), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['hostel_id'], ['hostels.id'], ondelete='SET NULL'),
        sa.CheckConstraint("meal_type IN ('BREAKFAST', 'LUNCH', 'DINNER')", name='ck_menus_ck_menus_meal_type'),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
        sa.CheckConstraint('day_of_week >= 0 AND day_of_week <= 6', name='ck_menus_ck_menus_day_of_week'),
    )
    op.create_index('ix_menus_institution_id', "menus", ['institution_id'])
    op.create_index('ix_menus_hostel_id', "menus", ['hostel_id'])

    op.create_table(
        "recipes",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('name', sa.String(200), nullable=False),
        sa.Column('code', sa.String(50), nullable=False),
        sa.Column('description', sa.String(500), nullable=True),
        sa.Column('category', sa.String(30), nullable=False),
        sa.Column('base_servings', sa.Numeric(12, 4), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint('base_servings > 0', name='ck_recipes_ck_recipes_base_servings'),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('institution_id', 'code', name='uq_recipes_scope_code'),
    )
    op.create_index('ix_recipes_institution_id', "recipes", ['institution_id'])

    op.create_table(
        "recipe_versions",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('recipe_id', sa.String(36), nullable=False),
        sa.Column('version_no', sa.Integer(), nullable=False),
        sa.Column('effective_from', sa.Date(), nullable=False),
        sa.Column('effective_to', sa.Date(), nullable=True),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('notes', sa.String(500), nullable=True),
        sa.Column('created_by', sa.String(128), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint('effective_to IS NULL OR effective_to >= effective_from', name='ck_recipe_versions_ck_recipe_versions_dates'),
        sa.ForeignKeyConstraint(['recipe_id'], ['recipes.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('recipe_id', 'version_no', name='uq_recipe_versions_number'),
        sa.CheckConstraint("status IN ('DRAFT', 'PUBLISHED', 'RETIRED')", name='ck_recipe_versions_ck_recipe_versions_status'),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
    )
    op.create_index('ix_recipe_versions_recipe_id', "recipe_versions", ['recipe_id'])
    op.create_index('ix_recipe_versions_institution_id', "recipe_versions", ['institution_id'])

    op.create_table(
        "recipe_ingredients",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('recipe_version_id', sa.String(36), nullable=False),
        sa.Column('ingredient_id', sa.String(36), nullable=False),
        sa.Column('quantity', sa.Numeric(16, 4), nullable=False),
        sa.Column('unit_id', sa.String(36), nullable=False),
        sa.Column('preparation_notes', sa.String(300), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['ingredient_id'], ['ingredients.id'], ondelete='RESTRICT'),
        sa.CheckConstraint('quantity > 0', name='ck_recipe_ingredients_ck_recipe_ingredients_quantity'),
        sa.ForeignKeyConstraint(['unit_id'], ['units.id'], ondelete='RESTRICT'),
        sa.UniqueConstraint('recipe_version_id', 'ingredient_id', name='uq_recipe_ingredients_version_ingredient'),
        sa.ForeignKeyConstraint(['recipe_version_id'], ['recipe_versions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
    )
    op.create_index('ix_recipe_ingredients_institution_id', "recipe_ingredients", ['institution_id'])
    op.create_index('ix_recipe_ingredients_ingredient_id', "recipe_ingredients", ['ingredient_id'])
    op.create_index('ix_recipe_ingredients_recipe_version_id', "recipe_ingredients", ['recipe_version_id'])

    op.create_table(
        "menu_items",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('menu_id', sa.String(36), nullable=False),
        sa.Column('recipe_id', sa.String(36), nullable=False),
        sa.Column('display_order', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['menu_id'], ['menus.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['recipe_id'], ['recipes.id'], ondelete='RESTRICT'),
        sa.UniqueConstraint('menu_id', 'display_order', name='uq_menu_items_order'),
    )
    op.create_index('ix_menu_items_institution_id', "menu_items", ['institution_id'])
    op.create_index('ix_menu_items_menu_id', "menu_items", ['menu_id'])

    op.create_table(
        "meal_plans",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('hostel_id', sa.String(36), nullable=False),
        sa.Column('stock_location_id', sa.String(36), nullable=True),
        sa.Column('plan_date', sa.Date(), nullable=False),
        sa.Column('meal_type', sa.String(20), nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('expected_count', sa.Integer(), nullable=False),
        sa.Column('preparation_allowance_pct', sa.Numeric(6, 2), nullable=False),
        sa.Column('notes', sa.String(500), nullable=True),
        sa.Column('approved_by', sa.String(128), nullable=True),
        sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_by', sa.String(128), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('institution_id', 'hostel_id', 'plan_date', 'meal_type', name='uq_meal_plans_scope_date_meal'),
        sa.CheckConstraint("meal_type IN ('BREAKFAST', 'LUNCH', 'DINNER')", name='ck_meal_plans_ck_meal_plans_meal_type'),
        sa.CheckConstraint('expected_count >= 0 AND preparation_allowance_pct >= 0 AND preparation_allowance_pct <= 100', name='ck_meal_plans_ck_meal_plans_values'),
        sa.CheckConstraint("status IN ('DRAFT', 'APPROVED', 'LOCKED')", name='ck_meal_plans_ck_meal_plans_status'),
        sa.ForeignKeyConstraint(['hostel_id'], ['hostels.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['stock_location_id'], ['stock_locations.id'], ondelete='SET NULL'),
    )
    op.create_index('ix_meal_plans_hostel_id', "meal_plans", ['hostel_id'])
    op.create_index('ix_meal_plans_plan_date', "meal_plans", ['plan_date'])
    op.create_index('ix_meal_plans_institution_id', "meal_plans", ['institution_id'])

    op.create_table(
        "meal_plan_items",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('meal_plan_id', sa.String(36), nullable=False),
        sa.Column('recipe_id', sa.String(36), nullable=False),
        sa.Column('recipe_version_id', sa.String(36), nullable=False),
        sa.Column('servings_override', sa.Numeric(12, 4), nullable=True),
        sa.Column('display_order', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint('servings_override IS NULL OR servings_override > 0', name='ck_meal_plan_items_ck_meal_plan_items_servings'),
        sa.ForeignKeyConstraint(['meal_plan_id'], ['meal_plans.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['recipe_id'], ['recipes.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['recipe_version_id'], ['recipe_versions.id'], ondelete='RESTRICT'),
        sa.UniqueConstraint('meal_plan_id', 'display_order', name='uq_meal_plan_items_order'),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
    )
    op.create_index('ix_meal_plan_items_institution_id', "meal_plan_items", ['institution_id'])
    op.create_index('ix_meal_plan_items_meal_plan_id', "meal_plan_items", ['meal_plan_id'])

    op.create_table(
        "meal_plan_requirements",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('meal_plan_id', sa.String(36), nullable=False),
        sa.Column('ingredient_id', sa.String(36), nullable=False),
        sa.Column('unit_id', sa.String(36), nullable=False),
        sa.Column('required_qty', sa.Numeric(16, 4), nullable=False),
        sa.Column('available_qty', sa.Numeric(16, 4), nullable=False),
        sa.Column('shortage_qty', sa.Numeric(16, 4), nullable=False),
        sa.Column('calculation', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['meal_plan_id'], ['meal_plans.id'], ondelete='CASCADE'),
        sa.CheckConstraint('required_qty >= 0 AND available_qty >= 0 AND shortage_qty >= 0', name='ck_meal_plan_requirements_ck_meal_plan_requirements_non_negative'),
        sa.ForeignKeyConstraint(['unit_id'], ['units.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['ingredient_id'], ['ingredients.id'], ondelete='RESTRICT'),
        sa.UniqueConstraint('meal_plan_id', 'ingredient_id', name='uq_meal_plan_requirements_plan_ingredient'),
    )
    op.create_index('ix_meal_plan_requirements_institution_id', "meal_plan_requirements", ['institution_id'])
    op.create_index('ix_meal_plan_requirements_meal_plan_id', "meal_plan_requirements", ['meal_plan_id'])
    op.create_index('ix_meal_plan_requirements_ingredient_id', "meal_plan_requirements", ['ingredient_id'])

    op.create_table(
        "kitchen_stock_batches",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('stock_location_id', sa.String(36), nullable=False),
        sa.Column('ingredient_id', sa.String(36), nullable=False),
        sa.Column('batch_number', sa.String(60), nullable=False),
        sa.Column('manufacturing_date', sa.Date(), nullable=True),
        sa.Column('expiry_date', sa.Date(), nullable=True),
        sa.Column('is_active', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['stock_location_id'], ['stock_locations.id'], ondelete='RESTRICT'),
        sa.UniqueConstraint('institution_id', 'stock_location_id', 'ingredient_id', 'batch_number', name='uq_kitchen_stock_batches_scope_number'),
        sa.ForeignKeyConstraint(['ingredient_id'], ['ingredients.id'], ondelete='RESTRICT'),
    )
    op.create_index('ix_kitchen_stock_batches_ingredient_id', "kitchen_stock_batches", ['ingredient_id'])
    op.create_index('ix_kitchen_stock_batches_institution_id', "kitchen_stock_batches", ['institution_id'])
    op.create_index('ix_kitchen_stock_batches_stock_location_id', "kitchen_stock_batches", ['stock_location_id'])

    op.create_table(
        "kitchen_stock_balances",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('stock_location_id', sa.String(36), nullable=False),
        sa.Column('ingredient_id', sa.String(36), nullable=False),
        sa.Column('batch_id', sa.String(36), nullable=False),
        sa.Column('quantity', sa.Numeric(16, 4), nullable=False),
        sa.Column('average_cost', sa.Numeric(14, 4), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['batch_id'], ['kitchen_stock_batches.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['ingredient_id'], ['ingredients.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('institution_id', 'stock_location_id', 'ingredient_id', 'batch_id', name='uq_kitchen_stock_balances_scope_item_batch'),
        sa.CheckConstraint('quantity >= 0', name='ck_kitchen_stock_balances_ck_kitchen_stock_balances_quantity'),
        sa.ForeignKeyConstraint(['stock_location_id'], ['stock_locations.id'], ondelete='RESTRICT'),
    )
    op.create_index('ix_kitchen_stock_balances_institution_id', "kitchen_stock_balances", ['institution_id'])
    op.create_index('ix_kitchen_stock_balances_ingredient_id', "kitchen_stock_balances", ['ingredient_id'])
    op.create_index('ix_kitchen_stock_balances_stock_location_id', "kitchen_stock_balances", ['stock_location_id'])

    op.create_table(
        "kitchen_stock_ledger",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('stock_location_id', sa.String(36), nullable=False),
        sa.Column('ingredient_id', sa.String(36), nullable=False),
        sa.Column('batch_id', sa.String(36), nullable=False),
        sa.Column('movement_type', sa.String(30), nullable=False),
        sa.Column('reference_type', sa.String(40), nullable=False),
        sa.Column('reference_id', sa.String(36), nullable=False),
        sa.Column('quantity', sa.Numeric(16, 4), nullable=False),
        sa.Column('unit_cost', sa.Numeric(14, 4), nullable=False),
        sa.Column('balance_after', sa.Numeric(16, 4), nullable=False),
        sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('actor_id', sa.String(128), nullable=True),
        sa.Column('remarks', sa.String(500), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['batch_id'], ['kitchen_stock_batches.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['ingredient_id'], ['ingredients.id'], ondelete='RESTRICT'),
        sa.CheckConstraint('quantity <> 0', name='ck_kitchen_stock_ledger_ck_kitchen_stock_ledger_quantity'),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
        sa.CheckConstraint('balance_after >= 0', name='ck_kitchen_stock_ledger_ck_kitchen_stock_ledger_balance'),
        sa.ForeignKeyConstraint(['stock_location_id'], ['stock_locations.id'], ondelete='RESTRICT'),
    )
    op.create_index('ix_kitchen_stock_ledger_ingredient_id', "kitchen_stock_ledger", ['ingredient_id'])
    op.create_index('ix_kitchen_stock_ledger_stock_location_id', "kitchen_stock_ledger", ['stock_location_id'])
    op.create_index('ix_kitchen_stock_ledger_scope_item', "kitchen_stock_ledger", ['institution_id', 'stock_location_id', 'ingredient_id'])
    op.create_index('ix_kitchen_stock_ledger_occurred', "kitchen_stock_ledger", ['institution_id', 'occurred_at'])
    op.create_index('ix_kitchen_stock_ledger_institution_id', "kitchen_stock_ledger", ['institution_id'])

    op.create_table(
        "purchase_plans",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('hostel_id', sa.String(36), nullable=True),
        sa.Column('plan_date', sa.Date(), nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('notes', sa.String(500), nullable=True),
        sa.Column('requested_by', sa.String(128), nullable=True),
        sa.Column('approved_by', sa.String(128), nullable=True),
        sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
        sa.CheckConstraint("status IN ('DRAFT', 'SUBMITTED', 'APPROVED', 'REJECTED')", name='ck_purchase_plans_ck_purchase_plans_status'),
        sa.ForeignKeyConstraint(['hostel_id'], ['hostels.id'], ondelete='SET NULL'),
    )
    op.create_index('ix_purchase_plans_institution_id', "purchase_plans", ['institution_id'])
    op.create_index('ix_purchase_plans_hostel_id', "purchase_plans", ['hostel_id'])
    op.create_index('ix_purchase_plans_plan_date', "purchase_plans", ['plan_date'])

    op.create_table(
        "purchase_plan_items",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('purchase_plan_id', sa.String(36), nullable=False),
        sa.Column('ingredient_id', sa.String(36), nullable=False),
        sa.Column('unit_id', sa.String(36), nullable=False),
        sa.Column('requested_qty', sa.Numeric(16, 4), nullable=False),
        sa.Column('approved_qty', sa.Numeric(16, 4), nullable=True),
        sa.Column('estimated_unit_cost', sa.Numeric(14, 4), nullable=False),
        sa.Column('supplier_id', sa.String(36), nullable=True),
        sa.Column('notes', sa.String(300), nullable=True),
        sa.ForeignKeyConstraint(['unit_id'], ['units.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['supplier_id'], ['suppliers.id'], ondelete='SET NULL'),
        sa.CheckConstraint('requested_qty > 0', name='ck_purchase_plan_items_ck_purchase_plan_items_requested'),
        sa.ForeignKeyConstraint(['purchase_plan_id'], ['purchase_plans.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('purchase_plan_id', 'ingredient_id', name='uq_purchase_plan_items_plan_ingredient'),
        sa.CheckConstraint('approved_qty IS NULL OR approved_qty > 0', name='ck_purchase_plan_items_ck_purchase_plan_items_approved'),
        sa.ForeignKeyConstraint(['ingredient_id'], ['ingredients.id'], ondelete='RESTRICT'),
    )
    op.create_index('ix_purchase_plan_items_purchase_plan_id', "purchase_plan_items", ['purchase_plan_id'])
    op.create_index('ix_purchase_plan_items_institution_id', "purchase_plan_items", ['institution_id'])

    op.create_table(
        "purchase_receipts",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('stock_location_id', sa.String(36), nullable=False),
        sa.Column('supplier_id', sa.String(36), nullable=False),
        sa.Column('purchase_plan_id', sa.String(36), nullable=True),
        sa.Column('receipt_number', sa.String(50), nullable=False),
        sa.Column('receipt_date', sa.Date(), nullable=False),
        sa.Column('invoice_number', sa.String(60), nullable=True),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('notes', sa.String(500), nullable=True),
        sa.Column('created_by', sa.String(128), nullable=True),
        sa.Column('approved_by', sa.String(128), nullable=True),
        sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('institution_id', 'receipt_number', name='uq_purchase_receipts_scope_number'),
        sa.CheckConstraint("status IN ('DRAFT', 'APPROVED')", name='ck_purchase_receipts_ck_purchase_receipts_status'),
        sa.ForeignKeyConstraint(['supplier_id'], ['suppliers.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['purchase_plan_id'], ['purchase_plans.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['stock_location_id'], ['stock_locations.id'], ondelete='RESTRICT'),
    )
    op.create_index('ix_purchase_receipts_stock_location_id', "purchase_receipts", ['stock_location_id'])
    op.create_index('ix_purchase_receipts_institution_id', "purchase_receipts", ['institution_id'])
    op.create_index('ix_purchase_receipts_supplier_id', "purchase_receipts", ['supplier_id'])

    op.create_table(
        "purchase_receipt_items",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('purchase_receipt_id', sa.String(36), nullable=False),
        sa.Column('ingredient_id', sa.String(36), nullable=False),
        sa.Column('unit_id', sa.String(36), nullable=False),
        sa.Column('batch_number', sa.String(60), nullable=False),
        sa.Column('expiry_date', sa.Date(), nullable=True),
        sa.Column('quantity', sa.Numeric(16, 4), nullable=False),
        sa.Column('unit_cost', sa.Numeric(14, 4), nullable=False),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('purchase_receipt_id', 'ingredient_id', 'batch_number', name='uq_purchase_receipt_items_line'),
        sa.CheckConstraint('unit_cost >= 0', name='ck_purchase_receipt_items_ck_purchase_receipt_items_cost'),
        sa.ForeignKeyConstraint(['ingredient_id'], ['ingredients.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['unit_id'], ['units.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['purchase_receipt_id'], ['purchase_receipts.id'], ondelete='CASCADE'),
        sa.CheckConstraint('quantity > 0', name='ck_purchase_receipt_items_ck_purchase_receipt_items_quantity'),
    )
    op.create_index('ix_purchase_receipt_items_institution_id', "purchase_receipt_items", ['institution_id'])
    op.create_index('ix_purchase_receipt_items_purchase_receipt_id', "purchase_receipt_items", ['purchase_receipt_id'])

    op.create_table(
        "kitchen_issues",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('hostel_id', sa.String(36), nullable=True),
        sa.Column('issue_date', sa.Date(), nullable=False),
        sa.Column('from_location_id', sa.String(36), nullable=False),
        sa.Column('to_location_id', sa.String(36), nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('notes', sa.String(500), nullable=True),
        sa.Column('created_by', sa.String(128), nullable=True),
        sa.Column('posted_by', sa.String(128), nullable=True),
        sa.Column('posted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
        sa.CheckConstraint("status IN ('DRAFT', 'POSTED')", name='ck_kitchen_issues_ck_kitchen_issues_status'),
        sa.ForeignKeyConstraint(['from_location_id'], ['stock_locations.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['to_location_id'], ['stock_locations.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['hostel_id'], ['hostels.id'], ondelete='SET NULL'),
        sa.CheckConstraint('from_location_id <> to_location_id', name='ck_kitchen_issues_ck_kitchen_issues_locations'),
    )
    op.create_index('ix_kitchen_issues_hostel_id', "kitchen_issues", ['hostel_id'])
    op.create_index('ix_kitchen_issues_issue_date', "kitchen_issues", ['issue_date'])
    op.create_index('ix_kitchen_issues_institution_id', "kitchen_issues", ['institution_id'])

    op.create_table(
        "kitchen_issue_items",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('kitchen_issue_id', sa.String(36), nullable=False),
        sa.Column('ingredient_id', sa.String(36), nullable=False),
        sa.Column('batch_id', sa.String(36), nullable=True),
        sa.Column('unit_id', sa.String(36), nullable=False),
        sa.Column('quantity', sa.Numeric(16, 4), nullable=False),
        sa.Column('remarks', sa.String(300), nullable=True),
        sa.CheckConstraint('quantity > 0', name='ck_kitchen_issue_items_ck_kitchen_issue_items_quantity'),
        sa.ForeignKeyConstraint(['batch_id'], ['kitchen_stock_batches.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['unit_id'], ['units.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['kitchen_issue_id'], ['kitchen_issues.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['ingredient_id'], ['ingredients.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
    )
    op.create_index('ix_kitchen_issue_items_institution_id', "kitchen_issue_items", ['institution_id'])
    op.create_index('ix_kitchen_issue_items_kitchen_issue_id', "kitchen_issue_items", ['kitchen_issue_id'])

    op.create_table(
        "kitchen_consumption",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('hostel_id', sa.String(36), nullable=True),
        sa.Column('consumption_date', sa.Date(), nullable=False),
        sa.Column('meal_type', sa.String(20), nullable=False),
        sa.Column('stock_location_id', sa.String(36), nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('notes', sa.String(500), nullable=True),
        sa.Column('created_by', sa.String(128), nullable=True),
        sa.Column('posted_by', sa.String(128), nullable=True),
        sa.Column('posted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['stock_location_id'], ['stock_locations.id'], ondelete='RESTRICT'),
        sa.CheckConstraint("meal_type IN ('BREAKFAST', 'LUNCH', 'DINNER')", name='ck_kitchen_consumption_ck_kitchen_consumption_meal_type'),
        sa.ForeignKeyConstraint(['hostel_id'], ['hostels.id'], ondelete='SET NULL'),
        sa.CheckConstraint("status IN ('DRAFT', 'POSTED')", name='ck_kitchen_consumption_ck_kitchen_consumption_status'),
    )
    op.create_index('ix_kitchen_consumption_hostel_id', "kitchen_consumption", ['hostel_id'])
    op.create_index('ix_kitchen_consumption_consumption_date', "kitchen_consumption", ['consumption_date'])
    op.create_index('ix_kitchen_consumption_institution_id', "kitchen_consumption", ['institution_id'])

    op.create_table(
        "kitchen_consumption_items",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('kitchen_consumption_id', sa.String(36), nullable=False),
        sa.Column('ingredient_id', sa.String(36), nullable=False),
        sa.Column('batch_id', sa.String(36), nullable=True),
        sa.Column('unit_id', sa.String(36), nullable=False),
        sa.Column('quantity', sa.Numeric(16, 4), nullable=False),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['ingredient_id'], ['ingredients.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['unit_id'], ['units.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['batch_id'], ['kitchen_stock_batches.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['kitchen_consumption_id'], ['kitchen_consumption.id'], ondelete='CASCADE'),
        sa.CheckConstraint('quantity > 0', name='ck_kitchen_consumption_items_ck_kitchen_consumption_items_quantity'),
    )
    op.create_index('ix_kitchen_consumption_items_kitchen_consumption_id', "kitchen_consumption_items", ['kitchen_consumption_id'])
    op.create_index('ix_kitchen_consumption_items_institution_id', "kitchen_consumption_items", ['institution_id'])

    op.create_table(
        "kitchen_wastage",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('hostel_id', sa.String(36), nullable=True),
        sa.Column('wastage_date', sa.Date(), nullable=False),
        sa.Column('meal_type', sa.String(20), nullable=False),
        sa.Column('stock_location_id', sa.String(36), nullable=False),
        sa.Column('consumption_id', sa.String(36), nullable=True),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('reason', sa.String(100), nullable=False),
        sa.Column('notes', sa.String(500), nullable=True),
        sa.Column('created_by', sa.String(128), nullable=True),
        sa.Column('posted_by', sa.String(128), nullable=True),
        sa.Column('posted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('DRAFT', 'POSTED')", name='ck_kitchen_wastage_ck_kitchen_wastage_status'),
        sa.CheckConstraint("reason IN ('PREPARATION', 'SPOILAGE', 'LEFTOVER', 'DAMAGED', 'OTHER')", name='ck_kitchen_wastage_ck_kitchen_wastage_reason'),
        sa.ForeignKeyConstraint(['stock_location_id'], ['stock_locations.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['consumption_id'], ['kitchen_consumption.id'], ondelete='SET NULL'),
        sa.CheckConstraint("meal_type IN ('BREAKFAST', 'LUNCH', 'DINNER')", name='ck_kitchen_wastage_ck_kitchen_wastage_meal_type'),
        sa.ForeignKeyConstraint(['hostel_id'], ['hostels.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
    )
    op.create_index('ix_kitchen_wastage_wastage_date', "kitchen_wastage", ['wastage_date'])
    op.create_index('ix_kitchen_wastage_hostel_id', "kitchen_wastage", ['hostel_id'])
    op.create_index('ix_kitchen_wastage_institution_id', "kitchen_wastage", ['institution_id'])

    op.create_table(
        "kitchen_wastage_items",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('kitchen_wastage_id', sa.String(36), nullable=False),
        sa.Column('ingredient_id', sa.String(36), nullable=False),
        sa.Column('batch_id', sa.String(36), nullable=True),
        sa.Column('unit_id', sa.String(36), nullable=False),
        sa.Column('quantity', sa.Numeric(16, 4), nullable=False),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['ingredient_id'], ['ingredients.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['batch_id'], ['kitchen_stock_batches.id'], ondelete='SET NULL'),
        sa.CheckConstraint('quantity > 0', name='ck_kitchen_wastage_items_ck_kitchen_wastage_items_quantity'),
        sa.ForeignKeyConstraint(['unit_id'], ['units.id'], ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['kitchen_wastage_id'], ['kitchen_wastage.id'], ondelete='CASCADE'),
    )
    op.create_index('ix_kitchen_wastage_items_kitchen_wastage_id', "kitchen_wastage_items", ['kitchen_wastage_id'])
    op.create_index('ix_kitchen_wastage_items_institution_id', "kitchen_wastage_items", ['institution_id'])

    op.create_table(
        "kitchen_audit_events",
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('institution_id', sa.String(20), nullable=False),
        sa.Column('actor_id', sa.String(128), nullable=True),
        sa.Column('action', sa.String(80), nullable=False),
        sa.Column('entity_type', sa.String(60), nullable=False),
        sa.Column('entity_id', sa.String(36), nullable=False),
        sa.Column('before_data', sa.JSON(), nullable=True),
        sa.Column('after_data', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['institution_id'], ['institutions.id'], ondelete='CASCADE'),
    )
    op.create_index('ix_kitchen_audit_events_institution_id', "kitchen_audit_events", ['institution_id'])
    op.create_index('ix_kitchen_audit_events_entity', "kitchen_audit_events", ['institution_id', 'entity_type', 'entity_id'])


    # A kitchen needs at least one receiving location. Existing store-1/store-2
    # rows remain central stores; the kitchen location is additive.
    op.execute(
        sa.text(
            """
            INSERT INTO stock_locations
                (id, institution_id, name, code, description, location_type, is_active, created_at, updated_at)
            SELECT
                'kitchen-1', id, 'Hostel Kitchen', 'KITCHEN',
                'Primary hostel kitchen receiving and consumption location',
                'KITCHEN', true, now(), now()
            FROM institutions
            WHERE slug = 'mrcet'
            ON CONFLICT (institution_id, code) DO UPDATE
                SET location_type = 'KITCHEN', is_active = true, updated_at = now()
            """
        )
    )

    for table in _KITCHEN_TABLES:
        _enable_rls(table)


def downgrade() -> None:
    for table in reversed(_KITCHEN_TABLES):
        op.drop_table(table)

    op.execute(
        sa.text(
            "DELETE FROM stock_locations WHERE id = 'kitchen-1' "
            "AND institution_id IN (SELECT id FROM institutions WHERE slug = 'mrcet')"
        )
    )
