from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


MEAL_TYPE_PATTERN = (
    r"^(BREAKFAST|MORNING_SNACK|LUNCH|EVENING_SNACK|DINNER|SPECIAL_SNACK)$"
)
SNACK_SESSION_PATTERN = r"^(MORNING_SNACK|EVENING_SNACK|SPECIAL_SNACK)$"


class KitchenPayload(BaseModel):
    model_config = ConfigDict(extra="ignore")


class MealSessionIn(KitchenPayload):
    code: str = Field(pattern=MEAL_TYPE_PATTERN)
    label: str = Field(min_length=1, max_length=80)
    sort_order: int = Field(0, ge=0)
    is_snack: bool = False
    allow_multiple_items: bool = False
    is_active: bool = True


class MealSessionUpdateIn(KitchenPayload):
    label: str | None = Field(None, min_length=1, max_length=80)
    sort_order: int | None = Field(None, ge=0)
    is_snack: bool | None = None
    allow_multiple_items: bool | None = None
    is_active: bool | None = None


class DayPlanIn(KitchenPayload):
    plan_date: date
    hostel_id: str | None = None
    stock_location_id: str | None = None
    sessions: list[str] = Field(default_factory=list)
    expected_counts: dict[str, int] = Field(default_factory=dict)
    apply_menus: bool = True
    generate_requirements: bool = True


class SnackReportIn(KitchenPayload):
    pass


class UnitIn(KitchenPayload):
    name: str = Field(min_length=1, max_length=100)
    code: str = Field(min_length=1, max_length=20)
    is_active: bool = True


class UnitConversionIn(KitchenPayload):
    from_unit_id: str
    to_unit_id: str
    factor: Decimal = Field(gt=0)


class SupplierIn(KitchenPayload):
    name: str = Field(min_length=1, max_length=150)
    code: str = Field(min_length=1, max_length=30)
    contact_person: str | None = Field(None, max_length=150)
    phone: str | None = Field(None, max_length=30)
    email: str | None = Field(None, max_length=255)
    address: str | None = Field(None, max_length=500)
    is_active: bool = True


class StockLocationIn(KitchenPayload):
    name: str = Field(min_length=1, max_length=150)
    code: str = Field(min_length=1, max_length=30)
    description: str | None = Field(None, max_length=500)
    location_type: str = Field("KITCHEN", pattern="^(STORE|KITCHEN)$")
    is_active: bool = True


class IngredientCategoryIn(KitchenPayload):
    name: str = Field(min_length=1, max_length=150)
    code: str = Field(min_length=1, max_length=30)
    description: str | None = Field(None, max_length=500)
    is_active: bool = True


class IngredientIn(KitchenPayload):
    name: str = Field(min_length=1, max_length=200)
    code: str = Field(min_length=1, max_length=50)
    category_id: str | None = None
    base_unit_id: str
    purchase_unit_id: str | None = None
    description: str | None = Field(None, max_length=500)
    minimum_stock: Decimal = Field(Decimal("0"), ge=0)
    reorder_level: Decimal = Field(Decimal("0"), ge=0)
    maximum_stock: Decimal = Field(Decimal("0"), ge=0)
    standard_cost: Decimal = Field(Decimal("0"), ge=0)
    shelf_life_days: int | None = Field(None, ge=0)
    is_active: bool = True


class IngredientConversionIn(KitchenPayload):
    ingredient_id: str
    from_unit_id: str
    to_unit_id: str
    factor: Decimal = Field(gt=0)


class MemberIn(KitchenPayload):
    hostel_id: str | None = None
    user_id: str | None = None
    full_name: str = Field(min_length=1, max_length=150)
    member_code: str = Field(min_length=1, max_length=60)
    member_type: str = Field("STUDENT", pattern="^(STUDENT|STAFF|GUEST)$")
    room_id: str | None = None
    seat_id: str | None = None
    joined_on: date
    left_on: date | None = None
    breakfast_enabled: bool = True
    morning_snack_enabled: bool = True
    lunch_enabled: bool = True
    evening_snack_enabled: bool = True
    dinner_enabled: bool = True
    special_snack_enabled: bool = True
    is_active: bool = True
    notes: str | None = None


class MealCountIn(KitchenPayload):
    hostel_id: str | None = None
    count_date: date
    meal_type: str = Field(pattern=MEAL_TYPE_PATTERN)
    expected_count: int = Field(ge=0)
    confirmed_count: int | None = Field(None, ge=0)
    status: str = Field("DRAFT", pattern="^(DRAFT|CONFIRMED)$")
    notes: str | None = Field(None, max_length=500)


class MealCountGenerateIn(KitchenPayload):
    hostel_id: str | None = None
    count_date: date


class MenuIn(KitchenPayload):
    hostel_id: str | None = None
    name: str = Field(min_length=1, max_length=150)
    day_of_week: int = Field(0, ge=0, le=6)
    meal_type: str = Field(pattern=MEAL_TYPE_PATTERN)
    schedule_type: str = Field("WEEKLY", pattern="^(WEEKLY|DATED)$")
    menu_date: date | None = None
    notes: str | None = Field(None, max_length=500)
    is_active: bool = True


class MenuItemIn(KitchenPayload):
    recipe_id: str
    display_order: int = Field(1, ge=1)


class RecipeIngredientIn(KitchenPayload):
    ingredient_id: str
    quantity: Decimal = Field(gt=0)
    unit_id: str
    preparation_notes: str | None = Field(None, max_length=300)


class RecipeIn(KitchenPayload):
    name: str = Field(min_length=1, max_length=200)
    code: str = Field(min_length=1, max_length=50)
    description: str | None = Field(None, max_length=500)
    category: str = Field("MAIN", max_length=30)
    instructions: str | None = None
    base_servings: Decimal = Field(gt=0)
    is_active: bool = True
    effective_from: date | None = None
    ingredients: list[RecipeIngredientIn] = Field(default_factory=list)


class RecipeVersionIn(KitchenPayload):
    effective_from: date | None = None
    notes: str | None = Field(None, max_length=500)
    publish: bool = False
    ingredients: list[RecipeIngredientIn] = Field(default_factory=list)


class PlanItemIn(KitchenPayload):
    recipe_id: str
    recipe_version_id: str | None = None
    servings_override: Decimal | None = Field(None, gt=0)
    display_order: int = Field(1, ge=1)


class MealPlanIn(KitchenPayload):
    hostel_id: str | None = None
    stock_location_id: str | None = None
    plan_date: date
    meal_type: str = Field(pattern=MEAL_TYPE_PATTERN)
    expected_count: int | None = Field(None, ge=0)
    preparation_allowance_pct: Decimal = Field(Decimal("5"), ge=0, le=100)
    notes: str | None = Field(None, max_length=500)
    items: list[PlanItemIn] = Field(default_factory=list)


class MealPlanUpdateIn(KitchenPayload):
    expected_count: int | None = Field(None, ge=0)
    preparation_allowance_pct: Decimal | None = Field(None, ge=0, le=100)
    stock_location_id: str | None = None
    notes: str | None = Field(None, max_length=500)
    items: list[PlanItemIn] | None = None


class RecipeUpdateIn(KitchenPayload):
    name: str | None = Field(None, min_length=1, max_length=200)
    code: str | None = Field(None, min_length=1, max_length=50)
    description: str | None = Field(None, max_length=500)
    category: str | None = Field(None, max_length=30)
    instructions: str | None = None
    base_servings: Decimal | None = Field(None, gt=0)
    is_active: bool | None = None


class PlanGenerateIn(KitchenPayload):
    pass


class PurchasePlanItemIn(KitchenPayload):
    ingredient_id: str
    unit_id: str
    requested_qty: Decimal = Field(gt=0)
    estimated_unit_cost: Decimal = Field(Decimal("0"), ge=0)
    supplier_id: str | None = None
    notes: str | None = Field(None, max_length=300)


class PurchasePlanIn(KitchenPayload):
    hostel_id: str | None = None
    plan_date: date
    notes: str | None = Field(None, max_length=500)
    items: list[PurchasePlanItemIn] = Field(default_factory=list)


class PurchaseFromShortageIn(KitchenPayload):
    meal_plan_id: str | None = None
    plan_date: date | None = None
    hostel_id: str | None = None


class PurchaseApprovalIn(KitchenPayload):
    approved_items: list[dict] = Field(default_factory=list)
    notes: str | None = Field(None, max_length=500)


class ReceiptItemIn(KitchenPayload):
    ingredient_id: str
    unit_id: str
    batch_number: str = Field("DEFAULT", min_length=1, max_length=60)
    expiry_date: date | None = None
    quantity: Decimal = Field(gt=0)
    unit_cost: Decimal = Field(Decimal("0"), ge=0)


class ReceiptIn(KitchenPayload):
    stock_location_id: str | None = None
    supplier_id: str
    purchase_plan_id: str | None = None
    receipt_number: str | None = Field(None, max_length=50)
    receipt_date: date
    invoice_number: str | None = Field(None, max_length=60)
    notes: str | None = Field(None, max_length=500)
    items: list[ReceiptItemIn] = Field(min_length=1)


class IssueItemIn(KitchenPayload):
    ingredient_id: str
    batch_id: str | None = None
    unit_id: str
    quantity: Decimal = Field(gt=0)
    remarks: str | None = Field(None, max_length=300)


class IssueIn(KitchenPayload):
    hostel_id: str | None = None
    issue_date: date
    meal_type: str | None = Field(None, pattern=MEAL_TYPE_PATTERN)
    from_location_id: str
    to_location_id: str
    notes: str | None = Field(None, max_length=500)
    items: list[IssueItemIn] = Field(min_length=1)


class ConsumptionItemIn(KitchenPayload):
    ingredient_id: str
    batch_id: str | None = None
    unit_id: str
    quantity: Decimal = Field(gt=0)


class ConsumptionIn(KitchenPayload):
    hostel_id: str | None = None
    consumption_date: date
    meal_type: str = Field(pattern=MEAL_TYPE_PATTERN)
    stock_location_id: str | None = None
    notes: str | None = Field(None, max_length=500)
    items: list[ConsumptionItemIn] = Field(min_length=1)


class WastageItemIn(KitchenPayload):
    ingredient_id: str
    batch_id: str | None = None
    unit_id: str
    quantity: Decimal = Field(gt=0)


class WastageIn(KitchenPayload):
    hostel_id: str | None = None
    wastage_date: date
    meal_type: str = Field(pattern=MEAL_TYPE_PATTERN)
    stock_location_id: str | None = None
    consumption_id: str | None = None
    reason: str = Field("PREPARATION", pattern="^(PREPARATION|SPOILAGE|LEFTOVER|DAMAGED|OTHER)$")
    notes: str | None = Field(None, max_length=500)
    items: list[WastageItemIn] = Field(min_length=1)


class ApprovalIn(KitchenPayload):
    notes: str | None = Field(None, max_length=500)
