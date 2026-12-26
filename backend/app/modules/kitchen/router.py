"""Hostel kitchen API — /api/v1/kitchen/*.

Every route is capability-gated. Contextual scope (hostel and/or stock
location) travels from the signed-in assignment into the service, so a request
body can never widen what a person may see or post.
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.tenancy.capabilities import Capability
from app.modules.access.dependencies import ContextualAccess, require_capability
from app.modules.kitchen import schemas
from app.modules.kitchen.service import KitchenService

router = APIRouter(prefix="/api/v1/kitchen", tags=["Hostel: Kitchen"])

_ERROR_STATUS: dict[str, int] = {
    "HOSTEL_SCOPE_DENIED": status.HTTP_403_FORBIDDEN,
    "LOCATION_SCOPE_DENIED": status.HTTP_403_FORBIDDEN,
    "HOSTEL_REQUIRED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "LOCATION_REQUIRED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "MEAL_SESSION_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "INVALID_DATE_RANGE": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "EXPECTED_COUNT_REQUIRED": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "PLAN_HAS_NO_ITEMS": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "MENU_EMPTY": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "RECEIPT_HAS_NO_ITEMS": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "ISSUE_HAS_NO_ITEMS": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "CONSUMPTION_HAS_NO_ITEMS": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "WASTAGE_HAS_NO_ITEMS": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "NO_SHORTAGES": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "SAME_LOCATION": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "UNIT_CONVERSION_NOT_FOUND": status.HTTP_422_UNPROCESSABLE_ENTITY,
    "PLAN_LOCKED": status.HTTP_409_CONFLICT,
    "PLAN_ALREADY_APPROVED": status.HTTP_409_CONFLICT,
    "PLAN_NOT_APPROVED": status.HTTP_409_CONFLICT,
    "RECEIPT_ALREADY_APPROVED": status.HTTP_409_CONFLICT,
    "ISSUE_ALREADY_POSTED": status.HTTP_409_CONFLICT,
    "CONSUMPTION_ALREADY_POSTED": status.HTTP_409_CONFLICT,
    "WASTAGE_ALREADY_POSTED": status.HTTP_409_CONFLICT,
    "LINKED_WASTAGE_ALREADY_POSTED": status.HTTP_409_CONFLICT,
    "VERSION_NOT_DRAFT": status.HTTP_409_CONFLICT,
    "PURCHASE_PLAN_LOCKED": status.HTTP_409_CONFLICT,
    "INSUFFICIENT_STOCK": status.HTTP_409_CONFLICT,
    "MASTER_IN_USE": status.HTTP_409_CONFLICT,
    "UNIT_CODE_EXISTS": status.HTTP_409_CONFLICT,
    "CONVERSION_EXISTS": status.HTTP_409_CONFLICT,
    "SUPPLIER_CODE_EXISTS": status.HTTP_409_CONFLICT,
    "LOCATION_CODE_EXISTS": status.HTTP_409_CONFLICT,
    "CATEGORY_CODE_EXISTS": status.HTTP_409_CONFLICT,
    "INGREDIENT_CODE_EXISTS": status.HTTP_409_CONFLICT,
    "MEMBER_CODE_EXISTS": status.HTTP_409_CONFLICT,
    "RECIPE_CODE_EXISTS": status.HTTP_409_CONFLICT,
    "MENU_ORDER_EXISTS": status.HTTP_409_CONFLICT,
    "RECEIPT_NUMBER_EXISTS": status.HTTP_409_CONFLICT,
}


def _fail(error: ValueError) -> None:
    code = str(error)
    raise HTTPException(
        status_code=_ERROR_STATUS.get(code, status.HTTP_400_BAD_REQUEST),
        detail={"error_code": code},
    )


def _tenant(access: ContextualAccess) -> str:
    return access.tenant_id


# ── Lookups and masters ────────────────────────────────────────────────────


@router.get("/lookups/hostels")
async def list_hostels(
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    return await KitchenService.list_hostel_options(_tenant(access), access.hostel_id)


@router.get("/lookups/rooms")
async def list_rooms(
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    try:
        return await KitchenService.list_room_options(
            _tenant(access), access.hostel_id, hostel_id
        )
    except ValueError as exc:
        _fail(exc)


@router.get("/masters/locations")
async def list_locations(
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    return await KitchenService.list_locations(_tenant(access), access.stock_location_id)


@router.post("/masters/locations", status_code=status.HTTP_201_CREATED)
async def create_location(
    body: schemas.StockLocationIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_INGREDIENT_MANAGE)),
):
    try:
        return await KitchenService.create_location(_tenant(access), body.model_dump())
    except ValueError as exc:
        _fail(exc)


@router.put("/masters/locations/{location_id}")
async def update_location(
    location_id: str,
    body: schemas.StockLocationIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_INGREDIENT_MANAGE)),
):
    try:
        return await KitchenService.update_location(
            _tenant(access), location_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.get("/masters/units")
async def list_units(
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    return await KitchenService.list_units(_tenant(access))


@router.post("/masters/units", status_code=status.HTTP_201_CREATED)
async def create_unit(
    body: schemas.UnitIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_INGREDIENT_MANAGE)),
):
    try:
        return await KitchenService.create_unit(_tenant(access), body.model_dump())
    except ValueError as exc:
        _fail(exc)


@router.put("/masters/units/{unit_id}")
async def update_unit(
    unit_id: str,
    body: schemas.UnitIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_INGREDIENT_MANAGE)),
):
    try:
        return await KitchenService.update_unit(_tenant(access), unit_id, body.model_dump())
    except ValueError as exc:
        _fail(exc)


@router.delete("/masters/units/{unit_id}")
async def delete_unit(
    unit_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_INGREDIENT_MANAGE)),
):
    try:
        await KitchenService.delete_unit(_tenant(access), unit_id)
    except ValueError as exc:
        _fail(exc)
    return {"success": True}


@router.get("/masters/conversions")
async def list_conversions(
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    return await KitchenService.list_conversions(_tenant(access))


@router.post("/masters/conversions", status_code=status.HTTP_201_CREATED)
async def create_conversion(
    body: schemas.UnitConversionIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_INGREDIENT_MANAGE)),
):
    try:
        return await KitchenService.create_conversion(_tenant(access), body.model_dump())
    except ValueError as exc:
        _fail(exc)


@router.delete("/masters/conversions/{conversion_id}")
async def delete_conversion(
    conversion_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_INGREDIENT_MANAGE)),
):
    try:
        await KitchenService.delete_conversion(_tenant(access), conversion_id)
    except ValueError as exc:
        _fail(exc)
    return {"success": True}


@router.get("/masters/suppliers")
async def list_suppliers(
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    return await KitchenService.list_suppliers(_tenant(access))


@router.post("/masters/suppliers", status_code=status.HTTP_201_CREATED)
async def create_supplier(
    body: schemas.SupplierIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_INGREDIENT_MANAGE)),
):
    try:
        return await KitchenService.create_supplier(_tenant(access), body.model_dump())
    except ValueError as exc:
        _fail(exc)


@router.put("/masters/suppliers/{supplier_id}")
async def update_supplier(
    supplier_id: str,
    body: schemas.SupplierIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_INGREDIENT_MANAGE)),
):
    try:
        return await KitchenService.update_supplier(
            _tenant(access), supplier_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.delete("/masters/suppliers/{supplier_id}")
async def delete_supplier(
    supplier_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_INGREDIENT_MANAGE)),
):
    try:
        await KitchenService.delete_supplier(_tenant(access), supplier_id)
    except ValueError as exc:
        _fail(exc)
    return {"success": True}


@router.get("/masters/ingredient-categories")
async def list_ingredient_categories(
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    return await KitchenService.list_ingredient_categories(_tenant(access))


@router.post(
    "/masters/ingredient-categories", status_code=status.HTTP_201_CREATED
)
async def create_ingredient_category(
    body: schemas.IngredientCategoryIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_INGREDIENT_MANAGE)),
):
    try:
        return await KitchenService.create_ingredient_category(
            _tenant(access), body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.put("/masters/ingredient-categories/{category_id}")
async def update_ingredient_category(
    category_id: str,
    body: schemas.IngredientCategoryIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_INGREDIENT_MANAGE)),
):
    try:
        return await KitchenService.update_ingredient_category(
            _tenant(access), category_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.delete("/masters/ingredient-categories/{category_id}")
async def delete_ingredient_category(
    category_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_INGREDIENT_MANAGE)),
):
    try:
        await KitchenService.delete_ingredient_category(_tenant(access), category_id)
    except ValueError as exc:
        _fail(exc)
    return {"success": True}


@router.get("/masters/ingredients")
async def list_ingredients(
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    return await KitchenService.list_ingredients(_tenant(access))


@router.post("/masters/ingredients", status_code=status.HTTP_201_CREATED)
async def create_ingredient(
    body: schemas.IngredientIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_INGREDIENT_MANAGE)),
):
    try:
        return await KitchenService.create_ingredient(_tenant(access), body.model_dump())
    except ValueError as exc:
        _fail(exc)


@router.put("/masters/ingredients/{ingredient_id}")
async def update_ingredient(
    ingredient_id: str,
    body: schemas.IngredientIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_INGREDIENT_MANAGE)),
):
    try:
        return await KitchenService.update_ingredient(
            _tenant(access), ingredient_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.delete("/masters/ingredients/{ingredient_id}")
async def delete_ingredient(
    ingredient_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_INGREDIENT_MANAGE)),
):
    try:
        await KitchenService.delete_ingredient(_tenant(access), ingredient_id)
    except ValueError as exc:
        _fail(exc)
    return {"success": True}


@router.get("/masters/ingredient-conversions")
async def list_ingredient_conversions(
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    return await KitchenService.list_ingredient_conversions(_tenant(access))


@router.post(
    "/masters/ingredient-conversions", status_code=status.HTTP_201_CREATED
)
async def create_ingredient_conversion(
    body: schemas.IngredientConversionIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_INGREDIENT_MANAGE)),
):
    try:
        return await KitchenService.create_ingredient_conversion(
            _tenant(access), body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.delete("/masters/ingredient-conversions/{conversion_id}")
async def delete_ingredient_conversion(
    conversion_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_INGREDIENT_MANAGE)),
):
    try:
        await KitchenService.delete_ingredient_conversion(
            _tenant(access), conversion_id
        )
    except ValueError as exc:
        _fail(exc)
    return {"success": True}


# ── Members and daily meal counts ──────────────────────────────────────────


@router.get("/members")
async def list_members(
    hostel_id: str | None = None,
    search: str | None = None,
    active_only: bool = True,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    try:
        return await KitchenService.list_members(
            _tenant(access), access.hostel_id, hostel_id, search, active_only
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/members", status_code=status.HTTP_201_CREATED)
async def create_member(
    body: schemas.MemberIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_MEMBER_MANAGE)),
):
    try:
        return await KitchenService.create_member(
            _tenant(access), access.hostel_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.put("/members/{member_id}")
async def update_member(
    member_id: str,
    body: schemas.MemberIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_MEMBER_MANAGE)),
):
    try:
        return await KitchenService.update_member(
            _tenant(access), access.hostel_id, member_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.delete("/members/{member_id}")
async def delete_member(
    member_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_MEMBER_MANAGE)),
):
    try:
        await KitchenService.delete_member(_tenant(access), access.hostel_id, member_id)
    except ValueError as exc:
        _fail(exc)
    return {"success": True}


@router.get("/meal-sessions")
async def list_meal_sessions(
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    return await KitchenService.list_meal_sessions(_tenant(access))


@router.post("/meal-sessions", status_code=status.HTTP_201_CREATED)
async def configure_meal_session(
    body: schemas.MealSessionIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_INGREDIENT_MANAGE)),
):
    try:
        return await KitchenService.create_meal_session(_tenant(access), body.model_dump())
    except ValueError as exc:
        _fail(exc)


@router.put("/meal-sessions/{session_id}")
async def update_meal_session(
    session_id: str,
    body: schemas.MealSessionUpdateIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_INGREDIENT_MANAGE)),
):
    try:
        return await KitchenService.update_meal_session(
            _tenant(access), session_id, body.model_dump(exclude_none=True)
        )
    except ValueError as exc:
        _fail(exc)


@router.get("/meal-counts")
async def list_meal_counts(
    date_from: date | None = None,
    date_to: date | None = None,
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    try:
        return await KitchenService.list_meal_counts(
            _tenant(access), access.hostel_id, date_from, date_to, hostel_id
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/meal-counts", status_code=status.HTTP_201_CREATED)
async def upsert_meal_count(
    body: schemas.MealCountIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_MEMBER_MANAGE)),
):
    try:
        return await KitchenService.upsert_meal_count(
            _tenant(access), access.hostel_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/meal-counts/generate")
async def generate_meal_counts(
    body: schemas.MealCountGenerateIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_MEMBER_MANAGE)),
):
    try:
        return await KitchenService.generate_meal_counts(
            _tenant(access), access.hostel_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/meal-counts/{count_id}/confirm")
async def confirm_meal_count(
    count_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_MEMBER_MANAGE)),
):
    try:
        return await KitchenService.confirm_meal_count(
            _tenant(access), access.hostel_id, count_id
        )
    except ValueError as exc:
        _fail(exc)


# ── Menus ──────────────────────────────────────────────────────────────────


@router.get("/menus")
async def list_menus(
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    try:
        return await KitchenService.list_menus(
            _tenant(access), access.hostel_id, hostel_id
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/menus", status_code=status.HTTP_201_CREATED)
async def create_menu(
    body: schemas.MenuIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_MENU_MANAGE)),
):
    try:
        return await KitchenService.create_menu(
            _tenant(access), access.hostel_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.put("/menus/{menu_id}")
async def update_menu(
    menu_id: str,
    body: schemas.MenuIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_MENU_MANAGE)),
):
    try:
        return await KitchenService.update_menu(
            _tenant(access), access.hostel_id, menu_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.delete("/menus/{menu_id}")
async def delete_menu(
    menu_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_MENU_MANAGE)),
):
    try:
        await KitchenService.delete_menu(_tenant(access), access.hostel_id, menu_id)
    except ValueError as exc:
        _fail(exc)
    return {"success": True}


@router.post("/menus/{menu_id}/items", status_code=status.HTTP_201_CREATED)
async def add_menu_item(
    menu_id: str,
    body: schemas.MenuItemIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_MENU_MANAGE)),
):
    try:
        return await KitchenService.add_menu_item(
            _tenant(access), access.hostel_id, menu_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.delete("/menu-items/{menu_item_id}")
async def delete_menu_item(
    menu_item_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_MENU_MANAGE)),
):
    try:
        await KitchenService.delete_menu_item(_tenant(access), menu_item_id)
    except ValueError as exc:
        _fail(exc)
    return {"success": True}


# ── Recipes ────────────────────────────────────────────────────────────────


@router.get("/recipes")
async def list_recipes(
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    return await KitchenService.list_recipes(_tenant(access))


@router.get("/recipes/{recipe_id}")
async def get_recipe(
    recipe_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    try:
        return await KitchenService.get_recipe(_tenant(access), recipe_id)
    except ValueError as exc:
        _fail(exc)


@router.post("/recipes", status_code=status.HTTP_201_CREATED)
async def create_recipe(
    body: schemas.RecipeIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_RECIPE_MANAGE)),
):
    try:
        return await KitchenService.create_recipe(
            _tenant(access), access.user_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.put("/recipes/{recipe_id}")
async def update_recipe(
    recipe_id: str,
    body: schemas.RecipeUpdateIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_RECIPE_MANAGE)),
):
    try:
        return await KitchenService.update_recipe(
            _tenant(access), access.user_id, recipe_id, body.model_dump(exclude_none=True)
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/recipes/{recipe_id}/versions", status_code=status.HTTP_201_CREATED)
async def create_recipe_version(
    recipe_id: str,
    body: schemas.RecipeVersionIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_RECIPE_MANAGE)),
):
    try:
        return await KitchenService.create_recipe_version(
            _tenant(access), access.user_id, recipe_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/recipes/{recipe_id}/versions/{version_id}/publish")
async def publish_recipe_version(
    recipe_id: str,
    version_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_RECIPE_MANAGE)),
):
    try:
        return await KitchenService.publish_recipe_version(
            _tenant(access), access.user_id, recipe_id, version_id
        )
    except ValueError as exc:
        _fail(exc)


# ── Meal plans, requirements and shortages ────────────────────────────────


@router.post("/meal-plans/generate-day")
async def generate_day_plans(
    body: schemas.DayPlanIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_PLAN_MANAGE)),
):
    try:
        return await KitchenService.plan_day(
            _tenant(access),
            access.hostel_id,
            access.stock_location_id,
            access.user_id,
            body.model_dump(),
        )
    except ValueError as exc:
        _fail(exc)


@router.get("/meal-plans")
async def list_meal_plans(
    date_from: date | None = None,
    date_to: date | None = None,
    hostel_id: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    try:
        return await KitchenService.list_meal_plans(
            _tenant(access),
            access.hostel_id,
            date_from,
            date_to,
            hostel_id,
            access.stock_location_id,
        )
    except ValueError as exc:
        _fail(exc)


@router.get("/meal-plans/{plan_id}")
async def get_meal_plan(
    plan_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    try:
        return await KitchenService.get_meal_plan(_tenant(access), plan_id)
    except ValueError as exc:
        _fail(exc)


@router.post("/meal-plans", status_code=status.HTTP_201_CREATED)
async def create_meal_plan(
    body: schemas.MealPlanIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_PLAN_MANAGE)),
):
    try:
        return await KitchenService.create_meal_plan(
            _tenant(access),
            access.hostel_id,
            access.stock_location_id,
            access.user_id,
            body.model_dump(),
        )
    except ValueError as exc:
        _fail(exc)


@router.put("/meal-plans/{plan_id}")
async def update_meal_plan(
    plan_id: str,
    body: schemas.MealPlanUpdateIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_PLAN_MANAGE)),
):
    try:
        return await KitchenService.update_meal_plan(
            _tenant(access),
            access.hostel_id,
            access.user_id,
            plan_id,
            body.model_dump(exclude_none=True),
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/meal-plans/{plan_id}/apply-menu")
async def apply_menu_to_plan(
    plan_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_PLAN_MANAGE)),
):
    try:
        return await KitchenService.apply_menu_to_plan(
            _tenant(access), access.hostel_id, access.user_id, plan_id
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/meal-plans/{plan_id}/generate-requirements")
async def generate_requirements(
    plan_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_PLAN_MANAGE)),
):
    try:
        return await KitchenService.generate_requirements(
            _tenant(access), access.hostel_id, access.user_id, plan_id
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/meal-plans/{plan_id}/approve")
async def approve_meal_plan(
    plan_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_PLAN_APPROVE)),
):
    try:
        return await KitchenService.approve_meal_plan(
            _tenant(access), access.hostel_id, access.user_id, plan_id
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/meal-plans/{plan_id}/lock")
async def lock_meal_plan(
    plan_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_PLAN_APPROVE)),
):
    try:
        return await KitchenService.lock_meal_plan(
            _tenant(access), access.hostel_id, access.user_id, plan_id
        )
    except ValueError as exc:
        _fail(exc)


@router.get("/shortages")
async def shortage_report(
    date_from: date | None = None,
    date_to: date | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    try:
        return await KitchenService.shortage_report(
            _tenant(access), access.hostel_id, date_from, date_to
        )
    except ValueError as exc:
        _fail(exc)


# ── Stock and ledger ───────────────────────────────────────────────────────


@router.get("/stock")
async def list_stock(
    location_id: str | None = None,
    ingredient_id: str | None = None,
    low_stock_only: bool = False,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_STOCK_VIEW)),
):
    try:
        return await KitchenService.list_stock(
            _tenant(access),
            access.stock_location_id,
            location_id,
            ingredient_id,
            low_stock_only,
        )
    except ValueError as exc:
        _fail(exc)


@router.get("/stock/ledger")
async def list_stock_ledger(
    location_id: str | None = None,
    ingredient_id: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_STOCK_VIEW)),
):
    try:
        return await KitchenService.list_stock_ledger(
            _tenant(access),
            access.stock_location_id,
            location_id,
            ingredient_id,
            date_from,
            date_to,
        )
    except ValueError as exc:
        _fail(exc)


# ── Purchase plans and receipts ───────────────────────────────────────────


@router.get("/purchase-plans")
async def list_purchase_plans(
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    return await KitchenService.list_purchase_plans(_tenant(access), access.hostel_id)


@router.post("/purchase-plans", status_code=status.HTTP_201_CREATED)
async def create_purchase_plan(
    body: schemas.PurchasePlanIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_PURCHASE_MANAGE)),
):
    try:
        return await KitchenService.create_purchase_plan(
            _tenant(access), access.hostel_id, access.user_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/purchase-plans/from-shortages", status_code=status.HTTP_201_CREATED)
async def create_purchase_plan_from_shortages(
    body: schemas.PurchaseFromShortageIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_PURCHASE_MANAGE)),
):
    try:
        return await KitchenService.create_purchase_plan_from_shortages(
            _tenant(access), access.hostel_id, access.user_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/purchase-plans/{plan_id}/approve")
async def approve_purchase_plan(
    plan_id: str,
    body: schemas.PurchaseApprovalIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_PURCHASE_APPROVE)),
):
    try:
        return await KitchenService.approve_purchase_plan(
            _tenant(access), access.user_id, plan_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/purchase-plans/{plan_id}/reject")
async def reject_purchase_plan(
    plan_id: str,
    body: schemas.ApprovalIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_PURCHASE_APPROVE)),
):
    try:
        return await KitchenService.reject_purchase_plan(
            _tenant(access), access.user_id, plan_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.get("/receipts")
async def list_receipts(
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    return await KitchenService.list_receipts(_tenant(access), access.stock_location_id)


@router.post("/receipts", status_code=status.HTTP_201_CREATED)
async def create_receipt(
    body: schemas.ReceiptIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_PURCHASE_MANAGE)),
):
    try:
        return await KitchenService.create_receipt(
            _tenant(access), access.stock_location_id, access.user_id, body.model_dump()
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/receipts/{receipt_id}/approve")
async def approve_receipt(
    receipt_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_PURCHASE_APPROVE)),
):
    try:
        return await KitchenService.approve_receipt(
            _tenant(access), access.stock_location_id, access.user_id, receipt_id
        )
    except ValueError as exc:
        _fail(exc)


# ── Kitchen issues ─────────────────────────────────────────────────────────


@router.get("/issues")
async def list_issues(
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    return await KitchenService.list_issues(
        _tenant(access), access.stock_location_id, access.hostel_id
    )


@router.post("/issues", status_code=status.HTTP_201_CREATED)
async def create_issue(
    body: schemas.IssueIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_ISSUE_POST)),
):
    try:
        return await KitchenService.create_issue(
            _tenant(access),
            access.stock_location_id,
            access.hostel_id,
            access.user_id,
            body.model_dump(),
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/issues/{issue_id}/post")
async def post_issue(
    issue_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_ISSUE_POST)),
):
    try:
        return await KitchenService.post_issue(
            _tenant(access), access.stock_location_id, access.user_id, issue_id
        )
    except ValueError as exc:
        _fail(exc)


# ── Consumption ────────────────────────────────────────────────────────────


@router.get("/consumption")
async def list_consumption(
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    return await KitchenService.list_consumption(
        _tenant(access), access.stock_location_id, access.hostel_id
    )


@router.post("/consumption", status_code=status.HTTP_201_CREATED)
async def create_consumption(
    body: schemas.ConsumptionIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_CONSUMPTION_POST)),
):
    try:
        return await KitchenService.create_consumption(
            _tenant(access),
            access.stock_location_id,
            access.hostel_id,
            access.user_id,
            body.model_dump(),
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/consumption/{consumption_id}/post")
async def post_consumption(
    consumption_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_CONSUMPTION_POST)),
):
    try:
        return await KitchenService.post_consumption(
            _tenant(access), access.stock_location_id, access.user_id, consumption_id
        )
    except ValueError as exc:
        _fail(exc)


# ── Wastage ────────────────────────────────────────────────────────────────


@router.get("/wastage")
async def list_wastage(
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    return await KitchenService.list_wastage(
        _tenant(access), access.stock_location_id, access.hostel_id
    )


@router.post("/wastage", status_code=status.HTTP_201_CREATED)
async def create_wastage(
    body: schemas.WastageIn,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_WASTAGE_POST)),
):
    try:
        return await KitchenService.create_wastage(
            _tenant(access),
            access.stock_location_id,
            access.hostel_id,
            access.user_id,
            body.model_dump(),
        )
    except ValueError as exc:
        _fail(exc)


@router.post("/wastage/{wastage_id}/post")
async def post_wastage(
    wastage_id: str,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_WASTAGE_POST)),
):
    try:
        return await KitchenService.post_wastage(
            _tenant(access), access.stock_location_id, access.user_id, wastage_id
        )
    except ValueError as exc:
        _fail(exc)


# ── Dashboard, reports and audit ───────────────────────────────────────────


@router.get("/dashboard")
async def dashboard(
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_VIEW)),
):
    return await KitchenService.dashboard(
        _tenant(access), access.hostel_id, access.stock_location_id
    )


@router.get("/reports/consumption")
async def consumption_report(
    date_from: date = Query(...),
    date_to: date = Query(...),
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_REPORT_VIEW)),
):
    return await KitchenService.consumption_report(
        _tenant(access), access.hostel_id, date_from, date_to
    )


@router.get("/reports/wastage")
async def wastage_report(
    date_from: date = Query(...),
    date_to: date = Query(...),
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_REPORT_VIEW)),
):
    return await KitchenService.wastage_report(
        _tenant(access), access.hostel_id, date_from, date_to
    )


@router.get("/reports/stock")
async def stock_report(
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_REPORT_VIEW)),
):
    return await KitchenService.stock_report(_tenant(access), access.stock_location_id)


@router.get("/reports/shortages")
async def shortage_report_route(
    date_from: date | None = None,
    date_to: date | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_REPORT_VIEW)),
):
    return await KitchenService.shortage_report(
        _tenant(access), access.hostel_id, date_from, date_to
    )


@router.get("/reports/snacks")
async def snack_report(
    date_from: date = Query(...),
    date_to: date = Query(...),
    granularity: str = Query("daily", pattern="^(daily|weekly|monthly)$"),
    session: str | None = None,
    snack_item: str | None = None,
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_REPORT_VIEW)),
):
    try:
        return await KitchenService.snack_report(
            _tenant(access),
            access.hostel_id,
            date_from,
            date_to,
            granularity,
            session,
            snack_item,
        )
    except ValueError as exc:
        _fail(exc)


@router.get("/audit-events")
async def audit_events(
    limit: int = Query(100, ge=1, le=500),
    access: ContextualAccess = Depends(require_capability(Capability.KITCHEN_AUDIT_VIEW)),
):
    return await KitchenService.list_audit_events(_tenant(access), limit)
