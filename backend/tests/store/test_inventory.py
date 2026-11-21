"""Store inventory invariants.

Proof points for Phase 3/4:
  - every movement appends one ledger row and updates the balance atomically
  - weighted-average cost is recomputed on receipts
  - insufficient stock and over-returns fail before commit
  - unit conversion is tenant-scoped and reversible
  - store-keeper scope and tenant id confine every read/write
  - per-operation capability gate fails closed
"""

from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.authorization import AuthContext
from app.core.tenancy.capabilities import Capability
from app.models import (
    Base,
    Institution,
    Item,
    ItemCategory,
    ItemSubcategory,
    MaterialIndent,
    MaterialIndentItem,
    Purchase,
    PurchaseItem,
    PurchaseReturn,
    PurchaseReturnItem,
    Sale,
    SaleItem,
    SalesReturn,
    SalesReturnItem,
    StockAdjustment,
    StockAdjustmentItem,
    StockBalance,
    StockBatch,
    StockLocation,
    StockOpening,
    StockTransaction,
    Supplier,
    Unit,
    UnitConversion,
    User,
)
from app.modules.store.schemas import MasterWrite
from app.modules.store.service import StoreService

_TENANT_A = "mrcet"
_TENANT_B = "other"
_LOC_A1 = "loc-a1"
_LOC_A2 = "loc-a2"
_LOC_B = "loc-b"

_TABLES = [
    Institution.__table__,
    User.__table__,
    StockLocation.__table__,
    ItemCategory.__table__,
    ItemSubcategory.__table__,
    Unit.__table__,
    UnitConversion.__table__,
    Supplier.__table__,
    Item.__table__,
    StockBatch.__table__,
    StockBalance.__table__,
    StockTransaction.__table__,
    StockOpening.__table__,
    Purchase.__table__,
    PurchaseItem.__table__,
    PurchaseReturn.__table__,
    PurchaseReturnItem.__table__,
    Sale.__table__,
    SaleItem.__table__,
    SalesReturn.__table__,
    SalesReturnItem.__table__,
    StockAdjustment.__table__,
    StockAdjustmentItem.__table__,
    MaterialIndent.__table__,
    MaterialIndentItem.__table__,
]


@pytest.fixture
async def store_db(monkeypatch):
    """Isolated in-memory DB with two tenants and three stock locations."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=_TABLES)

    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("app.modules.store.service.get_session_factory", lambda: factory)

    async with factory() as session:
        session.add_all(
            [
                Institution(id=_TENANT_A, name="MRCET", slug="mrcet"),
                Institution(id=_TENANT_B, name="Other", slug="other"),
                User(
                    id="keeper@a",
                    institution_id=_TENANT_A,
                    email="keeper@a",
                    role="faculty",
                    name="Keeper",
                ),
                User(
                    id="admin@a",
                    institution_id=_TENANT_A,
                    email="admin@a",
                    role="admin",
                    name="Admin",
                ),
                StockLocation(id=_LOC_A1, institution_id=_TENANT_A, name="Central", code="CENT"),
                StockLocation(id=_LOC_A2, institution_id=_TENANT_A, name="Block", code="BLK"),
                StockLocation(id=_LOC_B, institution_id=_TENANT_B, name="Other", code="OTH"),
                Unit(id="pcs", institution_id=_TENANT_A, name="Pieces", code="PCS"),
                Unit(id="box", institution_id=_TENANT_A, name="Box", code="BOX"),
                Unit(id="unit-b", institution_id=_TENANT_B, name="Other", code="OTH"),
                UnitConversion(
                    id="conv-a",
                    institution_id=_TENANT_A,
                    from_unit_id="pcs",
                    to_unit_id="box",
                    factor="0.100000",
                ),
                ItemCategory(id="cat-a", institution_id=_TENANT_A, name="Stationery", code="STA"),
                ItemCategory(id="cat-b", institution_id=_TENANT_B, name="Other", code="OTH"),
                Supplier(id="sup-a", institution_id=_TENANT_A, name="Supplier A", code="SUPA"),
                Item(
                    id="item-a",
                    institution_id=_TENANT_A,
                    category_id="cat-a",
                    unit_id="pcs",
                    name="Notebook",
                    code="NB001",
                    purchase_price="10",
                    sale_price="12",
                    minimum_qty="10",
                    maximum_qty="100",
                    reorder_level="15",
                ),
                Item(
                    id="item-a2",
                    institution_id=_TENANT_A,
                    category_id="cat-a",
                    unit_id="pcs",
                    name="Pen",
                    code="PN001",
                    purchase_price="5",
                    sale_price="7",
                    minimum_qty="5",
                    reorder_level="8",
                ),
                Item(
                    id="item-b",
                    institution_id=_TENANT_B,
                    category_id="cat-b",
                    unit_id="unit-b",
                    name="Other Item",
                    code="OTH001",
                    purchase_price="2",
                    sale_price="3",
                ),
                StockBatch(id="batch-item-a", institution_id=_TENANT_A, item_id="item-a", batch_number="DEFAULT"),
                StockBatch(id="batch-item-a2", institution_id=_TENANT_A, item_id="item-a2", batch_number="DEFAULT"),
            ]
        )
        await session.commit()

    yield factory

    await engine.dispose()


def _purchase(item_id="item-a", quantity=10, cost="10", number=None):
    return {
        "stock_location_id": _LOC_A1,
        "supplier_id": "sup-a",
        "purchase_number": number,
        "purchase_date": date(2026, 11, 21),
        "items": [
            {
                "item_id": item_id,
                "quantity": quantity,
                "unit_cost": cost,
            }
        ],
    }


def _sale(item_id="item-a", quantity=3, price="12", number=None):
    return {
        "stock_location_id": _LOC_A1,
        "sale_number": number,
        "sale_date": date(2026, 11, 21),
        "department": "CSE",
        "items": [{"item_id": item_id, "quantity": quantity, "unit_price": price}],
    }


async def test_purchase_appends_ledger_and_recomputes_average_cost(store_db) -> None:
    await StoreService.create_purchase(_TENANT_A, _LOC_A1, "keeper@a", _purchase(number="P-1"))
    await StoreService.create_purchase(
        _TENANT_A, _LOC_A1, "keeper@a", _purchase(quantity=10, cost="20", number="P-2")
    )

    rows = await StoreService.current_stock(_TENANT_A, _LOC_A1)
    row = next(row for row in rows if row["item_id"] == "item-a")
    assert row["purchased_qty"] == 20.0
    assert row["available_qty"] == 20.0
    assert row["average_cost"] == 15.0
    assert row["stock_value"] == 300.0

    ledger = await StoreService.ledger(
        _TENANT_A, _LOC_A1, item_id="item-a", transaction_type="PURCHASE"
    )
    assert [entry["balance_after"] for entry in ledger] == [20.0, 10.0]
    assert all(entry["quantity"] == 10.0 for entry in ledger)


async def test_sale_rejects_insufficient_stock_and_return_restores(store_db) -> None:
    await StoreService.create_purchase(
        _TENANT_A, _LOC_A1, "keeper@a", _purchase(quantity=5, number="P-SALE")
    )
    with pytest.raises(ValueError, match="INSUFFICIENT_STOCK"):
        await StoreService.create_sale(
            _TENANT_A, _LOC_A1, "keeper@a", _sale(quantity=7, number="S-FAIL")
        )

    sale = await StoreService.create_sale(
        _TENANT_A, _LOC_A1, "keeper@a", _sale(quantity=3, number="S-1")
    )
    detail = await StoreService.get_sale(_TENANT_A, _LOC_A1, sale["id"])
    sale_item_id = detail["items"][0]["id"]
    row = (await StoreService.current_stock(_TENANT_A, _LOC_A1))[0]
    assert row["available_qty"] == 2.0
    assert row["sold_qty"] == 3.0

    with pytest.raises(ValueError, match="RETURN_QUANTITY_EXCEEDED"):
        await StoreService.create_sale_return(
            _TENANT_A,
            _LOC_A1,
            "keeper@a",
            sale["id"],
            {
                "return_number": "SR-BAD",
                "return_date": date(2026, 11, 21),
                "items": [{"sale_item_id": sale_item_id, "quantity": 4}],
            },
        )

    await StoreService.create_sale_return(
        _TENANT_A,
        _LOC_A1,
        "keeper@a",
        sale["id"],
        {
            "return_number": "SR-1",
            "return_date": date(2026, 11, 21),
            "items": [{"sale_item_id": sale_item_id, "quantity": 2}],
        },
    )
    row = (await StoreService.current_stock(_TENANT_A, _LOC_A1))[0]
    assert row["available_qty"] == 4.0
    assert row["sold_qty"] == 1.0


async def test_purchase_return_cannot_exceed_purchased_quantity(store_db) -> None:
    purchase = await StoreService.create_purchase(
        _TENANT_A, _LOC_A1, "keeper@a", _purchase(quantity=5, number="P-RET")
    )
    detail = await StoreService.get_purchase(_TENANT_A, _LOC_A1, purchase["id"])
    purchase_item_id = detail["items"][0]["id"]

    with pytest.raises(ValueError, match="RETURN_QUANTITY_EXCEEDED"):
        await StoreService.create_purchase_return(
            _TENANT_A,
            _LOC_A1,
            "keeper@a",
            purchase["id"],
            {
                "return_number": "PR-BAD",
                "return_date": date(2026, 11, 21),
                "items": [{"purchase_item_id": purchase_item_id, "quantity": 6}],
            },
        )

    await StoreService.create_purchase_return(
        _TENANT_A,
        _LOC_A1,
        "keeper@a",
        purchase["id"],
        {
            "return_number": "PR-1",
            "return_date": date(2026, 11, 21),
            "items": [{"purchase_item_id": purchase_item_id, "quantity": 2}],
        },
    )
    row = (await StoreService.current_stock(_TENANT_A, _LOC_A1))[0]
    assert row["available_qty"] == 3.0
    assert row["purchased_qty"] == 3.0

    with pytest.raises(ValueError, match="RETURN_QUANTITY_EXCEEDED"):
        await StoreService.create_purchase_return(
            _TENANT_A,
            _LOC_A1,
            "keeper@a",
            purchase["id"],
            {
                "return_number": "PR-2",
                "return_date": date(2026, 11, 21),
                "items": [{"purchase_item_id": purchase_item_id, "quantity": 4}],
            },
        )


async def test_unit_conversion_is_tenant_scoped_and_reversible(store_db) -> None:
    forward = await StoreService.convert_units(_TENANT_A, "pcs", "box", 20)
    assert forward["factor"] == 0.1
    assert forward["converted_quantity"] == 2.0

    inverse = await StoreService.convert_units(_TENANT_A, "box", "pcs", 20)
    assert inverse["converted_quantity"] == 200.0

    same = await StoreService.convert_units(_TENANT_A, "pcs", "pcs", 7)
    assert same["converted_quantity"] == 7.0

    with pytest.raises(ValueError, match="CONVERSION_NOT_FOUND"):
        await StoreService.convert_units(_TENANT_B, "unit-b", "pcs", 1)


async def test_keeper_scope_and_tenant_isolation(store_db) -> None:
    scoped = await StoreService.current_stock(_TENANT_A, _LOC_A1)
    assert all(row["stock_location_id"] == _LOC_A1 for row in scoped)

    with pytest.raises(ValueError, match="LOCATION_SCOPE_DENIED"):
        await StoreService.current_stock(_TENANT_A, _LOC_A1, _LOC_A2)

    with pytest.raises(ValueError, match="LOCATION_SCOPE_DENIED"):
        await StoreService.create_purchase(
            _TENANT_A,
            _LOC_A1,
            "keeper@a",
            {**_purchase(number="P-X"), "stock_location_id": _LOC_A2},
        )

    items = await StoreService.list_master(_TENANT_A, "items")
    assert {row["id"] for row in items} == {"item-a", "item-a2"}

    other_items = await StoreService.list_master(_TENANT_B, "items")
    assert [row["id"] for row in other_items] == ["item-b"]


async def test_adjustment_and_indent_issue_respect_ledger(store_db) -> None:
    await StoreService.create_purchase(
        _TENANT_A, _LOC_A1, "keeper@a", _purchase(quantity=8, number="P-ADJ")
    )
    await StoreService.create_adjustment(
        _TENANT_A,
        _LOC_A1,
        "keeper@a",
        {
            "stock_location_id": _LOC_A1,
            "adjustment_date": date(2026, 11, 21),
            "adjustment_type": "PHYSICAL_CORRECTION",
            "reason": "Count correction",
            "items": [{"item_id": "item-a", "counted_qty": 10}],
        },
    )
    row = (await StoreService.current_stock(_TENANT_A, _LOC_A1))[0]
    assert row["available_qty"] == 10.0
    assert row["adjustment_qty"] == 2.0

    indent = await StoreService.create_indent(
        _TENANT_A,
        _LOC_A1,
        "keeper@a",
        {
            "stock_location_id": _LOC_A1,
            "department": "CSE",
            "items": [{"item_id": "item-a", "requested_qty": 4}],
        },
    )
    assert indent["status"] == "PENDING"
    assert indent["items"][0]["available_qty"] == 10.0

    approved = await StoreService.approve_indent(_TENANT_A, _LOC_A1, "keeper@a", indent["id"], {})
    assert approved["status"] == "APPROVED"
    assert approved["items"][0]["approved_qty"] == 4.0

    issued = await StoreService.issue_indent(_TENANT_A, _LOC_A1, "keeper@a", indent["id"])
    assert issued["status"] == "ISSUED"
    assert issued["items"][0]["issued_qty"] == 4.0

    row = (await StoreService.current_stock(_TENANT_A, _LOC_A1))[0]
    assert row["available_qty"] == 6.0
    assert row["indent_issued_qty"] == 4.0


async def test_reorder_plan_uses_two_times_minimum_minus_current(store_db) -> None:
    await StoreService.create_purchase(
        _TENANT_A, _LOC_A1, "keeper@a", _purchase(quantity=4, number="P-REORDER")
    )
    plan = await StoreService.reorder_plan(_TENANT_A, _LOC_A1)
    notebook = next(row for row in plan if row["item_id"] == "item-a")
    assert notebook["current_qty"] == 4.0
    assert notebook["minimum_qty"] == 10.0
    assert notebook["suggested_qty"] == 16.0


async def test_capability_dependency_fails_closed(monkeypatch) -> None:
    from app.modules.access.dependencies import require_capability

    async def denied_access(*args, **kwargs):
        return {
            "persona": "store_keeper",
            "hostel_id": None,
            "stock_location_id": _LOC_A1,
            "capabilities": ["store.view", "store.report.view"],
        }

    monkeypatch.setattr(
        "app.modules.access.dependencies.AccessService.my_access", denied_access
    )
    ctx = AuthContext(
        uid="u",
        user_id="keeper@a",
        email="keeper@a",
        name="Keeper",
        role="faculty",
        institution_id=_TENANT_A,
    )
    dependency = require_capability(Capability.STORE_STOCK_POST)

    with pytest.raises(HTTPException) as exc:
        await dependency(ctx)
    assert exc.value.status_code == 403
    assert exc.value.detail["error_code"] == "CAPABILITY_REQUIRED"

    async def allowed_access(*args, **kwargs):
        return {
            "persona": "store_keeper",
            "hostel_id": None,
            "stock_location_id": _LOC_A1,
            "capabilities": ["store.view", "store.stock.post"],
        }

    monkeypatch.setattr(
        "app.modules.access.dependencies.AccessService.my_access", allowed_access
    )
    access = await dependency(ctx)
    assert access.stock_location_id == _LOC_A1
    assert Capability.STORE_STOCK_POST in access.capabilities


async def test_master_update_preserves_fields_omitted_from_payload(store_db) -> None:
    created = await StoreService.create_master(
        _TENANT_A,
        "categories",
        {"name": "Chem", "code": "CHEM", "is_active": False},
    )
    assert created["is_active"] is False

    payload = MasterWrite(name="Chemistry").model_dump(exclude_none=True)
    assert "is_active" not in payload
    assert "code" not in payload

    updated = await StoreService.update_master(
        _TENANT_A, "categories", created["id"], payload
    )
    assert updated["name"] == "Chemistry"
    assert updated["code"] == "CHEM"
    assert updated["is_active"] is False
