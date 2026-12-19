"""Vehicle expense entry: voucher-linked posting, reporting and reversal.

Vehicle expenses are ordinary PAYMENT vouchers with a ``vehicle_expense``
block. These tests prove the single transaction writes the expense row, the
balanced ledger and the audit trail together — and that cancellation reverses
the ledger and marks the linked expense CANCELLED.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.tenancy.context import tenant_scope
from app.models import (
    Account,
    AccountsSettings,
    FinancialYear,
    Institution,
    LedgerEntry,
    Vehicle,
    VehicleExpense,
    Voucher,
    AcademicTerm,
)
from app.models.base import Base
from app.modules.accounts.service import AccountsError, AccountsService

TENANT = "inst-vehicle-expense"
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
        session.add(Institution(id=TENANT, name="Vehicle Test", slug="vehicle-test"))
        session.add(AcademicTerm(id="qa-term-TENANT", institution_id=TENANT, code="2026-27-1", name="QA Term", academic_year="2026-27", semester="1", status="active"))
        session.add(
            AccountsSettings(
                institution_id=TENANT,
                financial_year_start_month=4,
                payment_modes=["CASH", "BANK_TRANSFER", "CHEQUE", "UPI", "NEFT", "RTGS", "OTHER"],
                allow_past_dates=True,
                past_date_limit_days=365,
            )
        )
        session.add(
            FinancialYear(
                id="fy-current",
                institution_id=TENANT,
                code="FY2026-27",
                name="FY 2026-27",
                starts_on=date(TODAY.year - 1, 4, 1)
                if TODAY.month < 4
                else date(TODAY.year, 4, 1),
                ends_on=date(TODAY.year, 3, 31)
                if TODAY.month < 4
                else date(TODAY.year + 1, 3, 31),
            )
        )
        await session.commit()
    monkeypatch.setattr("app.modules.accounts.service.get_session_factory", lambda: factory)

    with tenant_scope(TENANT, role="admin"):
        asset = await AccountsService.create_head(
            TENANT, "actor", {"code": "ASSET", "name": "Assets", "category": "ASSET"}
        )
        fuel = await AccountsService.create_head(
            TENANT, "actor", {"code": "VEH-FUEL", "name": "Fuel Expenses", "category": "EXPENSE"}
        )
        repair = await AccountsService.create_head(
            TENANT, "actor", {"code": "VEH-REPAIR", "name": "Vehicle Repairs", "category": "EXPENSE"}
        )
        cash = await AccountsService.create_account(
            TENANT,
            "actor",
            {"code": "CASH", "name": "Cash in Hand", "head_id": asset["id"], "account_type": "CASH"},
        )
        bank = await AccountsService.create_account(
            TENANT,
            "actor",
            {
                "code": "BANK",
                "name": "Main Bank",
                "head_id": asset["id"],
                "account_type": "BANK",
                "bank_name": "Main Bank",
            },
        )
        fuel_account = await AccountsService.create_account(
            TENANT,
            "actor",
            {
                "code": "ACC-VEH-FUEL",
                "name": "Fuel Expenses",
                "head_id": fuel["id"],
                "account_type": "GENERAL",
            },
        )
        repair_account = await AccountsService.create_account(
            TENANT,
            "actor",
            {
                "code": "ACC-VEH-REPAIR",
                "name": "Vehicle Repairs",
                "head_id": repair["id"],
                "account_type": "GENERAL",
            },
        )
        vehicle_a = await AccountsService.create_vehicle(
            TENANT,
            {
                "vehicle_number": "TS09AB1234",
                "vehicle_name": "College Bus A",
                "vehicle_type": "BUS",
                "driver_name": "Ramesh",
            },
        )
        vehicle_b = await AccountsService.create_vehicle(
            TENANT,
            {"vehicle_number": "TS10CD5678", "vehicle_name": "Director Car", "vehicle_type": "CAR"},
        )
        via = await AccountsService.create_account(
            TENANT,
            "actor",
            {
                "code": "ASSET-OTHER",
                "name": "Other Assets",
                "head_id": asset["id"],
                "account_type": "GENERAL",
            },
        )
    return factory, {
        "cash": cash,
        "bank": bank,
        "asset": asset,
        "fuel": fuel,
        "repair": repair,
        "fuel_account": fuel_account,
        "repair_account": repair_account,
        "asset_account": via,
        "vehicle_a": vehicle_a,
        "vehicle_b": vehicle_b,
    }


def _payload(ids, vehicle, *, category="FUEL", amount="1200.00", **overrides):
    payload = {
        "voucher_type": "PAYMENT",
        "voucher_date": TODAY.isoformat(),
        "party_name": "Petrol Pump",
        "head_id": ids["fuel"]["id"],
        "account_id": ids["fuel_account"]["id"],
        "cash_account_id": ids["cash"]["id"],
        "payment_mode": "CASH",
        "amount": amount,
        "narration": "Diesel for college bus",
        "vehicle_expense": {
            "vehicle_id": vehicle["id"],
            "category": category,
            "driver_name": "Ramesh",
        },
    }
    payload.update(overrides)
    return payload


@pytest.mark.asyncio
async def test_vehicle_expense_posts_balanced_ledger_and_link(monkeypatch):
    factory, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        result = await AccountsService.create_voucher_entry(
            TENANT,
            "actor",
            _payload(ids, ids["vehicle_a"], idempotency_key="veh-idem-1"),
        )
        assert result["status"] == "POSTED"
        assert result["source_domain"] == "VEHICLE_EXPENSE"
        assert result["total_debit"] == 1200.0
        assert result["voucher_no"] == "PV-00001"
        assert result["vehicle"]["vehicle_number"] == "TS09AB1234"
        assert result["vehicle"]["vehicle_type"] == "BUS"
        assert result["vehicle"]["category"] == "FUEL"
        assert result["vehicle"]["category_label"] == "Fuel"
        assert result["vehicle"]["expense_status"] == "POSTED"

        async with factory() as session:
            entries = (await session.execute(select(LedgerEntry))).scalars().all()
            assert len(entries) == 2
            assert sum(e.debit for e in entries) == sum(e.credit for e in entries) == Decimal("1200.00")
            expenses = (await session.execute(select(VehicleExpense))).scalars().all()
            assert len(expenses) == 1
            assert expenses[0].vehicle_id == ids["vehicle_a"]["id"]
            assert expenses[0].status == "POSTED"
            assert expenses[0].voucher_id == result["id"]

        # Replay with the same key must not post twice.
        duplicate = await AccountsService.create_voucher_entry(
            TENANT,
            "actor",
            _payload(ids, ids["vehicle_a"], idempotency_key="veh-idem-1"),
        )
        assert duplicate["duplicate"] is True
        assert duplicate["id"] == result["id"]
        async with factory() as session:
            assert len((await session.execute(select(Voucher))).scalars().all()) == 1
            assert len((await session.execute(select(LedgerEntry))).scalars().all()) == 2


@pytest.mark.asyncio
async def test_vehicle_expense_config_and_report(monkeypatch):
    factory, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        first = await AccountsService.create_voucher_entry(
            TENANT,
            "actor",
            _payload(ids, ids["vehicle_a"], amount="1000.00"),
        )
        await AccountsService.create_voucher_entry(
            TENANT,
            "actor",
            _payload(
                ids,
                ids["vehicle_b"],
                category="REPAIRS",
                amount="500.00",
                head_id=ids["repair"]["id"],
                account_id=ids["repair_account"]["id"],
                payment_mode="BANK_TRANSFER",
                cash_account_id=ids["bank"]["id"],
            ),
        )

        config = await AccountsService.vehicle_expense_config(TENANT)
        assert len(config["vehicles"]) == 2
        assert config["vehicles"][0]["vehicle_type"] == "BUS"
        assert config["vehicles"][0]["totals"]["total"] == 1000.0
        assert config["vehicles"][0]["totals"]["voucher_count"] == 1
        fuel = next(item for item in config["categories"] if item["value"] == "FUEL")
        assert fuel["account_id"] == ids["fuel_account"]["id"]
        assert fuel["head_id"] == ids["fuel"]["id"]
        assert any(a["id"] == ids["fuel_account"]["id"] for a in config["expense_accounts"])

        page = await AccountsService.list_vouchers_page(
            TENANT, {"source_domain": "VEHICLE_EXPENSE", "page": 1, "page_size": 10}
        )
        assert page["total"] == 2
        assert all(item["source_domain"] == "VEHICLE_EXPENSE" for item in page["items"])
        assert page["items"][0]["vehicle_number"] in ("TS09AB1234", "TS10CD5678")
        filtered = await AccountsService.list_vouchers_page(
            TENANT,
            {"source_domain": "VEHICLE_EXPENSE", "vehicle_id": ids["vehicle_b"]["id"],
             "page": 1, "page_size": 10},
        )
        assert filtered["total"] == 1
        assert filtered["items"][0]["expense_category"] == "REPAIRS"
        searched = await AccountsService.list_vouchers_page(
            TENANT,
            {"source_domain": "VEHICLE_EXPENSE", "search": "TS09AB", "page": 1, "page_size": 10},
        )
        assert searched["total"] == 1
        assert searched["items"][0]["id"] == first["id"]

        report = await AccountsService.vehicle_expense_report(TENANT)
        assert report["summary"]["total"] == 1500.0
        assert report["summary"]["cash_total"] == 1000.0
        assert report["summary"]["bank_total"] == 500.0
        assert report["summary"]["current_month"] == 1500.0
        assert report["summary"]["current_fy"] == 1500.0
        assert len(report["by_vehicle"]) == 2
        assert report["by_vehicle"][0]["total"] == 1000.0
        assert {row["category"] for row in report["by_category"]} == {"FUEL", "REPAIRS"}
        assert report["monthly"][0]["total"] == 1500.0
        assert report["yearly"][0]["total"] == 1500.0
        assert len(report["recent"]) == 2

        # A date range that excludes everything returns an empty report.
        empty = await AccountsService.vehicle_expense_report(
            TENANT,
            {"date_from": (TODAY + timedelta(days=5)).isoformat()},
        )
        assert empty["summary"]["total"] == 0.0
        assert empty["by_vehicle"] == []
        assert empty["monthly"] == []


@pytest.mark.asyncio
async def test_vehicle_expense_edit_cancel_and_dashboard(monkeypatch):
    factory, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        pending = await AccountsService.create_voucher_entry(
            TENANT,
            "actor",
            _payload(ids, ids["vehicle_a"], amount="800.00"),
            can_post=False,
        )
        assert pending["status"] == "PENDING_APPROVAL"
        assert pending["vehicle"]["expense_status"] == "PENDING"

        edited = await AccountsService.update_voucher_entry(
            TENANT,
            "actor",
            pending["id"],
            _payload(ids, ids["vehicle_a"], amount="900.00", category="FUEL"),
            can_post=False,
        )
        assert edited["total_debit"] == 900.0
        assert edited["vehicle"]["category"] == "FUEL"

        dashboard = await AccountsService.dashboard(TENANT)
        assert dashboard["vehicle_expenses"]["count"] == 1
        assert dashboard["vehicle_expenses"]["total"] == 900.0
        assert dashboard["vehicle_expenses"]["current_month"] == 900.0
        assert dashboard["vehicle_expenses"]["current_fy"] == 900.0
        assert dashboard["vehicle_expenses"]["by_vehicle"][0]["vehicle_number"] == "TS09AB1234"

        # Post it, then cancel: ledger is reversed and the link is CANCELLED.
        posted = await AccountsService.post_voucher(TENANT, "actor", pending["id"])
        assert posted["id"] == pending["id"]
        cancelled = await AccountsService.cancel_voucher(
            TENANT, "actor", pending["id"], "duplicate entry"
        )
        assert cancelled["status"] == "CANCELLED"
        async with factory() as session:
            entries = (await session.execute(select(LedgerEntry))).scalars().all()
            assert len(entries) == 4
            assert sum(e.debit for e in entries) == sum(e.credit for e in entries)
            expense = (await session.execute(select(VehicleExpense))).scalar_one()
            assert expense.status == "CANCELLED"
        report = await AccountsService.vehicle_expense_report(TENANT)
        assert report["summary"]["total"] == 0.0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides, expected",
    [
        ({"vehicle_expense": {"vehicle_id": "missing", "category": "FUEL"}}, "VEHICLE_NOT_FOUND"),
        ({"vehicle_expense": {"vehicle_id": "veh", "category": "UNKNOWN"}}, "INVALID_VEHICLE_CATEGORY"),
        ({"account_id": "asset-other", "head_id": "asset"}, "INVALID_EXPENSE_ACCOUNT"),
        ({"amount": "-10"}, "INVALID_AMOUNT"),
    ],
)
async def test_vehicle_expense_validation(monkeypatch, overrides, expected):
    _, ids = await _setup(monkeypatch)
    overrides = dict(overrides)
    vehicle_block = overrides.get("vehicle_expense")
    if vehicle_block and vehicle_block.get("vehicle_id") == "veh":
        overrides["vehicle_expense"] = {**vehicle_block, "vehicle_id": ids["vehicle_a"]["id"]}
    if overrides.get("head_id") == "asset":
        overrides["head_id"] = ids["asset"]["id"]
    if overrides.get("account_id") == "asset-other":
        overrides["account_id"] = ids["asset_account"]["id"]
    with tenant_scope(TENANT, role="admin"):
        with pytest.raises(AccountsError) as exc:
            await AccountsService.create_voucher_entry(
                TENANT, "actor", _payload(ids, ids["vehicle_a"], **overrides)
            )
        assert str(exc.value) == expected
