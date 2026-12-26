"""Hostel kitchen, food inventory and consumption domain.

Every table is tenant-owned. Operational rows additionally carry ``hostel_id``
and/or ``stock_location_id`` so the contextual access scope can be enforced in
the service layer, never from a request body.

Design invariants enforced by the service layer and database constraints:
  * recipe versions are immutable once published;
  * meal-plan requirements are snapshotted and never recomputed for an
    approved plan;
  * only an approved purchase receipt adds stock;
  * every stock mutation writes an append-only ledger row;
  * consumption and wastage never deduct the same quantity twice.
"""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return str(uuid.uuid4())


MEAL_TYPES = (
    "BREAKFAST",
    "MORNING_SNACK",
    "LUNCH",
    "EVENING_SNACK",
    "DINNER",
    "SPECIAL_SNACK",
)
SNACK_MEAL_TYPES = ("MORNING_SNACK", "EVENING_SNACK", "SPECIAL_SNACK")
MEAL_TYPE_CHECK = (
    "meal_type IN ('BREAKFAST', 'MORNING_SNACK', 'LUNCH', 'EVENING_SNACK', "
    "'DINNER', 'SPECIAL_SNACK')"
)


class MealSession(Base):
    """Tenant-configurable meal/session catalogue.

    Codes are stable identifiers used by historical rows; labels, ordering and
    active flags are administrator-configurable. Snack sessions allow several
    snack items in one session and are planned independently from main meals.
    """

    __tablename__ = "meal_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code: Mapped[str] = mapped_column(String(20), nullable=False)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_snack: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    allow_multiple_items: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "code", name="uq_meal_sessions_scope_code"),
        CheckConstraint(
            "code IN ('BREAKFAST', 'MORNING_SNACK', 'LUNCH', 'EVENING_SNACK', "
            "'DINNER', 'SPECIAL_SNACK')",
            name="ck_meal_sessions_code",
        ),
        CheckConstraint("sort_order >= 0", name="ck_meal_sessions_sort_order"),
    )


class IngredientCategory(Base):
    __tablename__ = "ingredient_categories"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    code: Mapped[str] = mapped_column(String(30), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "code", name="uq_ingredient_categories_scope_code"),
    )


class Ingredient(Base):
    __tablename__ = "ingredients"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("ingredient_categories.id", ondelete="SET NULL"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    base_unit_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("units.id", ondelete="RESTRICT"), nullable=False
    )
    purchase_unit_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("units.id", ondelete="SET NULL"), nullable=True
    )
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    minimum_stock: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False, default=Decimal("0"))
    reorder_level: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False, default=Decimal("0"))
    maximum_stock: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False, default=Decimal("0"))
    standard_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False, default=Decimal("0"))
    shelf_life_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "code", name="uq_ingredients_scope_code"),
        CheckConstraint(
            "minimum_stock >= 0 AND reorder_level >= 0 AND maximum_stock >= 0 AND standard_cost >= 0",
            name="ck_ingredients_non_negative",
        ),
    )


class IngredientUnitConversion(Base):
    """Ingredient-specific pack conversions (for example 1 bag = 50 kg)."""

    __tablename__ = "ingredient_unit_conversions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ingredient_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ingredients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    from_unit_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("units.id", ondelete="RESTRICT"), nullable=False
    )
    to_unit_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("units.id", ondelete="RESTRICT"), nullable=False
    )
    factor: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint(
            "institution_id", "ingredient_id", "from_unit_id", "to_unit_id",
            name="uq_ingredient_unit_conversions_scope",
        ),
        CheckConstraint("factor > 0", name="ck_ingredient_unit_conversions_factor"),
    )


class HostelMember(Base):
    """A person eating in the hostel kitchen, linked to a seat when available."""

    __tablename__ = "hostel_members"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    user_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    student_institution_id: Mapped[str | None] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    member_code: Mapped[str] = mapped_column(String(60), nullable=False)
    member_type: Mapped[str] = mapped_column(String(30), nullable=False, default="STUDENT")
    room_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("hostel_rooms.id", ondelete="SET NULL"), nullable=True
    )
    seat_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("hostel_seats.id", ondelete="SET NULL"), nullable=True
    )
    joined_on: Mapped[date] = mapped_column(Date, nullable=False)
    left_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    breakfast_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    morning_snack_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    lunch_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    evening_snack_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    dinner_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    special_snack_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "member_code", name="uq_hostel_members_scope_code"),
        CheckConstraint(
            "member_type IN ('STUDENT', 'STAFF', 'GUEST')",
            name="ck_hostel_members_member_type",
        ),
        CheckConstraint("left_on IS NULL OR left_on >= joined_on", name="ck_hostel_members_dates"),
        Index("ix_hostel_members_scope_active", "institution_id", "hostel_id", "is_active"),
    )


class DailyMealCount(Base):
    """Breakfast, lunch and dinner are stored as three independent rows."""

    __tablename__ = "daily_meal_counts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    count_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    meal_type: Mapped[str] = mapped_column(String(20), nullable=False)
    expected_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    confirmed_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint(
            "institution_id", "hostel_id", "count_date", "meal_type",
            name="uq_daily_meal_counts_scope_date_meal",
        ),
        CheckConstraint(MEAL_TYPE_CHECK, name="ck_daily_meal_counts_meal_type"),
        CheckConstraint(
            "status IN ('DRAFT', 'CONFIRMED')",
            name="ck_daily_meal_counts_status",
        ),
        CheckConstraint(
            "expected_count >= 0 AND (confirmed_count IS NULL OR confirmed_count >= 0)",
            name="ck_daily_meal_counts_non_negative",
        ),
    )


class Menu(Base):
    __tablename__ = "menus"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="SET NULL"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    day_of_week: Mapped[int] = mapped_column(Integer, nullable=False)
    meal_type: Mapped[str] = mapped_column(String(20), nullable=False)
    schedule_type: Mapped[str] = mapped_column(String(10), nullable=False, default="WEEKLY")
    menu_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        CheckConstraint("day_of_week >= 0 AND day_of_week <= 6", name="ck_menus_day_of_week"),
        CheckConstraint(MEAL_TYPE_CHECK, name="ck_menus_meal_type"),
        CheckConstraint("schedule_type IN ('WEEKLY', 'DATED')", name="ck_menus_schedule_type"),
    )


class MenuItem(Base):
    __tablename__ = "menu_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    menu_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("menus.id", ondelete="CASCADE"), nullable=False, index=True
    )
    recipe_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("recipes.id", ondelete="RESTRICT"), nullable=False
    )
    display_order: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    __table_args__ = (
        UniqueConstraint("menu_id", "display_order", name="uq_menu_items_order"),
    )


class Recipe(Base):
    __tablename__ = "recipes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    category: Mapped[str] = mapped_column(String(30), nullable=False, default="MAIN")
    instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    base_servings: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "code", name="uq_recipes_scope_code"),
        CheckConstraint("base_servings > 0", name="ck_recipes_base_servings"),
    )


class RecipeVersion(Base):
    __tablename__ = "recipe_versions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    recipe_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("recipes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    __table_args__ = (
        UniqueConstraint("recipe_id", "version_no", name="uq_recipe_versions_number"),
        CheckConstraint(
            "status IN ('DRAFT', 'PUBLISHED', 'RETIRED')",
            name="ck_recipe_versions_status",
        ),
        CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from",
            name="ck_recipe_versions_dates",
        ),
    )


class RecipeIngredient(Base):
    __tablename__ = "recipe_ingredients"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    recipe_version_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("recipe_versions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ingredient_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ingredients.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    quantity: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False)
    unit_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("units.id", ondelete="RESTRICT"), nullable=False
    )
    preparation_notes: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    __table_args__ = (
        UniqueConstraint("recipe_version_id", "ingredient_id", name="uq_recipe_ingredients_version_ingredient"),
        CheckConstraint("quantity > 0", name="ck_recipe_ingredients_quantity"),
    )


class MealPlan(Base):
    __tablename__ = "meal_plans"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    stock_location_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("stock_locations.id", ondelete="SET NULL"), nullable=True
    )
    plan_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    meal_type: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")
    expected_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    preparation_allowance_pct: Mapped[Decimal] = mapped_column(
        Numeric(6, 2), nullable=False, default=Decimal("5")
    )
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint(
            "institution_id", "hostel_id", "plan_date", "meal_type",
            name="uq_meal_plans_scope_date_meal",
        ),
        CheckConstraint(MEAL_TYPE_CHECK, name="ck_meal_plans_meal_type"),
        CheckConstraint(
            "status IN ('DRAFT', 'APPROVED', 'LOCKED')",
            name="ck_meal_plans_status",
        ),
        CheckConstraint(
            "expected_count >= 0 AND preparation_allowance_pct >= 0 AND preparation_allowance_pct <= 100",
            name="ck_meal_plans_values",
        ),
    )


class MealPlanItem(Base):
    __tablename__ = "meal_plan_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meal_plan_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("meal_plans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    recipe_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("recipes.id", ondelete="RESTRICT"), nullable=False
    )
    recipe_version_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("recipe_versions.id", ondelete="RESTRICT"), nullable=False
    )
    servings_override: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    display_order: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    __table_args__ = (
        UniqueConstraint("meal_plan_id", "display_order", name="uq_meal_plan_items_order"),
        CheckConstraint(
            "servings_override IS NULL OR servings_override > 0",
            name="ck_meal_plan_items_servings",
        ),
    )


class MealPlanRequirement(Base):
    """Frozen requirement snapshot for one ingredient in one meal plan."""

    __tablename__ = "meal_plan_requirements"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    meal_plan_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("meal_plans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ingredient_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ingredients.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    unit_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("units.id", ondelete="RESTRICT"), nullable=False
    )
    required_qty: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False)
    available_qty: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False)
    shortage_qty: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False)
    calculation: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    __table_args__ = (
        UniqueConstraint("meal_plan_id", "ingredient_id", name="uq_meal_plan_requirements_plan_ingredient"),
        CheckConstraint(
            "required_qty >= 0 AND available_qty >= 0 AND shortage_qty >= 0",
            name="ck_meal_plan_requirements_non_negative",
        ),
    )


class KitchenStockBatch(Base):
    __tablename__ = "kitchen_stock_batches"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stock_location_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    ingredient_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ingredients.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    batch_number: Mapped[str] = mapped_column(String(60), nullable=False)
    manufacturing_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint(
            "institution_id", "stock_location_id", "ingredient_id", "batch_number",
            name="uq_kitchen_stock_batches_scope_number",
        ),
    )


class KitchenStockBalance(Base):
    __tablename__ = "kitchen_stock_balances"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stock_location_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    ingredient_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ingredients.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    batch_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("kitchen_stock_batches.id", ondelete="RESTRICT"), nullable=False
    )
    quantity: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False, default=Decimal("0"))
    average_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False, default=Decimal("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint(
            "institution_id", "stock_location_id", "ingredient_id", "batch_id",
            name="uq_kitchen_stock_balances_scope_item_batch",
        ),
        CheckConstraint("quantity >= 0", name="ck_kitchen_stock_balances_quantity"),
    )


class KitchenStockLedger(Base):
    """Append-only movement ledger. One row per location/batch movement."""

    __tablename__ = "kitchen_stock_ledger"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stock_location_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    ingredient_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ingredients.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    batch_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("kitchen_stock_batches.id", ondelete="RESTRICT"), nullable=False
    )
    movement_type: Mapped[str] = mapped_column(String(30), nullable=False)
    reference_type: Mapped[str] = mapped_column(String(40), nullable=False)
    reference_id: Mapped[str] = mapped_column(String(36), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False, default=Decimal("0"))
    balance_after: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    remarks: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    __table_args__ = (
        Index(
            "ix_kitchen_stock_ledger_scope_item",
            "institution_id", "stock_location_id", "ingredient_id",
        ),
        Index("ix_kitchen_stock_ledger_occurred", "institution_id", "occurred_at"),
        CheckConstraint("quantity <> 0", name="ck_kitchen_stock_ledger_quantity"),
        CheckConstraint("balance_after >= 0", name="ck_kitchen_stock_ledger_balance"),
    )


class PurchasePlan(Base):
    __tablename__ = "purchase_plans"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="SET NULL"), nullable=True, index=True
    )
    plan_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    requested_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('DRAFT', 'SUBMITTED', 'APPROVED', 'REJECTED')",
            name="ck_purchase_plans_status",
        ),
    )


class PurchasePlanItem(Base):
    __tablename__ = "purchase_plan_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    purchase_plan_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("purchase_plans.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ingredient_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ingredients.id", ondelete="RESTRICT"), nullable=False
    )
    unit_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("units.id", ondelete="RESTRICT"), nullable=False
    )
    requested_qty: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False)
    approved_qty: Mapped[Decimal | None] = mapped_column(Numeric(16, 4), nullable=True)
    estimated_unit_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False, default=Decimal("0"))
    supplier_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True
    )
    notes: Mapped[str | None] = mapped_column(String(300), nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "purchase_plan_id", "ingredient_id", name="uq_purchase_plan_items_plan_ingredient"
        ),
        CheckConstraint("requested_qty > 0", name="ck_purchase_plan_items_requested"),
        CheckConstraint(
            "approved_qty IS NULL OR approved_qty > 0",
            name="ck_purchase_plan_items_approved",
        ),
    )


class PurchaseReceipt(Base):
    __tablename__ = "purchase_receipts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    stock_location_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    supplier_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    purchase_plan_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("purchase_plans.id", ondelete="SET NULL"), nullable=True
    )
    receipt_number: Mapped[str] = mapped_column(String(50), nullable=False)
    receipt_date: Mapped[date] = mapped_column(Date, nullable=False)
    invoice_number: Mapped[str | None] = mapped_column(String(60), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        UniqueConstraint("institution_id", "receipt_number", name="uq_purchase_receipts_scope_number"),
        CheckConstraint(
            "status IN ('DRAFT', 'APPROVED')",
            name="ck_purchase_receipts_status",
        ),
    )


class PurchaseReceiptItem(Base):
    __tablename__ = "purchase_receipt_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    purchase_receipt_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("purchase_receipts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ingredient_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ingredients.id", ondelete="RESTRICT"), nullable=False
    )
    unit_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("units.id", ondelete="RESTRICT"), nullable=False
    )
    batch_number: Mapped[str] = mapped_column(String(60), nullable=False, default="DEFAULT")
    expiry_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False)
    unit_cost: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "purchase_receipt_id", "ingredient_id", "batch_number",
            name="uq_purchase_receipt_items_line",
        ),
        CheckConstraint("quantity > 0", name="ck_purchase_receipt_items_quantity"),
        CheckConstraint("unit_cost >= 0", name="ck_purchase_receipt_items_cost"),
    )


class KitchenIssue(Base):
    __tablename__ = "kitchen_issues"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="SET NULL"), nullable=True, index=True
    )
    issue_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    meal_type: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    from_location_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False
    )
    to_location_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    posted_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        CheckConstraint("status IN ('DRAFT', 'POSTED')", name="ck_kitchen_issues_status"),
        CheckConstraint("from_location_id <> to_location_id", name="ck_kitchen_issues_locations"),
        CheckConstraint(
            "meal_type IS NULL OR " + MEAL_TYPE_CHECK,
            name="ck_kitchen_issues_meal_type",
        ),
    )


class KitchenIssueItem(Base):
    __tablename__ = "kitchen_issue_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kitchen_issue_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("kitchen_issues.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ingredient_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ingredients.id", ondelete="RESTRICT"), nullable=False
    )
    batch_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("kitchen_stock_batches.id", ondelete="SET NULL"), nullable=True
    )
    unit_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("units.id", ondelete="RESTRICT"), nullable=False
    )
    quantity: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False)
    remarks: Mapped[str | None] = mapped_column(String(300), nullable=True)

    __table_args__ = (CheckConstraint("quantity > 0", name="ck_kitchen_issue_items_quantity"),)


class KitchenConsumption(Base):
    __tablename__ = "kitchen_consumption"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="SET NULL"), nullable=True, index=True
    )
    consumption_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    meal_type: Mapped[str] = mapped_column(String(20), nullable=False)
    stock_location_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    posted_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        CheckConstraint(MEAL_TYPE_CHECK, name="ck_kitchen_consumption_meal_type"),
        CheckConstraint("status IN ('DRAFT', 'POSTED')", name="ck_kitchen_consumption_status"),
    )


class KitchenConsumptionItem(Base):
    __tablename__ = "kitchen_consumption_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kitchen_consumption_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("kitchen_consumption.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ingredient_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ingredients.id", ondelete="RESTRICT"), nullable=False
    )
    batch_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("kitchen_stock_batches.id", ondelete="SET NULL"), nullable=True
    )
    unit_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("units.id", ondelete="RESTRICT"), nullable=False
    )
    quantity: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False)

    __table_args__ = (CheckConstraint("quantity > 0", name="ck_kitchen_consumption_items_quantity"),)


class KitchenWastage(Base):
    __tablename__ = "kitchen_wastage"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    hostel_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("hostels.id", ondelete="SET NULL"), nullable=True, index=True
    )
    wastage_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    meal_type: Mapped[str] = mapped_column(String(20), nullable=False)
    stock_location_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("stock_locations.id", ondelete="RESTRICT"), nullable=False
    )
    consumption_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("kitchen_consumption.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")
    reason: Mapped[str] = mapped_column(String(100), nullable=False, default="PREPARATION")
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    posted_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    __table_args__ = (
        CheckConstraint(MEAL_TYPE_CHECK, name="ck_kitchen_wastage_meal_type"),
        CheckConstraint("status IN ('DRAFT', 'POSTED')", name="ck_kitchen_wastage_status"),
        CheckConstraint(
            "reason IN ('PREPARATION', 'SPOILAGE', 'LEFTOVER', 'DAMAGED', 'OTHER')",
            name="ck_kitchen_wastage_reason",
        ),
    )


class KitchenWastageItem(Base):
    __tablename__ = "kitchen_wastage_items"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kitchen_wastage_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("kitchen_wastage.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ingredient_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("ingredients.id", ondelete="RESTRICT"), nullable=False
    )
    batch_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("kitchen_stock_batches.id", ondelete="SET NULL"), nullable=True
    )
    unit_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("units.id", ondelete="RESTRICT"), nullable=False
    )
    quantity: Mapped[Decimal] = mapped_column(Numeric(16, 4), nullable=False)

    __table_args__ = (CheckConstraint("quantity > 0", name="ck_kitchen_wastage_items_quantity"),)


class KitchenAuditEvent(Base):
    __tablename__ = "kitchen_audit_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_id)
    institution_id: Mapped[str] = mapped_column(
        String(20), ForeignKey("institutions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(60), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(36), nullable=False)
    before_data: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    after_data: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    __table_args__ = (
        Index("ix_kitchen_audit_events_entity", "institution_id", "entity_type", "entity_id"),
    )
