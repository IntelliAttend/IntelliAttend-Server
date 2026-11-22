"""Hostel kitchen invariants.

Proof points for Phase 2:
  - recipe quantities are scaled per base servings and combined without double
    counting, with a configurable preparation allowance
  - published recipe versions are immutable and generated requirements are
    snapshots, so editing a recipe cannot rewrite a historical plan
  - shortage is MAX(0, required - available)
  - only approved purchase receipts add stock, and every movement has a ledger
    row
  - issues transfer stock between locations; consumption and wastage deduct the
    right quantity exactly once
  - hostel/location scope and tenant isolation fail closed
"""

from datetime import date, timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.database import metadata
from app.models.hostel import (
    Hostel,
    HostelBlock,
    HostelFloor,
    HostelRoom,
    HostelSeat,
    RoomCategory,
)
from app.models.institution import Institution
from app.models.inventory import StockLocation, Supplier, Unit, UnitConversion
from app.models.user import User
from app.modules.kitchen.service import KitchenService

TENANT = "mrcet"
OTHER = "other"
TODAY = date.today()

_TABLES = (
    "institutions",
    "users",
    "hostels",
    "hostel_blocks",
    "hostel_floors",
    "room_categories",
    "hostel_rooms",
    "hostel_seats",
    "stock_locations",
    "units",
    "unit_conversions",
    "suppliers",
    "ingredient_categories",
    "ingredients",
    "ingredient_unit_conversions",
    "hostel_members",
    "daily_meal_counts",
    "menus",
    "menu_items",
    "recipes",
    "recipe_versions",
    "recipe_ingredients",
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


@pytest.fixture
async def kitchen_db(monkeypatch):
    """Isolated kitchen database; service sessions all share this one engine."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [metadata.tables[name] for name in _TABLES]
    async with engine.begin() as conn:
        await conn.run_sync(metadata.create_all, tables=tables)

    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(
        "app.modules.kitchen.service.get_session_factory", lambda: factory
    )

    async with factory() as session:
        session.add_all(
            [
                Institution(id=TENANT, name="MRCET", slug="mrcet"),
                Institution(id=OTHER, name="Other", slug="other"),
                User(id="admin@a", institution_id=TENANT, email="admin@a", role="admin", name="Admin"),
                Hostel(id="h1", institution_id=TENANT, name="Hostel 1", code="H1"),
                Hostel(id="h2", institution_id=TENANT, name="Hostel 2", code="H2"),
                Hostel(id="h-other", institution_id=OTHER, name="Other", code="OH"),
                StockLocation(id="store", institution_id=TENANT, name="Central Store", code="CENTRAL", location_type="STORE"),
                StockLocation(id="kitchen", institution_id=TENANT, name="Main Kitchen", code="KITCHEN", location_type="KITCHEN"),
                StockLocation(id="k-other", institution_id=OTHER, name="Other Kitchen", code="KITCHEN", location_type="KITCHEN"),
                Unit(id="kg", institution_id=TENANT, name="Kilogram", code="KG"),
                Unit(id="g", institution_id=TENANT, name="Gram", code="G"),
                Unit(id="ltr", institution_id=TENANT, name="Litre", code="LTR"),
                UnitConversion(id="g-kg", institution_id=TENANT, from_unit_id="g", to_unit_id="kg", factor=0.001),
                Supplier(id="sup", institution_id=TENANT, name="Supplier", code="SUP"),
            ]
        )
        await session.commit()

    ingredients = {}
    for code, name, unit_id in (
        ("OIL", "Cooking Oil", "kg"),
        ("RICE", "Rice", "kg"),
        ("DAL", "Dal", "kg"),
    ):
        ingredients[code] = await KitchenService.create_ingredient(
            TENANT,
            {"name": name, "code": code, "base_unit_id": unit_id, "purchase_unit_id": unit_id},
        )

    recipe_a = await KitchenService.create_recipe(
        TENANT,
        None,
        {
            "name": "Rice",
            "code": "R-RICE",
            "base_servings": 100,
            "ingredients": [
                {"ingredient_id": ingredients["RICE"]["id"], "unit_id": "kg", "quantity": 10},
                {"ingredient_id": ingredients["OIL"]["id"], "unit_id": "kg", "quantity": 2},
            ],
        },
    )
    recipe_b = await KitchenService.create_recipe(
        TENANT,
        None,
        {
            "name": "Dal",
            "code": "R-DAL",
            "base_servings": 50,
            "ingredients": [
                {"ingredient_id": ingredients["DAL"]["id"], "unit_id": "kg", "quantity": 4},
                {"ingredient_id": ingredients["OIL"]["id"], "unit_id": "g", "quantity": 500},
            ],
        },
    )

    yield {
        "factory": factory,
        "ingredients": ingredients,
        "recipes": {"a": recipe_a, "b": recipe_b},
    }

    await engine.dispose()


async def _plan(kitchen_db, *, expected=100, allowance=10, plan_date=TODAY):
    return await KitchenService.create_meal_plan(
        TENANT,
        None,
        None,
        "admin@a",
        {
            "hostel_id": "h1",
            "plan_date": plan_date,
            "meal_type": "LUNCH",
            "expected_count": expected,
            "preparation_allowance_pct": allowance,
            "stock_location_id": "kitchen",
            "items": [
                {"recipe_id": kitchen_db["recipes"]["a"]["id"], "display_order": 1},
                {"recipe_id": kitchen_db["recipes"]["b"]["id"], "display_order": 2},
            ],
        },
    )


async def _requirement(kitchen_db, plan_id, code):
    plan = await KitchenService.get_meal_plan(TENANT, plan_id)
    ingredient_id = kitchen_db["ingredients"][code]["id"]
    return next(row for row in plan["requirements"] if row["ingredient_id"] == ingredient_id)


async def _stock(kitchen_db, location_id, code):
    rows = await KitchenService.list_stock(
        TENANT,
        None,
        location_id=location_id,
        ingredient_id=kitchen_db["ingredients"][code]["id"],
    )
    return sum(row["quantity"] for row in rows)


async def _receipt(kitchen_db, code, quantity, *, location="kitchen", number=None):
    return await KitchenService.create_receipt(
        TENANT,
        None,
        "admin@a",
        {
            "stock_location_id": location,
            "supplier_id": "sup",
            "receipt_date": TODAY,
            "receipt_number": number,
            "items": [
                {
                    "ingredient_id": kitchen_db["ingredients"][code]["id"],
                    "unit_id": "kg",
                    "batch_number": f"B-{code}",
                    "quantity": quantity,
                    "unit_cost": 10,
                }
            ],
        },
    )


async def test_requirements_combine_shared_ingredients_with_allowance(kitchen_db) -> None:
    plan = await _plan(kitchen_db)
    requirements = await KitchenService.generate_requirements(TENANT, None, "admin@a", plan["id"])
    oil = next(row for row in requirements if row["ingredient_name"] == "Cooking Oil")

    # (2 kg / 100) * 100 + (0.5 kg / 50) * 100 = 3 kg, then +10% allowance.
    assert oil["required_qty"] == pytest.approx(3.3)
    assert len(oil["calculation"]["sources"]) == 2
    assert {source["base_servings"] for source in oil["calculation"]["sources"]} == {100.0, 50.0}
    assert all(source["recipe_version_id"] for source in oil["calculation"]["sources"])


async def test_requirements_are_frozen_when_a_new_recipe_version_is_published(kitchen_db) -> None:
    plan = await _plan(kitchen_db)
    await KitchenService.generate_requirements(TENANT, None, "admin@a", plan["id"])
    before = await _requirement(kitchen_db, plan["id"], "OIL")

    new_date = TODAY + timedelta(days=1)
    version = await KitchenService.create_recipe_version(
        TENANT,
        "admin@a",
        kitchen_db["recipes"]["a"]["id"],
        {
            "effective_from": new_date,
            "publish": True,
            "ingredients": [
                {"ingredient_id": kitchen_db["ingredients"]["OIL"]["id"], "unit_id": "kg", "quantity": 20},
            ],
        },
    )
    assert version["status"] == "PUBLISHED"

    # Historical rows and the stored version reference do not change.
    after = await _requirement(kitchen_db, plan["id"], "OIL")
    assert after["required_qty"] == before["required_qty"]
    assert after["calculation"]["sources"][0]["version_no"] == 1

    new_plan = await _plan(kitchen_db, plan_date=new_date)
    await KitchenService.generate_requirements(TENANT, None, "admin@a", new_plan["id"])
    latest = await _requirement(kitchen_db, new_plan["id"], "OIL")
    assert latest["required_qty"] > before["required_qty"]
    assert latest["calculation"]["sources"][0]["version_no"] == 2


async def test_shortage_is_max_zero_and_only_approved_receipts_add_stock(kitchen_db) -> None:
    plan = await _plan(kitchen_db)
    await KitchenService.generate_requirements(TENANT, None, "admin@a", plan["id"])
    before = await _requirement(kitchen_db, plan["id"], "OIL")
    assert before["available_qty"] == 0
    assert before["shortage_qty"] == before["required_qty"]

    receipt = await _receipt(kitchen_db, "OIL", 10, number="PR-DRAFT")
    assert receipt["status"] == "DRAFT"
    assert await _stock(kitchen_db, "kitchen", "OIL") == 0
    assert await KitchenService.list_stock_ledger(TENANT, None) == []

    await KitchenService.approve_receipt(TENANT, None, "admin@a", receipt["id"])
    assert await _stock(kitchen_db, "kitchen", "OIL") == 10
    ledger = await KitchenService.list_stock_ledger(TENANT, None)
    assert [row["movement_type"] for row in ledger] == ["PURCHASE_RECEIPT"]
    assert ledger[0]["balance_after"] == 10

    # Regenerating the same draft plan recomputes shortage from current stock.
    await KitchenService.generate_requirements(TENANT, None, "admin@a", plan["id"])
    after = await _requirement(kitchen_db, plan["id"], "OIL")
    assert after["available_qty"] == 10
    assert after["shortage_qty"] == 0


async def test_issue_moves_stock_and_writes_a_ledger_row_per_side(kitchen_db) -> None:
    source = await _receipt(kitchen_db, "RICE", 20, location="store", number="PR-STORE")
    await KitchenService.approve_receipt(TENANT, None, "admin@a", source["id"])

    issue = await KitchenService.create_issue(
        TENANT,
        None,
        None,
        "admin@a",
        {
            "hostel_id": "h1",
            "issue_date": TODAY,
            "from_location_id": "store",
            "to_location_id": "kitchen",
            "items": [
                {"ingredient_id": kitchen_db["ingredients"]["RICE"]["id"], "unit_id": "kg", "quantity": 5},
            ],
        },
    )
    assert issue["status"] == "DRAFT"
    await KitchenService.post_issue(TENANT, None, "admin@a", issue["id"])

    assert await _stock(kitchen_db, "store", "RICE") == 15
    assert await _stock(kitchen_db, "kitchen", "RICE") == 5
    movements = [row["movement_type"] for row in await KitchenService.list_stock_ledger(TENANT, None)]
    assert sorted(movements) == ["ISSUE_IN", "ISSUE_OUT", "PURCHASE_RECEIPT"]

    with pytest.raises(ValueError, match="ISSUE_ALREADY_POSTED"):
        await KitchenService.post_issue(TENANT, None, "admin@a", issue["id"])


async def test_consumption_and_wastage_deduct_exactly_once(kitchen_db) -> None:
    receipt = await _receipt(kitchen_db, "RICE", 10, number="PR-CONSUME")
    await KitchenService.approve_receipt(TENANT, None, "admin@a", receipt["id"])

    consumption = await KitchenService.create_consumption(
        TENANT,
        None,
        None,
        "admin@a",
        {
            "hostel_id": "h1",
            "consumption_date": TODAY,
            "meal_type": "LUNCH",
            "stock_location_id": "kitchen",
            "items": [
                {"ingredient_id": kitchen_db["ingredients"]["RICE"]["id"], "unit_id": "kg", "quantity": 2},
            ],
        },
    )
    await KitchenService.post_consumption(TENANT, None, "admin@a", consumption["id"])
    assert await _stock(kitchen_db, "kitchen", "RICE") == 8

    linked = await KitchenService.create_wastage(
        TENANT,
        None,
        None,
        "admin@a",
        {
            "hostel_id": "h1",
            "wastage_date": TODAY,
            "meal_type": "LUNCH",
            "stock_location_id": "kitchen",
            "consumption_id": consumption["id"],
            "reason": "LEFTOVER",
            "items": [
                {"ingredient_id": kitchen_db["ingredients"]["RICE"]["id"], "unit_id": "kg", "quantity": 1},
            ],
        },
    )
    assert linked["status"] == "POSTED"
    assert await _stock(kitchen_db, "kitchen", "RICE") == 8
    with pytest.raises(ValueError, match="LINKED_WASTAGE_ALREADY_POSTED"):
        await KitchenService.post_wastage(TENANT, None, "admin@a", linked["id"])

    wastage = await KitchenService.create_wastage(
        TENANT,
        None,
        None,
        "admin@a",
        {
            "hostel_id": "h1",
            "wastage_date": TODAY,
            "meal_type": "LUNCH",
            "stock_location_id": "kitchen",
            "reason": "PREPARATION",
            "items": [
                {"ingredient_id": kitchen_db["ingredients"]["RICE"]["id"], "unit_id": "kg", "quantity": 1},
            ],
        },
    )
    await KitchenService.post_wastage(TENANT, None, "admin@a", wastage["id"])
    assert await _stock(kitchen_db, "kitchen", "RICE") == 7
    movements = [row["movement_type"] for row in await KitchenService.list_stock_ledger(TENANT, None)]
    assert movements.count("CONSUMPTION") == 1
    assert movements.count("WASTAGE") == 1

    with pytest.raises(ValueError, match="INSUFFICIENT_STOCK"):
        oversized = await KitchenService.create_wastage(
            TENANT,
            None,
            None,
            "admin@a",
            {
                "hostel_id": "h1",
                "wastage_date": TODAY,
                "meal_type": "LUNCH",
                "reason": "SPOILAGE",
                "items": [
                    {"ingredient_id": kitchen_db["ingredients"]["RICE"]["id"], "unit_id": "kg", "quantity": 100},
                ],
            },
        )
        await KitchenService.post_wastage(TENANT, None, "admin@a", oversized["id"])


async def test_scope_and_tenant_isolation_fail_closed(kitchen_db) -> None:
    with pytest.raises(ValueError, match="HOSTEL_SCOPE_DENIED"):
        await KitchenService.create_meal_plan(
            TENANT,
            "h1",
            None,
            "admin@a",
            {"hostel_id": "h2", "plan_date": TODAY, "meal_type": "LUNCH", "expected_count": 1},
        )
    with pytest.raises(ValueError, match="LOCATION_SCOPE_DENIED"):
        await KitchenService.create_receipt(
            TENANT,
            "kitchen",
            "admin@a",
            {
                "stock_location_id": "store",
                "supplier_id": "sup",
                "receipt_date": TODAY,
                "items": [],
            },
        )

    assert await KitchenService.list_meal_plans(OTHER, None) == []
    assert await KitchenService.list_recipes(OTHER) == []
    assert await KitchenService.list_stock(OTHER, None) == []
    assert await KitchenService.list_stock_ledger(OTHER, None) == []
