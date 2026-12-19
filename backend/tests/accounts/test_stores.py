"""Stores: masters, unified documents, stock engine, dashboard and reports.

These tests drive the real service on an in-memory database and prove the
stock invariant: drafts and pending approvals move nothing, posted documents
move exactly their quantity, GRN receipts add only accepted quantities, and
cancellations restore the original state.
"""

from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO

import pytest
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.tenancy.context import tenant_scope
from app.models import (
    AccountsSettings,
    FinancialYear,
    Institution,
    LedgerEntry,
    StockBalance,
    StockLedger,
    StoreDocument,
    Supplier,
    Unit,
    Voucher,
    AcademicTerm,
)
from app.models.base import Base
from app.models.inventory import StockLocation
from app.modules.stores.service import StoresError, StoresService

TENANT = "inst-stores"
OTHER_TENANT = "inst-stores-other"
TODAY = date.today()


async def _setup(monkeypatch):
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(Institution(id=TENANT, name="Stores Test School", slug="stores-test"))
        session.add(AcademicTerm(id="qa-term-TENANT", institution_id=TENANT, code="2026-27-1", name="QA Term", academic_year="2026-27", semester="1", status="active"))
        session.add(Institution(id=OTHER_TENANT, name="Other Stores", slug="other-stores"))
        session.add(AcademicTerm(id="qa-term-OTHER_TENANT", institution_id=OTHER_TENANT, code="2026-27-1", name="QA Term", academic_year="2026-27", semester="1", status="active"))
        session.add(AccountsSettings(institution_id=TENANT))
        session.add(AccountsSettings(institution_id=OTHER_TENANT))
        session.add(
            FinancialYear(
                id="fy-stores", institution_id=TENANT, code="FY2026-27", name="FY 2026-27",
                starts_on=date(TODAY.year - 1, 4, 1) if TODAY.month < 4 else date(TODAY.year, 4, 1),
                ends_on=date(TODAY.year, 3, 31) if TODAY.month < 4 else date(TODAY.year + 1, 3, 31),
            )
        )
        session.add(StockLocation(id="loc-1", institution_id=TENANT, name="Main Store", code="MAIN", location_type="STORE"))
        session.add(StockLocation(id="loc-2", institution_id=TENANT, name="Branch Store", code="BR", location_type="STORE"))
        session.add(Unit(id="unit-1", institution_id=TENANT, name="Pieces", code="PCS"))
        session.add(Supplier(id="sup-1", institution_id=TENANT, name="Book Supplier", code="SUP1"))
        await session.commit()
    monkeypatch.setattr("app.modules.stores.service.get_session_factory", lambda: factory)
    monkeypatch.setattr("app.modules.accounts.service.get_session_factory", lambda: factory)
    with tenant_scope(TENANT, role="admin"):
        category = await StoresService.create_category(TENANT, "actor", {"code": "BOOKS", "name": "Books"})
        item = await StoresService.create_item(
            TENANT, "actor",
            {"code": "NOTEBOOK", "name": "Notebook", "barcode": "NB-001",
             "category_id": category["id"], "unit_id": "unit-1",
             "purchase_price": 40, "selling_price": 60, "reorder_level": 5},
        )
        second = await StoresService.create_item(TENANT, "actor", {"code": "PEN", "name": "Pen"})
    return factory, {"category": category, "item": item, "second": second}


def _payload(ids, doc_type="PURCHASE", **overrides):
    payload = {
        "document_type": doc_type,
        "document_date": TODAY.isoformat(),
        "location_id": "loc-1",
        "payment_mode": "CASH",
        "campus_id": "MAIN",
        "narration": "Test document",
        "items": [{"item_id": ids["item"]["id"], "quantity": 10, "rate": 50, "batch_no": "B1"}],
    }
    payload.update(overrides)
    return payload


async def _create(ids, doc_type="PURCHASE", **overrides):
    return await StoresService.create_document(TENANT, "actor", _payload(ids, doc_type, **overrides))


@pytest.mark.asyncio
async def test_masters_crud_opening_stock_and_validation(monkeypatch):
    _, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        config = await StoresService.config(TENANT)
        assert config["categories"][0]["item_count"] == 1
        assert config["items"][0]["barcode"] == "NB-001"
        assert {row["name"] for row in config["locations"]} == {"Main Store", "Branch Store"}

        with pytest.raises(StoresError) as exc:
            await StoresService.create_category(TENANT, "actor", {"code": "BOOKS", "name": "Dup"})
        assert str(exc.value) == "DUPLICATE_CATEGORY_CODE"
        with pytest.raises(StoresError) as exc:
            await StoresService.create_item(TENANT, "actor", {"code": "NB2", "name": "X", "barcode": "NB-001"})
        assert str(exc.value) == "DUPLICATE_ITEM_CODE"
        with pytest.raises(StoresError) as exc:
            await StoresService.delete_category(TENANT, "actor", ids["category"]["id"])
        assert str(exc.value) == "CATEGORY_IN_USE"

        opened = await StoresService.create_item(
            TENANT, "actor",
            {"code": "CHALK", "name": "Chalk Box", "opening_stock": 25,
             "opening_location_id": "loc-1", "purchase_price": 30},
        )
        stock = await StoresService.stock_overview(TENANT, {"item_id": opened["id"]})
        assert stock["items"][0]["quantity"] == 25.0
        assert stock["items"][0]["value"] == 750.0

        unit = await StoresService.create_unit(TENANT, "actor", {"code": "BOX", "name": "Box"})
        assert unit["code"] == "BOX"
        tax = await StoresService.create_tax_rate(TENANT, "actor", {"name": "GST 5%", "rate": 5})
        assert tax["rate"] == 5.0
        customer = await StoresService.create_customer(TENANT, "actor", {"name": "Asha Rao", "kind": "STUDENT"})
        assert customer["name"] == "Asha Rao"
        location = await StoresService.create_location(TENANT, "actor", {"name": "Annex Store"})
        assert location["name"] == "Annex Store"


@pytest.mark.asyncio
async def test_purchase_posts_stock_and_voucher_with_idempotency(monkeypatch):
    factory, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        document = await _create(ids, party_id="sup-1", party_name="Book Supplier", invoice_no="INV-9")
        assert document["document_no"].startswith("PUR")
        assert document["status"] == "POSTED"
        assert document["invoice_no"] == "INV-9"
        assert document["total_amount"] == 500.0
        assert document["voucher_id"]
        assert document["items"][0]["item_name"] == "Notebook"

        stock = await StoresService.stock_overview(TENANT, {})
        assert stock["items"][0]["quantity"] == 10.0
        assert stock["items"][0]["value"] == 500.0

        replay = await _create(ids, party_id="sup-1", idempotency_key="store-idem-1")
        again = await _create(ids, party_id="sup-1", idempotency_key="store-idem-1")
        assert again["duplicate"] is True
        assert again["id"] == replay["id"]

    async with factory() as session:
        balances = (await session.execute(select(StockBalance))).scalars().all()
        assert len(balances) == 1
        assert balances[0].quantity == Decimal("20.0000")


@pytest.mark.asyncio
async def test_draft_then_submit_posts_stock(monkeypatch):
    _, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        draft = await _create(ids, save_as_draft=True)
        assert draft["status"] == "DRAFT"
        assert draft["voucher_id"] is None
        stock = await StoresService.stock_overview(TENANT, {})
        assert stock["total"] == 0
        submitted = await StoresService.submit_document(TENANT, "actor", draft["id"])
        assert submitted["status"] == "POSTED"
        stock = await StoresService.stock_overview(TENANT, {})
        assert stock["items"][0]["quantity"] == 10.0
        with pytest.raises(StoresError) as exc:
            await StoresService.submit_document(TENANT, "actor", draft["id"])
        assert str(exc.value) == "DOCUMENT_NOT_DRAFT"


@pytest.mark.asyncio
async def test_sale_validation_and_insufficient_stock(monkeypatch):
    _, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        await _create(ids, "PURCHASE")
        sale = await _create(
            ids, "SALE", party_name="Asha", admission_no="ADM-1",
            items=[{"item_id": ids["item"]["id"], "quantity": 4, "rate": 70}],
        )
        assert sale["admission_no"] == "ADM-1"
        assert sale["total_amount"] == 280.0
        stock = await StoresService.stock_overview(TENANT, {})
        assert stock["items"][0]["quantity"] == 6.0
        with pytest.raises(StoresError) as exc:
            await _create(ids, "SALE", items=[{"item_id": ids["item"]["id"], "quantity": 999, "rate": 70}])
        assert str(exc.value) == "INSUFFICIENT_STOCK"
        stock = await StoresService.stock_overview(TENANT, {})
        assert stock["items"][0]["quantity"] == 6.0


@pytest.mark.asyncio
async def test_outward_approval_grn_partial_acceptance_and_cancel(monkeypatch):
    _, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        await _create(ids, "PURCHASE", items=[{"item_id": ids["item"]["id"], "quantity": 10, "rate": 50}])
        outward = await _create(
            ids, "OUTWARD", to_location_id="loc-2", department="Science",
            items=[{"item_id": ids["item"]["id"], "quantity": 4, "rate": 50}],
        )
        assert outward["status"] == "PENDING"
        assert outward["department"] == "Science"
        stock = await StoresService.stock_overview(TENANT, {"location_id": "loc-1"})
        assert stock["items"][0]["quantity"] == 10.0  # nothing issued before approval

        approved = await StoresService.approve_document(TENANT, "actor", outward["id"])
        assert approved["status"] == "POSTED"
        stock = await StoresService.stock_overview(TENANT, {"location_id": "loc-1"})
        assert stock["items"][0]["quantity"] == 6.0

        inwards = await StoresService.list_documents(TENANT, {"document_type": "INWARD"})
        assert inwards["total"] == 1
        inward = inwards["items"][0]
        assert inward["status"] == "PENDING"

        confirmed = await StoresService.confirm_inward(
            TENANT, "actor", inward["id"],
            {"items": [{"line_id": inward["items"][0]["id"], "accepted_qty": 3, "rejected_qty": 1, "damaged_qty": 0}]},
        )
        assert confirmed["status"] == "POSTED"
        assert confirmed["items"][0]["accepted_qty"] == 3.0
        assert confirmed["items"][0]["rejected_qty"] == 1.0
        destination = await StoresService.stock_overview(TENANT, {"location_id": "loc-2"})
        assert destination["items"][0]["quantity"] == 3.0  # GRN accepted only
        with pytest.raises(StoresError) as exc:
            await StoresService.confirm_inward(TENANT, "actor", inward["id"])
        assert str(exc.value) == "INWARD_NOT_PENDING"


@pytest.mark.asyncio
async def test_returns_require_approval_and_validate_quantity(monkeypatch):
    _, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        purchase = await _create(ids, "PURCHASE", items=[{"item_id": ids["item"]["id"], "quantity": 10, "rate": 50}])
        returned = await _create(
            ids, "PURCHASE_RETURN", source_document_id=purchase["id"],
            return_reason="Damaged pages",
            items=[{"item_id": ids["item"]["id"], "quantity": 3, "rate": 50}],
        )
        assert returned["status"] == "PENDING"
        assert returned["return_reason"] == "Damaged pages"
        stock = await StoresService.stock_overview(TENANT, {})
        assert stock["items"][0]["quantity"] == 10.0
        approved = await StoresService.approve_document(TENANT, "actor", returned["id"])
        assert approved["status"] == "POSTED"
        stock = await StoresService.stock_overview(TENANT, {})
        assert stock["items"][0]["quantity"] == 7.0
        with pytest.raises(StoresError) as exc:
            await _create(
                ids, "PURCHASE_RETURN", source_document_id=purchase["id"],
                items=[{"item_id": ids["item"]["id"], "quantity": 8, "rate": 50}],
            )
        assert str(exc.value) == "RETURN_QUANTITY_EXCEEDED"


@pytest.mark.asyncio
async def test_adjustments_and_cancel_reversal(monkeypatch):
    factory, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        purchase = await _create(ids, "PURCHASE", party_id="sup-1")
        adjustment = await _create(
            ids, "ADJUSTMENT", adjustment_type="DECREASE",
            items=[{"item_id": ids["item"]["id"], "quantity": 2, "rate": 40}],
        )
        stock = await StoresService.stock_overview(TENANT, {})
        assert stock["items"][0]["quantity"] == 8.0
        with pytest.raises(StoresError) as exc:
            await _create(ids, "ADJUSTMENT", adjustment_type="SIDEWAYS",
                          items=[{"item_id": ids["item"]["id"], "quantity": 1, "rate": 40}])
        assert str(exc.value) == "INVALID_ADJUSTMENT_TYPE"

        # Cancelling the adjustment restores its 2 units before the purchase
        # itself can be reversed cleanly.
        await StoresService.cancel_document(TENANT, "actor", adjustment["id"], "wrong count")
        stock = await StoresService.stock_overview(TENANT, {})
        assert stock["items"][0]["quantity"] == 10.0

        cancelled = await StoresService.cancel_document(TENANT, "actor", purchase["id"], "wrong entry")
        assert cancelled["status"] == "CANCELLED"
        stock = await StoresService.stock_overview(TENANT, {})
        assert stock["total_quantity"] == 0

    async with factory() as session:
        voucher = (await session.execute(select(Voucher))).scalars().first()
        assert voucher.status == "CANCELLED"
        entries = (await session.execute(select(LedgerEntry))).scalars().all()
        assert len(entries) == 4  # purchase voucher posted once + reversed once


@pytest.mark.asyncio
async def test_dashboard_reports_exports_and_isolation(monkeypatch):
    factory, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        await _create(ids, "PURCHASE", party_id="sup-1",
                      items=[{"item_id": ids["item"]["id"], "quantity": 10, "rate": 50}])
        await _create(ids, "SALE", party_name="Asha", admission_no="ADM-1",
                      items=[{"item_id": ids["item"]["id"], "quantity": 3, "rate": 70}])

        dashboard = await StoresService.dashboard(TENANT, {})
        cards = dashboard["cards"]
        assert cards["total_items"] == 2
        assert cards["total_stock_quantity"] == 7.0
        assert cards["total_purchases"]["amount"] == 500.0
        assert cards["total_sales"]["amount"] == 210.0
        assert "stock_value" in dashboard["charts"]
        assert "top_selling_items" in dashboard["charts"]
        assert "branch_stock_summary" in dashboard["charts"]
        assert "low_stock_analysis" in dashboard["charts"]
        assert dashboard["recent_transactions"][0]["items"][0]["item_name"] == "Notebook"
        assert dashboard["recent_transactions"][0]["location_name"] == "Main Store"

        daily = await StoresService.report(TENANT, "store_collection_daily", {})
        assert daily["summary"]["total_amount"] == 210.0
        stock_report = await StoresService.report(TENANT, "stock_report", {})
        assert stock_report["summary"]["total_quantity"] == 7.0
        notebook = next(r for r in stock_report["rows"] if r["item"] == "Notebook")
        assert notebook["purchased_quantity"] == 10.0
        assert notebook["sold_quantity"] == 3.0
        assert notebook["available_stock"] == 7.0
        purchase_report = await StoresService.report(TENANT, "purchase_report", {})
        assert purchase_report["summary"]["count"] == 1
        branch = await StoresService.report(TENANT, "branch_wise_collection", {})
        assert branch["rows"][0]["branch"] == "MAIN"
        with pytest.raises(StoresError) as exc:
            await StoresService.report(TENANT, "nope", {})
        assert str(exc.value) == "UNKNOWN_REPORT"

        from io import BytesIO as _BytesIO
        from openpyxl import load_workbook as _load

        excel = await StoresService.export_report(TENANT, "stock_report", {}, "excel")
        assert _load(_BytesIO(excel)).active is not None
        pdf = await StoresService.export_report(TENANT, "stock_report", {}, "pdf")
        assert pdf[:4] == b"%PDF"

        other = await StoresService.list_documents(OTHER_TENANT, {})
        assert other["total"] == 0
        with pytest.raises(StoresError) as exc:
            await StoresService.document_detail(OTHER_TENANT, dashboard["recent_transactions"][0]["id"])
        assert str(exc.value) == "DOCUMENT_NOT_FOUND"
