#!/usr/bin/env python
"""Seed realistic DEMO data for Snacks Management only.

This script deliberately does NOT touch breakfast, lunch, dinner, hostel rooms,
general inventory masters (except adding missing snack ingredients to the
existing ingredients table), or any other module. Every row it creates carries
the marker ``[DEMO-SNACKS]`` in a text field so it can be identified and
audited.

It is idempotent: deterministic codes, menu names, receipt numbers and notes
are checked before anything is created. Running it again adds no duplicates.

Usage (run from backend/):
    python -m scripts.seed_demo_snacks --institution mrcet --days 30
    python -m scripts.seed_demo_snacks --institution mrcet --verify-only
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
from datetime import date, timedelta
from decimal import Decimal

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from sqlalchemy import func, or_, select  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.models.hostel import Hostel  # noqa: E402
from app.models.inventory import StockLocation, Supplier, Unit  # noqa: E402
from app.models.kitchen import (  # noqa: E402
    DailyMealCount,
    Ingredient,
    KitchenConsumption,
    KitchenIssue,
    KitchenWastage,
    MealPlan,
    MealPlanRequirement,
    Menu,
    PurchasePlan,
    PurchaseReceipt,
    Recipe,
    RecipeVersion,
)
from app.modules.kitchen.service import KitchenService  # noqa: E402

from app.core.time import today as tenant_today

TENANT = "mrcet"
MARKER = "[DEMO-SNACKS]"
SNACK_SESSIONS = ("MORNING_SNACK", "EVENING_SNACK", "SPECIAL_SNACK")

# Logical snack name -> (ingredient master name, ingredient code, unit code,
# standard cost per base unit). Existing ingredients are reused by code/name.
INGREDIENT_MASTER: dict[str, tuple[str, str, str, str]] = {
    "Banana": ("Banana", "DEMO_SNACK_BANANA", "PCS", "8"),
    "Apple": ("Apple", "DEMO_SNACK_APPLE", "PCS", "22"),
    "Biscuits": ("Biscuits", "DEMO_SNACK_BISCUITS", "PCS", "6"),
    "Milk": ("Milk", "MILK", "LTR", "55"),
    "Bread": ("Bread", "DEMO_SNACK_BREAD", "PCS", "18"),
    "Jam": ("Jam", "DEMO_SNACK_JAM", "KG", "180"),
    "Maida": ("Maida", "DEMO_SNACK_MAIDA", "KG", "48"),
    "Gram Flour": ("Gram Flour", "DEMO_SNACK_GRAM_FLOUR", "KG", "70"),
    "Tea Leaves": ("Tea Leaves", "DEMO_SNACK_TEA", "KG", "320"),
    "Coffee Powder": ("Coffee Powder", "DEMO_SNACK_COFFEE", "KG", "480"),
    "Spices": ("Spices", "DEMO_SNACK_SPICES", "KG", "260"),
    "Butter": ("Butter", "DEMO_SNACK_BUTTER", "KG", "420"),
    "Pani Puri Shells": ("Pani Puri Shells", "DEMO_SNACK_PURI", "PCS", "2"),
    "Chickpeas": ("Chickpeas", "DEMO_SNACK_CHICKPEAS", "KG", "90"),
    "Chat Masala": ("Chat Masala", "DEMO_SNACK_CHAT_MASALA", "KG", "380"),
    "Cardamom": ("Cardamom", "DEMO_SNACK_CARDAMOM", "KG", "900"),
    "Orange": ("Orange", "DEMO_SNACK_ORANGE", "PCS", "15"),
    "Ghee": ("Ghee", "DEMO_SNACK_GHEE", "KG", "520"),
    "Potato": ("Potato", "POTATO", "KG", "35"),
    "Onion": ("Onion", "ONION", "KG", "30"),
    "Cooking Oil": ("Cooking Oil", "OIL", "LTR", "130"),
    "Wheat Flour": ("Wheat Flour", "FLOUR", "KG", "45"),
    "Sugar": ("Sugar", "SUGAR", "KG", "48"),
    "Flattened Rice": ("Flattened Rice", "POHA", "KG", "55"),
    "Egg": ("Egg", "EGG", "PCS", "7"),
    "Chilli Powder": ("Chilli Powder", "CHILLI", "KG", "240"),
    "Tomato": ("Tomato", "TOMATO", "KG", "32"),
    "Rice": ("Rice", "RICE", "KG", "52"),
}

MORNING_ITEMS = (
    "Banana",
    "Apple",
    "Biscuits",
    "Bread and jam",
    "Milk",
    "Boiled eggs",
    "Poha",
    "Upma",
)
EVENING_ITEMS = (
    "Samosa",
    "Onion pakoda",
    "Aloo bonda",
    "Veg puff",
    "Sandwich",
    "Pani puri",
    "Tea",
    "Coffee",
)
SPECIAL_ITEMS = (
    "Sweet",
    "Fruit salad",
    "Fruit juice",
    "Gulab jamun",
    "Special festival snacks",
)
DIRECT_ITEMS = {"Banana", "Apple", "Biscuits", "Milk"}
DIRECT_UNITS = {"Banana": "PCS", "Apple": "PCS", "Biscuits": "PCS", "Milk": "LTR"}

# Prepared snack recipes for 100 servings.
# Ingredient tuples: (logical ingredient, quantity per 100 servings, unit, note).
PREPARED_RECIPES: dict[str, dict] = {
    "Bread and jam": {
        "code": "DEMO_SNACK_RCP_BREAD_JAM",
        "base": 100,
        "ingredients": [
            ("Bread", 100, "PCS", "One slice per student"),
            ("Jam", 2, "KG", "Spread"),
            ("Butter", 1, "KG", "Optional spread"),
        ],
        "instructions": "Toast the bread, spread jam and butter, and serve immediately.",
    },
    "Boiled eggs": {
        "code": "DEMO_SNACK_RCP_BOILED_EGG",
        "base": 100,
        "ingredients": [("Egg", 100, "PCS", "One egg per student")],
        "instructions": "Boil eggs for 9-10 minutes, cool, peel and serve with salt.",
    },
    "Poha": {
        "code": "DEMO_SNACK_RCP_POHA",
        "base": 100,
        "ingredients": [
            ("Flattened Rice", 8, "KG", "Main ingredient"),
            ("Onion", 2, "KG", "Finely chopped"),
            ("Potato", 3, "KG", "Diced"),
            ("Cooking Oil", 1, "LTR", "For tempering"),
            ("Chilli Powder", 0.3, "KG", "Spice"),
        ],
        "instructions": "Wash and drain poha. Sauté onion and potato, add spices, fold in poha and steam for 5 minutes.",
    },
    "Upma": {
        "code": "DEMO_SNACK_RCP_UPMA",
        "base": 100,
        "ingredients": [
            ("Wheat Flour", 7, "KG", "Coarse rava preferred"),
            ("Onion", 2, "KG", "Chopped"),
            ("Cooking Oil", 1, "LTR", "For tempering"),
            ("Chilli Powder", 0.3, "KG", "Spice"),
        ],
        "instructions": "Roast rava lightly. Sauté onion and spices, add water, then cook rava until thick.",
    },
    "Samosa": {
        "code": "DEMO_SNACK_RCP_SAMOSA",
        "base": 100,
        "ingredients": [
            ("Potato", 5, "KG", "Filling"),
            ("Maida", 3, "KG", "Pastry"),
            ("Cooking Oil", 2, "LTR", "Frying and pastry"),
            ("Onion", 1, "KG", "Filling"),
            ("Spices", 0.5, "KG", "Filling"),
        ],
        "instructions": "Prepare spiced potato filling, wrap in maida dough and fry until golden.",
    },
    "Onion pakoda": {
        "code": "DEMO_SNACK_RCP_ONION_PAKODA",
        "base": 100,
        "ingredients": [
            ("Onion", 6, "KG", "Thinly sliced"),
            ("Gram Flour", 4, "KG", "Coating"),
            ("Cooking Oil", 3, "LTR", "Frying"),
            ("Chilli Powder", 0.4, "KG", "Spice"),
        ],
        "instructions": "Mix onions with gram flour and spices, shallow fry in hot oil until crisp.",
    },
    "Aloo bonda": {
        "code": "DEMO_SNACK_RCP_ALOO_BONDA",
        "base": 100,
        "ingredients": [
            ("Potato", 6, "KG", "Filling"),
            ("Gram Flour", 3, "KG", "Coating"),
            ("Cooking Oil", 3, "LTR", "Frying"),
            ("Spices", 0.4, "KG", "Filling"),
        ],
        "instructions": "Mash spiced potato, shape into balls, coat with gram flour batter and fry.",
    },
    "Veg puff": {
        "code": "DEMO_SNACK_RCP_VEG_PUFF",
        "base": 100,
        "ingredients": [
            ("Wheat Flour", 4, "KG", "Pastry"),
            ("Potato", 4, "KG", "Filling"),
            ("Onion", 1.5, "KG", "Filling"),
            ("Cooking Oil", 1.5, "LTR", "Pastry and frying"),
        ],
        "instructions": "Fill puff pastry with spiced potato and onion, seal and bake or fry until puffed.",
    },
    "Sandwich": {
        "code": "DEMO_SNACK_RCP_SANDWICH",
        "base": 100,
        "ingredients": [
            ("Bread", 200, "PCS", "Two slices per student"),
            ("Tomato", 4, "KG", "Slices"),
            ("Onion", 2, "KG", "Slices"),
            ("Butter", 1.5, "KG", "Spread"),
        ],
        "instructions": "Layer tomato and onion between buttered bread slices and cut diagonally.",
    },
    "Pani puri": {
        "code": "DEMO_SNACK_RCP_PANI_PURI",
        "base": 100,
        "ingredients": [
            ("Pani Puri Shells", 500, "PCS", "Five per student"),
            ("Potato", 4, "KG", "Filling"),
            ("Chickpeas", 3, "KG", "Filling"),
            ("Chat Masala", 0.4, "KG", "Seasoning"),
        ],
        "instructions": "Fill puri shells with potato and chickpea mix, season and serve with flavoured water.",
    },
    "Tea": {
        "code": "DEMO_SNACK_RCP_TEA",
        "base": 100,
        "ingredients": [
            ("Tea Leaves", 0.4, "KG", "Brew"),
            ("Milk", 10, "LTR", "Milk tea"),
            ("Sugar", 2, "KG", "Sweetener"),
        ],
        "instructions": "Boil water, add tea leaves, milk and sugar. Strain and serve hot.",
    },
    "Coffee": {
        "code": "DEMO_SNACK_RCP_COFFEE",
        "base": 100,
        "ingredients": [
            ("Coffee Powder", 0.5, "KG", "Brew"),
            ("Milk", 10, "LTR", "Milk coffee"),
            ("Sugar", 2, "KG", "Sweetener"),
        ],
        "instructions": "Brew coffee powder, add hot milk and sugar, and serve hot.",
    },
    "Sweet": {
        "code": "DEMO_SNACK_RCP_SWEET",
        "base": 100,
        "ingredients": [
            ("Milk", 8, "LTR", "Base"),
            ("Sugar", 4, "KG", "Sweetener"),
            ("Cardamom", 0.1, "KG", "Flavour"),
        ],
        "instructions": "Reduce milk with sugar, add cardamom, cool and cut into pieces.",
    },
    "Fruit salad": {
        "code": "DEMO_SNACK_RCP_FRUIT_SALAD",
        "base": 100,
        "ingredients": [
            ("Banana", 100, "PCS", "Fresh fruit"),
            ("Apple", 100, "PCS", "Fresh fruit"),
            ("Orange", 100, "PCS", "Fresh fruit"),
            ("Sugar", 1, "KG", "Light dressing"),
        ],
        "instructions": "Wash, peel and dice fruit. Mix gently with light sugar dressing and serve chilled.",
    },
    "Fruit juice": {
        "code": "DEMO_SNACK_RCP_FRUIT_JUICE",
        "base": 100,
        "ingredients": [
            ("Orange", 150, "PCS", "Juice base"),
            ("Sugar", 2, "KG", "Sweetener"),
        ],
        "instructions": "Extract juice, strain, sweeten to taste and serve chilled.",
    },
    "Gulab jamun": {
        "code": "DEMO_SNACK_RCP_GULAB_JAMUN",
        "base": 100,
        "ingredients": [
            ("Milk", 6, "LTR", "Khoya base"),
            ("Wheat Flour", 2, "KG", "Binding"),
            ("Sugar", 5, "KG", "Syrup"),
            ("Cooking Oil", 2, "LTR", "Frying"),
        ],
        "instructions": "Prepare dough, shape into balls, fry and soak in warm sugar syrup.",
    },
    "Special festival snacks": {
        "code": "DEMO_SNACK_RCP_FESTIVAL",
        "base": 100,
        "ingredients": [
            ("Rice", 6, "KG", "Base"),
            ("Sugar", 3, "KG", "Sweetener"),
            ("Ghee", 2, "KG", "Richness"),
            ("Cardamom", 0.1, "KG", "Flavour"),
        ],
        "instructions": "Cook rice with ghee, sweeten and flavour with cardamom. Serve as a festive snack.",
    },
}


def dec(value: float | int | Decimal) -> Decimal:
    return Decimal(str(value))


def suggested_qty(shortage: float) -> int:
    return int(math.ceil(float(shortage) * 1.2))


async def one(model, *conditions):
    factory = get_session_factory()
    async with factory() as session:
        return (await session.execute(select(model).where(*conditions))).scalar_one_or_none()


async def count_rows(model, *conditions) -> int:
    factory = get_session_factory()
    async with factory() as session:
        return (await session.execute(select(func.count(model.id)).where(*conditions))).scalar_one()


async def get_unit(unit_code: str) -> dict:
    row = await one(Unit, Unit.institution_id == TENANT, Unit.code == unit_code)
    if row is None:
        raise RuntimeError(f"Missing unit {unit_code}; run base migrations/seeds first.")
    return {"id": row.id, "code": row.code, "name": row.name}


async def get_context() -> dict:
    hostel = await one(Hostel, Hostel.institution_id == TENANT, Hostel.code == "H1")
    if hostel is None:
        hostel = await one(Hostel, Hostel.institution_id == TENANT)
    store = await one(StockLocation, StockLocation.institution_id == TENANT, StockLocation.code == "CENTRAL")
    kitchen = await one(StockLocation, StockLocation.institution_id == TENANT, StockLocation.code == "KITCHEN")
    supplier = await one(Supplier, Supplier.institution_id == TENANT, Supplier.code == "SEED-SUP")
    if supplier is None:
        supplier = await one(Supplier, Supplier.institution_id == TENANT, Supplier.is_active.is_(True))
    missing = [
        name for name, row in (
            ("hostel", hostel), ("store", store), ("kitchen", kitchen), ("supplier", supplier)
        ) if row is None
    ]
    if missing:
        raise RuntimeError(f"Missing required masters: {', '.join(missing)}")
    return {
        "hostel_id": hostel.id,
        "store_id": store.id,
        "kitchen_id": kitchen.id,
        "supplier_id": supplier.id,
    }


async def ensure_ingredients() -> tuple[dict[str, dict], int]:
    """Reuse existing ingredients; create only genuinely missing snack items."""
    result: dict[str, dict] = {}
    created = 0
    for logical, (name, code, unit_code, cost) in INGREDIENT_MASTER.items():
        unit = await get_unit(unit_code)
        existing = await one(
            Ingredient,
            Ingredient.institution_id == TENANT,
            or_(
                Ingredient.code == code,
                Ingredient.name == name,
                Ingredient.name == f"{name} [DEMO]",
            ),
        )
        if existing is None:
            row = await KitchenService.create_ingredient(
                TENANT,
                {
                    "name": f"{name} [DEMO]",
                    "code": code,
                    "base_unit_id": unit["id"],
                    "purchase_unit_id": unit["id"],
                    "description": f"{MARKER} snack ingredient",
                    "minimum_stock": 5,
                    "reorder_level": 10,
                    "maximum_stock": 1000,
                    "standard_cost": dec(cost),
                    "is_active": True,
                },
            )
            created += 1
            result[logical] = {**row, "unit_code": unit_code}
        else:
            result[logical] = {
                "id": existing.id,
                "name": existing.name,
                "code": existing.code,
                "base_unit_id": existing.base_unit_id,
                "standard_cost": float(existing.standard_cost or 0),
                "unit_code": unit_code,
            }
    return result, created


async def ensure_recipes(ingredients: dict[str, dict], start: date) -> tuple[dict[str, dict], int]:
    result: dict[str, dict] = {}
    created = 0
    for name in (*MORNING_ITEMS, *EVENING_ITEMS, *SPECIAL_ITEMS):
        if name in DIRECT_ITEMS:
            code = f"DEMO_SNACK_RCP_DIRECT_{name.upper().replace(' ', '_')}"
            lines = [(name, 1, DIRECT_UNITS[name], "Direct stock item")]
            base = 1
            instructions = f"{MARKER} Direct-stock snack; no preparation required."
        else:
            spec = PREPARED_RECIPES[name]
            code = spec["code"]
            lines = spec["ingredients"]
            base = spec["base"]
            instructions = f"{MARKER} {spec['instructions']}"

        existing = await one(Recipe, Recipe.institution_id == TENANT, Recipe.code == code)
        if existing is not None:
            result[name] = {"id": existing.id, "name": existing.name, "code": existing.code}
            continue

        payload_lines = []
        for logical, qty, unit_code, note in lines:
            ingredient = ingredients[logical]
            unit = await get_unit(unit_code)
            payload_lines.append({
                "ingredient_id": ingredient["id"],
                "quantity": dec(qty),
                "unit_id": unit["id"],
                "preparation_notes": f"{MARKER} {note}",
            })
        row = await KitchenService.create_recipe(
            TENANT,
            None,
            {
                "name": f"{name} (DEMO)",
                "code": code,
                "category": "SNACK",
                "description": f"{MARKER} {'direct stock' if name in DIRECT_ITEMS else 'prepared snack'}",
                "instructions": instructions,
                "base_servings": dec(base),
                "effective_from": start,
                "ingredients": payload_lines,
            },
        )
        created += 1
        result[name] = row

    # A previous partial run may have created versions effective today. Make
    # every DEMO recipe version valid from the first seeded snack date so
    # historical plans can resolve it (run-level self-heal, idempotent).
    factory = get_session_factory()
    async with factory() as session:
        demo_recipe_ids = (
            await session.execute(
                select(Recipe.id).where(
                    Recipe.institution_id == TENANT,
                    Recipe.code.like("DEMO_SNACK_RCP_%"),
                )
            )
        ).scalars().all()
        versions = (
            await session.execute(
                select(RecipeVersion).where(
                    RecipeVersion.institution_id == TENANT,
                    RecipeVersion.recipe_id.in_(demo_recipe_ids),
                    RecipeVersion.effective_from > start,
                )
            )
        ).scalars().all()
        for version in versions:
            version.effective_from = start
        if versions:
            await session.commit()
    return result, created


async def ensure_stock(ingredients: dict[str, dict], ctx: dict, start: date) -> int:
    """Create DEMO receipts that cover sufficient, low, insufficient and near-expiry cases."""
    created = 0
    insufficient = {"Maida", "Gram Flour", "Pani Puri Shells"}
    low = {"Milk"}
    near_expiry = {"Banana"}

    for location_key, location_id in (("KITCHEN", ctx["kitchen_id"]), ("STORE", ctx["store_id"])):
        for logical, ingredient in ingredients.items():
            receipt_number = f"DEMO-SNACK-RC-{ingredient['code']}-{location_key}"
            if await one(
                PurchaseReceipt,
                PurchaseReceipt.institution_id == TENANT,
                PurchaseReceipt.receipt_number == receipt_number,
            ) is not None:
                continue

            if logical in insufficient:
                qty = Decimal("0.5") if ingredient["unit_code"] == "KG" else Decimal("10")
                scenario = "INSUFFICIENT"
            elif logical in low:
                qty = Decimal("40")
                scenario = "LOW"
            else:
                qty = Decimal("500") if ingredient["unit_code"] in ("KG", "LTR") else Decimal("2000")
                scenario = "SUFFICIENT"
            expiry = start + timedelta(days=5) if logical in near_expiry else None

            receipt = await KitchenService.create_receipt(
                TENANT,
                None,
                None,
                {
                    "stock_location_id": location_id,
                    "supplier_id": ctx["supplier_id"],
                    "receipt_number": receipt_number,
                    "receipt_date": start - timedelta(days=1),
                    "notes": f"{MARKER} stock scenario {scenario} for {logical}",
                    "items": [
                        {
                            "ingredient_id": ingredient["id"],
                            "unit_id": ingredient["base_unit_id"],
                            "batch_number": f"DEMO-SNACK-{ingredient['code']}-{location_key}",
                            "expiry_date": expiry,
                            "quantity": qty,
                            "unit_cost": dec(ingredient["standard_cost"]),
                        }
                    ],
                },
            )
            await KitchenService.approve_receipt(TENANT, None, None, receipt["id"])
            created += 1
    return created


async def ensure_menu(day: date, session: str, snacks: list[str], recipes: dict[str, dict]) -> None:
    name = f"{MARKER} {session} menu {day.isoformat()}"
    if await one(Menu, Menu.institution_id == TENANT, Menu.name == name) is not None:
        return
    created = await KitchenService.create_menu(
        TENANT,
        None,
        {
            "name": name,
            "meal_type": session,
            "schedule_type": "DATED",
            "menu_date": day,
            "day_of_week": (day.weekday() + 1) % 7,
            "notes": f"{MARKER} {', '.join(snacks)}",
            "is_active": True,
        },
    )
    for index, snack in enumerate(snacks, start=1):
        await KitchenService.add_menu_item(
            TENANT,
            None,
            created["id"],
            {"recipe_id": recipes[snack]["id"], "display_order": index},
        )


async def plans_exist(day: date, sessions: list[str]) -> bool:
    factory = get_session_factory()
    async with factory() as session:
        rows = (
            await session.execute(
                select(MealPlan.meal_type).where(
                    MealPlan.institution_id == TENANT,
                    MealPlan.plan_date == day,
                    MealPlan.meal_type.in_(sessions),
                    MealPlan.notes.like(f"{MARKER}%"),
                )
            )
        ).scalars().all()
    return bool(sessions) and set(rows) == set(sessions)


async def seed_day(
    day: date,
    index: int,
    ctx: dict,
    recipes: dict[str, dict],
    ingredients: dict[str, dict],
    today: date,
    include_operations: bool = True,
) -> dict:
    morning = [
        MORNING_ITEMS[index % len(MORNING_ITEMS)],
        MORNING_ITEMS[(index + 1) % len(MORNING_ITEMS)],
    ]
    evening = [
        EVENING_ITEMS[index % len(EVENING_ITEMS)],
        EVENING_ITEMS[(index + 3) % len(EVENING_ITEMS)],
    ]
    if index % 4 == 2:
        evening.append("Fruit juice")
    special = [SPECIAL_ITEMS[index % len(SPECIAL_ITEMS)]] if index % 3 == 0 else []

    schedule: dict[str, tuple[list[str], int]] = {
        "MORNING_SNACK": (morning, 72 + index % 19),
        "EVENING_SNACK": (evening, 88 + index % 13),
    }
    if special:
        schedule["SPECIAL_SNACK"] = (special, 35 + index % 16)

    for session, (snacks, _expected) in schedule.items():
        await ensure_menu(day, session, snacks, recipes)

    sessions = list(schedule)
    expected_counts = {session: value[1] for session, value in schedule.items()}
    if not await plans_exist(day, sessions):
        result = await KitchenService.plan_day(
            TENANT,
            None,
            None,
            None,
            {
                "plan_date": day,
                "hostel_id": ctx["hostel_id"],
                "sessions": sessions,
                "expected_counts": expected_counts,
                "apply_menus": True,
                "generate_requirements": True,
            },
        )
        for plan in result["plans"]:
            await KitchenService.update_meal_plan(
                TENANT, None, None, plan["id"],
                {"notes": f"{MARKER} daily snack plan"},
            )

    created = {"issues": 0, "consumption": 0, "wastage": 0}

    for session, (_snacks, expected) in schedule.items():
        served = expected + ((index % 5) - 2) if day <= today else expected
        await KitchenService.upsert_meal_count(
            TENANT,
            None,
            {
                "hostel_id": ctx["hostel_id"],
                "count_date": day,
                "meal_type": session,
                "expected_count": expected,
                "confirmed_count": served if day <= today else None,
                "status": "CONFIRMED" if day <= today else "DRAFT",
                "notes": f"{MARKER} expected/confirmed snack students",
            },
        )

    if not include_operations:
        return created

    # Stock issued for snack preparation on selected days.
    if index % 5 == 0:
        issue_session = sessions[0]
        issue_notes = f"{MARKER} issue for {issue_session} {day.isoformat()}"
        if await one(KitchenIssue, KitchenIssue.institution_id == TENANT, KitchenIssue.notes == issue_notes) is None:
            lines = []
            for logical, qty in (("Potato", 2), ("Cooking Oil", 1)):
                ingredient = ingredients[logical]
                lines.append({
                    "ingredient_id": ingredient["id"],
                    "unit_id": ingredient["base_unit_id"],
                    "quantity": dec(qty),
                    "remarks": f"{MARKER} snack preparation issue",
                })
            issue = await KitchenService.create_issue(
                TENANT,
                None,
                None,
                None,
                {
                    "hostel_id": ctx["hostel_id"],
                    "issue_date": day,
                    "meal_type": issue_session,
                    "from_location_id": ctx["store_id"],
                    "to_location_id": ctx["kitchen_id"],
                    "notes": issue_notes,
                    "items": lines,
                },
            )
            await KitchenService.post_issue(TENANT, None, None, issue["id"])
            created["issues"] += 1

    reverse_ingredients = {row["id"]: row for row in ingredients.values()}
    plans = await KitchenService.list_meal_plans(
        TENANT, None, day, day, ctx["hostel_id"], None
    )
    for session in sessions:
        plan = next(
            (row for row in plans if row["meal_type"] == session and row["notes"] == f"{MARKER} daily snack plan"),
            None,
        )
        if plan is None or not plan["requirements"]:
            continue

        expected = schedule[session][1]
        served = expected + ((index % 5) - 2) if day <= today else expected
        factor = 0.86 + (index % 7) * 0.035  # deliberately different from planned
        consumption_notes = f"{MARKER} consumption {session} {day.isoformat()} served={served}"
        if await one(
            KitchenConsumption,
            KitchenConsumption.institution_id == TENANT,
            KitchenConsumption.notes == consumption_notes,
        ) is not None:
            continue

        items = []
        for requirement in plan["requirements"][:2]:
            ingredient = reverse_ingredients.get(requirement["ingredient_id"])
            if ingredient is None:
                continue
            planned_qty = float(requirement["required_qty"]) * factor
            stock_rows = await KitchenService.list_stock(
                TENANT, None, location_id=ctx["kitchen_id"],
                ingredient_id=requirement["ingredient_id"],
            )
            on_hand = sum(row["quantity"] for row in stock_rows)
            # Low/insufficient ingredients are consumed only up to what is
            # actually on hand, leaving a realistic shortage and no double
            # deduction.
            actual_qty = min(planned_qty, on_hand * 0.6)
            if actual_qty < 0.05:
                continue
            items.append({
                "ingredient_id": requirement["ingredient_id"],
                "unit_id": requirement["unit_id"],
                "quantity": dec(round(actual_qty, 3)),
            })
        if not items:
            continue

        doc = await KitchenService.create_consumption(
            TENANT,
            None,
            None,
            None,
            {
                "hostel_id": ctx["hostel_id"],
                "consumption_date": day,
                "meal_type": session,
                "stock_location_id": ctx["kitchen_id"],
                "notes": consumption_notes,
                "items": items,
            },
        )
        await KitchenService.post_consumption(TENANT, None, None, doc["id"])
        created["consumption"] += 1

        if index % 2 == 0:
            waste_notes = f"{MARKER} wastage {session} {day.isoformat()}"
            if await one(
                KitchenWastage,
                KitchenWastage.institution_id == TENANT,
                KitchenWastage.notes == waste_notes,
            ) is None:
                waste_items = [
                    {
                        "ingredient_id": item["ingredient_id"],
                        "unit_id": item["unit_id"],
                        "quantity": dec(max(0.1, round(dec(item["quantity"]) * Decimal("0.04"), 3))),
                    }
                    for item in items
                ]
                await KitchenService.create_wastage(
                    TENANT,
                    None,
                    None,
                    None,
                    {
                        "hostel_id": ctx["hostel_id"],
                        "wastage_date": day,
                        "meal_type": session,
                        "stock_location_id": ctx["kitchen_id"],
                        "consumption_id": doc["id"],
                        "reason": "LEFTOVER",
                        "notes": waste_notes,
                        "items": waste_items,
                    },
                )
                created["wastage"] += 1
    return created


async def seed_purchase_plans(ctx: dict, target_day: date) -> dict:
    shortages = await KitchenService.shortage_report(TENANT, None, target_day, target_day)
    snack_shortages = [row for row in shortages if row["meal_type"] in SNACK_SESSIONS]
    if not snack_shortages:
        return {"pending": 0, "approved": 0, "completed": 0}

    aggregated: dict[str, dict] = {}
    for row in snack_shortages:
        bucket = aggregated.setdefault(
            row["ingredient_id"],
            {"ingredient_id": row["ingredient_id"], "shortage": 0.0},
        )
        bucket["shortage"] += row["shortage_qty"]
    for bucket in aggregated.values():
        ingredient = await one(Ingredient, Ingredient.id == bucket["ingredient_id"])
        bucket["unit_id"] = ingredient.base_unit_id if ingredient else None

    items = [
        {
            "ingredient_id": bucket["ingredient_id"],
            "unit_id": bucket["unit_id"],
            "requested_qty": dec(suggested_qty(bucket["shortage"])),
            "estimated_unit_cost": dec(50),
            "supplier_id": ctx["supplier_id"],
            "notes": f"{MARKER} suggested purchase quantity",
        }
        for bucket in aggregated.values()
        if bucket["unit_id"]
    ]
    if not items:
        return {"pending": 0, "approved": 0, "completed": 0}

    summary = "; ".join(
        f"{row['ingredient_name']}: required={row['required_qty']:.2f}, "
        f"available={row['available_qty']:.2f}, shortage={row['shortage_qty']:.2f}"
        for row in snack_shortages[:6]
    )
    created = {"pending": 0, "approved": 0, "completed": 0}

    for label in ("PENDING", "APPROVED", "COMPLETED"):
        notes = f"{MARKER} purchase plan [{label}] {target_day.isoformat()}: {summary}"
        if await one(PurchasePlan, PurchasePlan.institution_id == TENANT, PurchasePlan.notes == notes) is not None:
            continue
        plan = await KitchenService.create_purchase_plan(
            TENANT,
            None,
            None,
            {"hostel_id": ctx["hostel_id"], "plan_date": target_day, "notes": notes, "items": items},
        )
        if label in ("APPROVED", "COMPLETED"):
            await KitchenService.approve_purchase_plan(
                TENANT, None, plan["id"], {"notes": notes, "approved_items": []}
            )
        created[label.lower()] += 1

        if label == "COMPLETED":
            receipt_number = f"DEMO-SNACK-PR-COMPLETED-{target_day.strftime('%Y%m%d')}"
            if await one(
                PurchaseReceipt,
                PurchaseReceipt.institution_id == TENANT,
                PurchaseReceipt.receipt_number == receipt_number,
            ) is None:
                receipt = await KitchenService.create_receipt(
                    TENANT,
                    None,
                    None,
                    {
                        "stock_location_id": ctx["kitchen_id"],
                        "supplier_id": ctx["supplier_id"],
                        "purchase_plan_id": plan["id"],
                        "receipt_number": receipt_number,
                        "receipt_date": target_day,
                        "notes": f"{MARKER} completed purchase receipt",
                        "items": [
                            {
                                "ingredient_id": item["ingredient_id"],
                                "unit_id": item["unit_id"],
                                "quantity": item["requested_qty"],
                                "batch_number": "DEMO-SNACK-PURCHASE",
                                "unit_cost": dec(50),
                            }
                            for item in items
                        ],
                    },
                )
                await KitchenService.approve_receipt(TENANT, None, None, receipt["id"])
    return created


async def verify() -> dict:
    counts = {
        "demo_ingredients": await count_rows(
            Ingredient, Ingredient.institution_id == TENANT, Ingredient.code.like("DEMO_SNACK_%")
        ),
        "snack_recipes": await count_rows(
            Recipe, Recipe.institution_id == TENANT, Recipe.code.like("DEMO_SNACK_RCP_%")
        ),
        "snack_menus": await count_rows(
            Menu, Menu.institution_id == TENANT, Menu.name.like(f"{MARKER}%")
        ),
        "snack_meal_counts": await count_rows(
            DailyMealCount,
            DailyMealCount.institution_id == TENANT,
            DailyMealCount.meal_type.in_(SNACK_SESSIONS),
            DailyMealCount.notes.like(f"{MARKER}%"),
        ),
        "snack_plans": await count_rows(
            MealPlan,
            MealPlan.institution_id == TENANT,
            MealPlan.meal_type.in_(SNACK_SESSIONS),
            MealPlan.notes.like(f"{MARKER}%"),
        ),
        "snack_requirements": await count_rows(
            MealPlanRequirement,
            MealPlanRequirement.institution_id == TENANT,
            MealPlanRequirement.meal_plan_id.in_(
                select(MealPlan.id).where(
                    MealPlan.institution_id == TENANT,
                    MealPlan.meal_type.in_(SNACK_SESSIONS),
                    MealPlan.notes.like(f"{MARKER}%"),
                )
            ),
        ),
        "snack_issues": await count_rows(
            KitchenIssue, KitchenIssue.institution_id == TENANT, KitchenIssue.notes.like(f"{MARKER}%")
        ),
        "snack_consumption": await count_rows(
            KitchenConsumption,
            KitchenConsumption.institution_id == TENANT,
            KitchenConsumption.notes.like(f"{MARKER}%"),
        ),
        "snack_wastage": await count_rows(
            KitchenWastage,
            KitchenWastage.institution_id == TENANT,
            KitchenWastage.notes.like(f"{MARKER}%"),
        ),
        "snack_purchase_plans": await count_rows(
            PurchasePlan, PurchasePlan.institution_id == TENANT, PurchasePlan.notes.like(f"{MARKER}%")
        ),
        "snack_demo_receipts": await count_rows(
            PurchaseReceipt,
            PurchaseReceipt.institution_id == TENANT,
            PurchaseReceipt.receipt_number.like("DEMO-SNACK%"),
        ),
    }
    non_snack_rows = 0
    for model in (DailyMealCount, MealPlan, KitchenConsumption, KitchenWastage):
        non_snack_rows += await count_rows(
            model,
            model.institution_id == TENANT,
            model.meal_type.notin_(SNACK_SESSIONS),
            model.notes.like(f"{MARKER}%"),
        )
    counts["non_snack_demo_rows"] = non_snack_rows
    dashboard = await KitchenService.dashboard(TENANT, None, None)
    report = await KitchenService.snack_report(
        TENANT, None, tenant_today() - timedelta(days=35), tenant_today() + timedelta(days=2)
    )
    counts["dashboard_snack_sessions"] = len(dashboard.get("snack_sessions", []))
    counts["dashboard_todays_snack_menu"] = len(dashboard.get("todays_snack_menu", []))
    counts["dashboard_tomorrows_snack_menu"] = len(dashboard.get("tomorrows_snack_menu", []))
    counts["dashboard_snack_requirements"] = len(dashboard.get("snack_requirements", []))
    counts["snack_report_rows"] = len(report)
    return counts


async def main_async(institution: str, days: int, verify_only: bool) -> None:
    global TENANT
    TENANT = institution

    if verify_only:
        print(json.dumps(await verify(), indent=2))
        return

    today = tenant_today()
    start = today - timedelta(days=days - 1)
    ctx = await get_context()

    ingredients, created_ingredients = await ensure_ingredients()
    recipes, created_recipes = await ensure_recipes(ingredients, start)
    created_receipts = await ensure_stock(ingredients, ctx, start)

    created_days = {"issues": 0, "consumption": 0, "wastage": 0}
    for index in range(days):
        day = start + timedelta(days=index)
        result = await seed_day(day, index, ctx, recipes, ingredients, today)
        for key in created_days:
            created_days[key] += result[key]

    # One extra planning-only day keeps Tomorrow's snack menu populated on
    # the dashboard without creating future consumption or wastage.
    tomorrow = today + timedelta(days=1)
    result = await seed_day(tomorrow, days, ctx, recipes, ingredients, today, include_operations=False)

    purchase = await seed_purchase_plans(ctx, start + timedelta(days=days - 2))

    print(json.dumps({
        "institution": TENANT,
        "range": {"from": start.isoformat(), "to": today.isoformat()},
        "created_this_run": {
            "ingredients": created_ingredients,
            "recipes": created_recipes,
            "stock_receipts": created_receipts,
            **created_days,
        },
        "purchase_plans_created": purchase,
        "totals": await verify(),
    }, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--institution", default="mrcet")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    asyncio.run(main_async(args.institution, args.days, args.verify_only))


if __name__ == "__main__":
    main()
