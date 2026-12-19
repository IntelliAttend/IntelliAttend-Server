"""Seed realistic hostel-kitchen data through the public API.

Run against a local backend after the kitchen migrations:

    KITCHEN_TOKEN=$(cat /path/to/admin-token) ../.venv/bin/python scripts/seed_kitchen.py

The script is idempotent: it looks records up by their business code/number and
skips anything that already exists. It never deletes or modifies historical data.
"""

from __future__ import annotations

import os
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import requests

from app.core.time import today as tenant_today

DEFAULT_TOKEN_PATH = Path(
    "/private/var/folders/w5/5lmjqkcs5w17l3dxzf1dmtnm0000gn/T/opencode/admin-token"
)

BASE = os.getenv("KITCHEN_API", "http://127.0.0.1:8000/api/v1/kitchen")
TOKEN = os.getenv("KITCHEN_TOKEN") or (
    DEFAULT_TOKEN_PATH.read_text().strip() if DEFAULT_TOKEN_PATH.exists() else ""
)
if not TOKEN:
    raise SystemExit("Set KITCHEN_TOKEN or create the local admin-token file")

SESSION = requests.Session()
SESSION.headers.update({"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
TODAY = tenant_today()
CREATED: dict[str, int] = {}
SKIPPED: dict[str, int] = {}


def bucket(store: dict[str, int], key: str) -> None:
    store[key] = store.get(key, 0) + 1


def request(method: str, path: str, payload: dict[str, Any] | None = None) -> Any:
    response = SESSION.request(method, f"{BASE}{path}", json=payload, timeout=20)
    if response.status_code >= 400:
        raise RuntimeError(f"{method} {path} failed ({response.status_code}): {response.text[:400]}")
    if response.status_code == 204 or not response.content:
        return None
    return response.json()


def get(path: str) -> Any:
    return request("GET", path)


def post(path: str, payload: dict[str, Any], kind: str) -> Any:
    bucket(CREATED, kind)
    return request("POST", path, payload)


def find(rows: list[dict[str, Any]], key: str, value: Any) -> dict[str, Any] | None:
    return next((row for row in rows if row.get(key) == value), None)


def by_code(rows: list[dict[str, Any]], code: str) -> dict[str, Any] | None:
    return find(rows, "code", code)


def d(offset: int) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


# ─── Load existing masters ────────────────────────────────────────────────────
units = get("/masters/units")
unit_id = {row["code"]: row["id"] for row in units}
categories = get("/masters/ingredient-categories")
category_id = {row["code"]: row["id"] for row in categories}
ingredients = get("/masters/ingredients")
suppliers = get("/masters/suppliers")
locations = get("/masters/locations")
hostels = get("/lookups/hostels")
recipes = get("/recipes")
members = get("/members?active_only=false")
meal_counts = get(f"/meal-counts?date_from={d(-30)}&date_to={d(7)}")
menus = get("/menus")
plans = get(f"/meal-plans?date_from={d(-30)}&date_to={d(7)}")
receipts = get("/receipts")

# Ensure a staple category and supplier exist.
if "STAPLE" not in category_id:
    row = post(
        "/masters/ingredient-categories",
        {"name": "Staples", "code": "STAPLE", "description": "Rice, grains and daily staples"},
        "ingredient category",
    )
    category_id["STAPLE"] = row["id"]

supplier = by_code(suppliers, "SEED-SUP")
if supplier is None:
    supplier = post(
        "/masters/suppliers",
        {
            "name": "Sri Venkateswara Foods",
            "code": "SEED-SUP",
            "contact_person": "R. Murthy",
            "phone": "9848001234",
            "email": "supplier@example.org",
            "address": "Near Market Road, Hyderabad",
        },
        "supplier",
    )
supplier_id = supplier["id"]

kitchen_location = next(
    (row for row in locations if row["location_type"] == "KITCHEN"), locations[0]
)
store_location = next(
    (row for row in locations if row["location_type"] == "STORE"), locations[0]
)
kitchen_id = kitchen_location["id"]
store_id = store_location["id"]
h1 = hostels[0]["id"]
h2 = hostels[1]["id"] if len(hostels) > 1 else h1

# ─── Ingredients ──────────────────────────────────────────────────────────────
INGREDIENT_SPECS = [
    ("RICE", "Rice", "KG", 200, 500),
    ("OIL", "Cooking Oil", "LTR", 25, 60),
    ("DAL", "Red Lentils", "KG", 80, 200),
    ("ONION", "Onion", "KG", 100, 250),
    ("TOMATO", "Tomato", "KG", 80, 200),
    ("POTATO", "Potato", "KG", 100, 250),
    ("MILK", "Milk", "LTR", 60, 150),
    ("FLOUR", "Wheat Flour", "KG", 80, 200),
    ("SUGAR", "Sugar", "KG", 40, 100),
    ("SALT", "Salt", "KG", 20, 50),
    ("CHILLI", "Chilli Powder", "KG", 8, 20),
    ("TAMARIND", "Tamarind", "KG", 10, 25),
    ("POHA", "Flattened Rice", "KG", 40, 100),
    ("GRAM", "Green Gram", "KG", 50, 120),
]
for code, name, unit_code, reorder, maximum in INGREDIENT_SPECS:
    if by_code(ingredients, code):
        bucket(SKIPPED, "ingredient")
        continue
    row = post(
        "/masters/ingredients",
        {
            "name": name,
            "code": code,
            "category_id": category_id["STAPLE"],
            "base_unit_id": unit_id[unit_code],
            "purchase_unit_id": unit_id[unit_code],
            "minimum_stock": reorder / 2,
            "reorder_level": reorder,
            "maximum_stock": maximum,
            "standard_cost": 45 if unit_code == "KG" else 60,
            "is_active": True,
        },
        "ingredient",
    )
    ingredients.append(row)
ingredient_by_code = {row["code"]: row for row in ingredients}


def ing(code: str) -> str:
    return ingredient_by_code[code]["id"]


def qty_line(code: str, quantity: float, notes: str | None = None) -> dict[str, Any]:
    row = ingredient_by_code[code]
    return {
        "ingredient_id": row["id"],
        "unit_id": unit_id[row["base_unit_code"]] if row.get("base_unit_code") in unit_id else row["base_unit_id"],
        "quantity": quantity,
        "preparation_notes": notes,
    }


# ─── Recipes ──────────────────────────────────────────────────────────────────
RECIPE_SPECS = [
    (
        "SEED-POHA",
        "Poha Breakfast",
        "BREAKFAST",
        100,
        [("POHA", 12), ("ONION", 3), ("POTATO", 4), ("OIL", 1.5)],
    ),
    (
        "SEED-BIRYANI",
        "Vegetable Biryani",
        "MAIN",
        100,
        [("RICE", 15), ("ONION", 5), ("POTATO", 6), ("TOMATO", 4), ("OIL", 2)],
    ),
    (
        "SEED-RASAM",
        "Tomato Rasam",
        "MAIN",
        100,
        [("TOMATO", 8), ("DAL", 3), ("TAMARIND", 1), ("CHILLI", 0.5), ("SALT", 0.5)],
    ),
    (
        "SEED-HALWA",
        "Wheat Halwa",
        "SWEET",
        100,
        [("FLOUR", 6), ("SUGAR", 8), ("MILK", 8), ("OIL", 1)],
    ),
]
for code, name, category, servings, lines in RECIPE_SPECS:
    if by_code(recipes, code):
        bucket(SKIPPED, "recipe")
        continue
    row = post(
        "/recipes",
        {
            "name": name,
            "code": code,
            "category": category,
            "base_servings": servings,
            "description": f"Standard hostel recipe for {servings} servings",
            "effective_from": d(-30),
            "ingredients": [qty_line(ingredient_code, quantity) for ingredient_code, quantity in lines],
        },
        "recipe",
    )
    recipes.append(row)
recipe_by_code = {row["code"]: row for row in recipes}


# ─── Members ──────────────────────────────────────────────────────────────────
existing_codes = {row["member_code"] for row in members}
first_names = [
    "Arjun", "Divya", "Kiran", "Lakshmi", "Manish", "Naveen", "Priya", "Rahul",
    "Sai", "Teja", "Vishnu", "Yaswanth", "Anusha", "Bharath", "Chaitanya", "Deepika",
]
for hostel_index, hostel_id in enumerate((h1, h2), start=1):
    for index in range(12):
        code = f"SEED-{hostel_index:02d}-{index + 1:03d}"
        if code in existing_codes:
            bucket(SKIPPED, "member")
            continue
        post(
            "/members",
            {
                "hostel_id": hostel_id,
                "full_name": f"{first_names[index]} Kumar",
                "member_code": code,
                "member_type": "STUDENT",
                "joined_on": d(-90),
                "breakfast_enabled": index % 5 != 0,
                "lunch_enabled": True,
                "dinner_enabled": index % 7 != 0,
                "is_active": True,
                "notes": "Seeded hostel member",
            },
            "member",
        )

# ─── Meal counts ──────────────────────────────────────────────────────────────
count_keys = {
    (row["hostel_id"], row["count_date"], row["meal_type"]) for row in meal_counts
}
for offset in range(-7, 1):
    day = d(offset)
    for hostel_id, base in ((h1, 18), (h2, 12)):
        for meal_index, meal in enumerate(("BREAKFAST", "LUNCH", "DINNER")):
            if (hostel_id, day, meal) in count_keys:
                if offset != 0:
                    bucket(SKIPPED, "meal count")
                    continue
                # Today's counts are not historical; refresh them so dashboard
                # totals reflect the seeded member list even after a rerun.
            expected = base - (2 if meal == "BREAKFAST" else 0)
            confirmed = expected - (offset % 3) if offset < 0 else None
            post(
                "/meal-counts",
                {
                    "hostel_id": hostel_id,
                    "count_date": day,
                    "meal_type": meal,
                    "expected_count": expected,
                    "confirmed_count": confirmed,
                    "status": "CONFIRMED" if offset < 0 else "DRAFT",
                    "notes": "Generated from seeded member list",
                },
                "meal count",
            )

# ─── Weekly menus for hostel 1 ────────────────────────────────────────────────
menu_keys = {(row["hostel_id"], row["day_of_week"], row["meal_type"]) for row in menus}
menu_recipe_codes = {
    "BREAKFAST": ["SEED-POHA"],
    "LUNCH": ["SEED-BIRYANI", "SEED-RASAM"],
    "DINNER": ["SEED-RASAM", "SEED-BIRYANI"],
}
for day_of_week in range(7):
    for meal in ("BREAKFAST", "LUNCH", "DINNER"):
        if (h1, day_of_week, meal) in menu_keys:
            bucket(SKIPPED, "menu")
            continue
        row = post(
            "/menus",
            {
                "hostel_id": h1,
                "name": f"Hostel 1 {meal.title()} — Menu {day_of_week + 1}",
                "day_of_week": day_of_week,
                "meal_type": meal,
                "is_active": True,
            },
            "menu",
        )
        for order, code in enumerate(menu_recipe_codes[meal], start=1):
            if code in recipe_by_code:
                post(
                    f"/menus/{row['id']}/items",
                    {"recipe_id": recipe_by_code[code]["id"], "display_order": order},
                    "menu item",
                )

# ─── Meal plans with requirements and approvals ───────────────────────────────
plan_keys = {(row["hostel_id"], row["plan_date"], row["meal_type"]) for row in plans}
for offset in range(-5, 1):
    day = d(offset)
    for meal in ("LUNCH", "DINNER"):
        if (h1, day, meal) in plan_keys:
            bucket(SKIPPED, "meal plan")
            continue
        eligible = [
            row["id"]
            for row in recipes
            if row.get("current_version")
            and row["current_version"]["effective_from"] <= day
        ]
        if len(eligible) < 2:
            eligible = [row["id"] for row in recipes if row.get("current_version")]
        plan = post(
            "/meal-plans",
            {
                "hostel_id": h1,
                "stock_location_id": kitchen_id,
                "plan_date": day,
                "meal_type": meal,
                "expected_count": 18 if meal == "LUNCH" else 16,
                "preparation_allowance_pct": 5,
                "notes": "Seeded daily plan",
                "items": [
                    {"recipe_id": eligible[index % len(eligible)], "display_order": index + 1}
                    for index in range(2)
                ],
            },
            "meal plan",
        )
        post(f"/meal-plans/{plan['id']}/generate-requirements", {}, "requirements")
        if offset < 0:
            post(f"/meal-plans/{plan['id']}/approve", {}, "meal plan approval")

# ─── Purchase, receipt and stock movement ─────────────────────────────────────
receipt_numbers = {row.get("receipt_number") for row in receipts}
receipt_number = "SEED-RCP-001"
if receipt_number not in receipt_numbers:
    receipt_items = [
        ("RICE", "KG", 150, 55),
        ("OIL", "LTR", 60, 130),
        ("DAL", "KG", 90, 90),
        ("ONION", "KG", 120, 35),
        ("TOMATO", "KG", 90, 40),
        ("POTATO", "KG", 110, 30),
        ("POHA", "KG", 50, 45),
        ("GRAM", "KG", 60, 85),
    ]
    receipt = post(
        "/receipts",
        {
            "stock_location_id": kitchen_id,
            "supplier_id": supplier_id,
            "receipt_number": receipt_number,
            "receipt_date": d(-1),
            "invoice_number": "SEED-INV-001",
            "notes": "Opening stock for seeded hostel kitchen",
            "items": [
                {
                    "ingredient_id": ing(code),
                    "unit_id": unit_id[unit],
                    "batch_number": f"SEED-{code}",
                    "quantity": quantity,
                    "unit_cost": cost,
                }
                for code, unit, quantity, cost in receipt_items
            ],
        },
        "receipt",
    )
    post(f"/receipts/{receipt['id']}/approve", {}, "receipt approval")

purchase_plans = get("/purchase-plans")
if not any(row["status"] in ("DRAFT", "SUBMITTED") for row in purchase_plans):
    try:
        post(
            "/purchase-plans/from-shortages",
            {"plan_date": d(0), "hostel_id": h1},
            "purchase plan",
        )
    except RuntimeError as exc:
        if "NO_SHORTAGES" not in str(exc):
            raise
        bucket(SKIPPED, "purchase plan")

store_receipt_number = "SEED-STORE-001"
if store_receipt_number not in receipt_numbers:
    store_receipt = post(
        "/receipts",
        {
            "stock_location_id": store_id,
            "supplier_id": supplier_id,
            "receipt_number": store_receipt_number,
            "receipt_date": d(-2),
            "invoice_number": "SEED-STORE-INV-001",
            "notes": "Opening stock for central store",
            "items": [
                {"ingredient_id": ing("SUGAR"), "unit_id": unit_id["KG"], "quantity": 60, "unit_cost": 50},
                {"ingredient_id": ing("SALT"), "unit_id": unit_id["KG"], "quantity": 40, "unit_cost": 20},
                {"ingredient_id": ing("FLOUR"), "unit_id": unit_id["KG"], "quantity": 100, "unit_cost": 45},
            ],
        },
        "receipt",
    )
    post(f"/receipts/{store_receipt['id']}/approve", {}, "receipt approval")

issue_notes = "Seeded transfer from central store to kitchen"
existing_issues = get("/issues")
issue = next((row for row in existing_issues if row.get("notes") == issue_notes), None)
if issue is None:
    issue = post(
        "/issues",
        {
            "hostel_id": h1,
            "issue_date": d(-1),
            "from_location_id": store_id,
            "to_location_id": kitchen_id,
            "notes": issue_notes,
            "items": [
                {"ingredient_id": ing("SUGAR"), "unit_id": unit_id["KG"], "quantity": 40},
                {"ingredient_id": ing("SALT"), "unit_id": unit_id["KG"], "quantity": 20},
                {"ingredient_id": ing("FLOUR"), "unit_id": unit_id["KG"], "quantity": 60},
            ],
        },
        "issue",
    )
if issue["status"] == "DRAFT":
    post(f"/issues/{issue['id']}/post", {}, "issue posting")
else:
    bucket(SKIPPED, "issue posting")

# ─── Consumption and wastage ──────────────────────────────────────────────────
consumption_note = "Seeded daily consumption"
consumption_rows = get("/consumption")
if not any(row.get("notes") == consumption_note for row in consumption_rows):
    for offset in (-3, -2, -1, 0):
        for meal in ("LUNCH", "DINNER"):
            consumption = post(
                "/consumption",
                {
                    "hostel_id": h1,
                    "consumption_date": d(offset),
                    "meal_type": meal,
                    "stock_location_id": kitchen_id,
                    "notes": consumption_note,
                    "items": [
                        {"ingredient_id": ing("RICE"), "unit_id": unit_id["KG"], "quantity": 12},
                        {"ingredient_id": ing("DAL"), "unit_id": unit_id["KG"], "quantity": 5},
                        {"ingredient_id": ing("ONION"), "unit_id": unit_id["KG"], "quantity": 4},
                    ],
                },
                "consumption",
            )
            post(f"/consumption/{consumption['id']}/post", {}, "consumption posting")

            if offset == -3 and meal == "LUNCH":
                post(
                    "/wastage",
                    {
                        "hostel_id": h1,
                        "wastage_date": d(offset),
                        "meal_type": meal,
                        "stock_location_id": kitchen_id,
                        "consumption_id": consumption["id"],
                        "reason": "LEFTOVER",
                        "notes": "Leftover rice recorded against consumption",
                        "items": [
                            {"ingredient_id": ing("RICE"), "unit_id": unit_id["KG"], "quantity": 1.5},
                        ],
                    },
                    "linked wastage",
                )

for reason, code, quantity in (("SPOILAGE", "TOMATO", 2), ("PREPARATION", "ONION", 1.5)):
    note = f"Seeded {reason.lower()} wastage"
    existing = get("/wastage")
    if any(row.get("notes") == note for row in existing):
        bucket(SKIPPED, "wastage")
        continue
    wastage = post(
        "/wastage",
        {
            "hostel_id": h1,
            "wastage_date": d(-1),
            "meal_type": "LUNCH",
            "stock_location_id": kitchen_id,
            "reason": reason,
            "notes": note,
            "items": [
                {"ingredient_id": ing(code), "unit_id": unit_id["KG"], "quantity": quantity},
            ],
        },
        "wastage",
    )
    post(f"/wastage/{wastage['id']}/post", {}, "wastage posting")

print("Kitchen seed complete")
print("Created:", dict(sorted(CREATED.items())))
print("Skipped:", dict(sorted(SKIPPED.items())))
