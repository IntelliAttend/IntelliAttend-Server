"""Hostel joining plans: snapshots, stock deduction and purchase invariants."""

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models import (
    Base,
    Hostel,
    HostelAllocation,
    HostelBlock,
    HostelFloor,
    HostelItem,
    HostelItemInventory,
    HostelPlan,
    HostelPlanItem,
    HostelPlanPurchase,
    HostelPlanPurchaseItem,
    HostelRoom,
    HostelSeat,
    Institution,
    RoomCategory,
    User,
)
from app.modules.hostel.plans_service import HostelPlanService

_TENANT = "mrcet"


@pytest.fixture
async def plans_db(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [
        Institution.__table__,
        User.__table__,
        Hostel.__table__,
        HostelBlock.__table__,
        HostelFloor.__table__,
        RoomCategory.__table__,
        HostelRoom.__table__,
        HostelSeat.__table__,
        HostelAllocation.__table__,
        HostelItem.__table__,
        HostelItemInventory.__table__,
        HostelPlan.__table__,
        HostelPlanItem.__table__,
        HostelPlanPurchase.__table__,
        HostelPlanPurchaseItem.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables)

    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("app.modules.hostel.plans_service.get_session_factory", lambda: factory)

    async with factory() as session:
        session.add_all(
            [
                Institution(id=_TENANT, name="MRCET", slug="mrcet"),
                User(id="student-1", institution_id=_TENANT, email="s1@test", role="student", name="Student One"),
                Hostel(id="h1", institution_id=_TENANT, name="Hostel 1", code="H1"),
                HostelBlock(id="b1", institution_id=_TENANT, hostel_id="h1", name="Block A", code="A"),
                HostelFloor(id="f1", institution_id=_TENANT, hostel_id="h1", block_id="b1", floor_number=1),
                RoomCategory(id="c1", institution_id=_TENANT, hostel_id="h1", name="Double", code="DBL"),
                HostelRoom(
                    id="r1", institution_id=_TENANT, hostel_id="h1", block_id="b1",
                    floor_id="f1", category_id="c1", room_number="101", capacity=2,
                ),
                HostelSeat(id="s1", institution_id=_TENANT, hostel_id="h1", room_id="r1", seat_code="S1", seat_number=1),
                HostelAllocation(id="a1", institution_id=_TENANT, hostel_id="h1", seat_id="s1", student_id="student-1"),
                HostelItem(id="i-pillow", institution_id=_TENANT, hostel_id="h1", name="Pillow", code="PILLOW", category="BEDDING", unit="PIECE"),
                HostelItem(id="i-soap", institution_id=_TENANT, hostel_id="h1", name="Soap", code="SOAP", category="PERSONAL_CARE", unit="PIECE"),
                HostelItemInventory(id="inv-1", institution_id=_TENANT, hostel_id="h1", item_id="i-pillow", quantity_on_hand=2, reorder_level=1),
                HostelItemInventory(id="inv-2", institution_id=_TENANT, hostel_id="h1", item_id="i-soap", quantity_on_hand=5, reorder_level=2),
                HostelPlan(
                    id="p1", institution_id=_TENANT, hostel_id="h1", name="Bedding Package",
                    code="BEDDING", description="Pillow and soap", price="100.00", sort_order=1,
                ),
                HostelPlanItem(id="pi1", institution_id=_TENANT, hostel_id="h1", plan_id="p1", item_id="i-pillow", quantity=1),
                HostelPlanItem(id="pi2", institution_id=_TENANT, hostel_id="h1", plan_id="p1", item_id="i-soap", quantity=2),
            ]
        )
        await session.commit()

    yield factory
    await engine.dispose()


async def test_purchase_snapshots_and_deducts_stock(plans_db) -> None:
    purchase = await HostelPlanService.purchase(_TENANT, "h1", {"allocation_id": "a1", "plan_id": "p1"})

    assert purchase["plan_name"] == "Bedding Package"
    assert purchase["plan_price"] == 100.0
    assert purchase["student_id"] == "student-1"
    assert {line["item_code"] for line in purchase["items"]} == {"PILLOW", "SOAP"}

    inventory = await HostelPlanService.list_inventory(_TENANT, "h1")
    stock = {row["item_code"]: row["quantity_on_hand"] for row in inventory}
    assert stock == {"PILLOW": 1, "SOAP": 3}

    # Later edits must not rewrite the purchase history.
    await HostelPlanService.update_plan(_TENANT, "h1", "p1", {"name": "New Name", "price": 999})
    history = await HostelPlanService.list_purchases(_TENANT, "h1")
    assert history[0]["plan_name"] == "Bedding Package"
    assert history[0]["plan_price"] == 100.0


async def test_duplicate_purchase_is_prevented(plans_db) -> None:
    await HostelPlanService.purchase(_TENANT, "h1", {"allocation_id": "a1", "plan_id": "p1"})
    with pytest.raises(ValueError, match="DUPLICATE_PLAN_PURCHASE"):
        await HostelPlanService.purchase(_TENANT, "h1", {"allocation_id": "a1", "plan_id": "p1"})


async def test_insufficient_stock_prevents_purchase(plans_db) -> None:
    factory = plans_db
    async with factory() as session:
        stock = await session.get(HostelItemInventory, "inv-1")
        stock.quantity_on_hand = 0
        await session.commit()

    with pytest.raises(ValueError, match="INSUFFICIENT_STOCK:Pillow"):
        await HostelPlanService.purchase(_TENANT, "h1", {"allocation_id": "a1", "plan_id": "p1"})

    purchases = await HostelPlanService.list_purchases(_TENANT, "h1")
    assert purchases == []


async def test_reports_reflect_plan_sales_and_consumption(plans_db) -> None:
    await HostelPlanService.purchase(_TENANT, "h1", {"allocation_id": "a1", "plan_id": "p1"})

    report = await HostelPlanService.plan_report(_TENANT, "h1")
    assert report["total_students"] == 1
    assert report["total_sales"] == 1
    assert report["total_revenue"] == 100.0

    inventory = await HostelPlanService.inventory_report(_TENANT, "h1")
    consumed = {row["item_code"]: row["consumed"] for row in inventory["items"]}
    assert consumed == {"PILLOW": 1, "SOAP": 2}
