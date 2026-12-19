"""Fuel entry: voucher-backed posting, reading validation and reporting.

A fuel entry is an ordinary PAYMENT voucher with a ``fuel_entry`` block. These
tests prove the single transaction writes the fuel row, the balanced ledger and
the audit trail together — and that editing, cancellation and reports agree.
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
    Account,
    AccountsSettings,
    FinancialYear,
    FuelEntry,
    Institution,
    LedgerEntry,
    Vehicle,
    Voucher,
    AcademicTerm,
)
from app.models.base import Base
from app.modules.accounts.service import AccountsError, AccountsService

TENANT = "inst-fuel-entry"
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
        session.add(Institution(id=TENANT, name="Fuel Test", slug="fuel-test"))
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
                starts_on=date(TODAY.year - 1, 4, 1) if TODAY.month < 4 else date(TODAY.year, 4, 1),
                ends_on=date(TODAY.year, 3, 31) if TODAY.month < 4 else date(TODAY.year + 1, 3, 31),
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
            {"code": "ACC-VEH-FUEL", "name": "Fuel Expenses", "head_id": fuel["id"], "account_type": "GENERAL"},
        )
        vehicle = await AccountsService.create_vehicle(
            TENANT,
            {
                "vehicle_number": "TS09FU1234",
                "vehicle_name": "College Bus",
                "vehicle_type": "BUS",
                "fuel_type": "DIESEL",
                "driver_name": "Ramesh",
            },
        )
    return factory, {
        "asset": asset,
        "fuel": fuel,
        "cash": cash,
        "bank": bank,
        "fuel_account": fuel_account,
        "vehicle": vehicle,
    }


def _payload(ids, *, quantity="20.00", amount="2000.00", reading="12500.50", **overrides):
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
        "fuel_entry": {
            "vehicle_id": ids["vehicle"]["id"],
            "fuel_type": "DIESEL",
            "quantity_litres": quantity,
            "reading": reading,
            "previous_reading": "12000.50",
            "fuel_station": "Petrol Pump",
        },
    }
    payload.update(overrides)
    return payload


@pytest.mark.asyncio
async def test_fuel_entry_posts_balanced_ledger_and_link(monkeypatch):
    factory, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        result = await AccountsService.create_voucher_entry(
            TENANT, "actor", _payload(ids, idempotency_key="fuel-idem-1")
        )
        assert result["status"] == "POSTED"
        assert result["source_domain"] == "FUEL_ENTRY"
        assert result["voucher_no"] == "PV-00001"
        assert result["total_debit"] == 2000.0
        assert result["fuel"]["vehicle_number"] == "TS09FU1234"
        assert result["fuel"]["fuel_type"] == "DIESEL"
        assert result["fuel"]["quantity_litres"] == 20.0
        assert result["fuel"]["previous_reading"] == 12000.5
        assert result["fuel"]["current_reading"] == 12500.5
        assert result["fuel"]["consumption_per_litre"] == 25.0

        async with factory() as session:
            entries = (await session.execute(select(LedgerEntry))).scalars().all()
            assert len(entries) == 2
            assert sum(e.debit for e in entries) == sum(e.credit for e in entries) == Decimal("2000.00")
            fuel_row = (await session.execute(select(FuelEntry))).scalar_one()
            assert fuel_row.voucher_id == result["id"]
            assert fuel_row.rate_per_litre == Decimal("100.00")
            assert fuel_row.status == "POSTED"
            assert fuel_row.entry_no == "PV-00001"

        duplicate = await AccountsService.create_voucher_entry(
            TENANT, "actor", _payload(ids, idempotency_key="fuel-idem-1")
        )
        assert duplicate["duplicate"] is True
        assert duplicate["id"] == result["id"]
        async with factory() as session:
            assert len((await session.execute(select(Voucher))).scalars().all()) == 1
            assert len((await session.execute(select(LedgerEntry))).scalars().all()) == 2


@pytest.mark.asyncio
async def test_fuel_entry_config_report_filters_and_empty_range(monkeypatch):
    factory, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        await AccountsService.create_voucher_entry(
            TENANT, "actor", _payload(ids, amount="2000.00")
        )
        await AccountsService.create_voucher_entry(
            TENANT,
            "actor",
            _payload(
                ids,
                quantity="10.00",
                amount="900.00",
                reading="12510.00",
                payment_mode="BANK_TRANSFER",
                cash_account_id=ids["bank"]["id"],
                idempotency_key="fuel-idem-2",
            ),
        )

        config = await AccountsService.fuel_entry_config(TENANT)
        assert any(vehicle["id"] == ids["vehicle"]["id"] for vehicle in config["vehicles"])
        vehicle = next(row for row in config["vehicles"] if row["id"] == ids["vehicle"]["id"])
        assert vehicle["fuel_type"] == "DIESEL"
        assert vehicle["totals"]["total"] == 2900.0
        assert vehicle["totals"]["quantity"] == 30.0
        assert any(head["category"] == "EXPENSE" for head in config["heads"])
        assert any(account["account_type"] in ("CASH", "BANK") for account in config["accounts"])

        page = await AccountsService.list_vouchers_page(
            TENANT, {"source_domain": "FUEL_ENTRY", "page": 1, "page_size": 10}
        )
        assert page["total"] == 2
        assert all(item["fuel_quantity"] is not None for item in page["items"])
        filtered = await AccountsService.list_vouchers_page(
            TENANT,
            {"source_domain": "FUEL_ENTRY", "search": "TS09FU", "page": 1, "page_size": 10},
        )
        assert filtered["total"] == 2

        report = await AccountsService.fuel_entry_report(TENANT)
        assert report["summary"]["total"] == 2900.0
        assert report["summary"]["total_quantity"] == 30.0
        assert report["summary"]["avg_cost_per_litre"] == pytest.approx(96.67, rel=0.01)
        assert report["daily"][0]["total"] == 2900.0
        assert report["monthly"][0]["quantity"] == 30.0
        assert report["by_vehicle"][0]["quantity"] == 30.0
        assert len(report["by_payment_mode"]) == 2
        assert len(report["ledger"]) == 4
        assert len(report["recent"]) == 2

        empty = await AccountsService.fuel_entry_report(
            TENANT, {"date_from": (TODAY + timedelta(days=5)).isoformat()}
        )
        assert empty["summary"]["total"] == 0.0
        assert empty["daily"] == []
        assert empty["by_vehicle"] == []


@pytest.mark.asyncio
async def test_fuel_entry_edit_cancel_and_reversal(monkeypatch):
    factory, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        draft = await AccountsService.create_voucher_entry(
            TENANT, "actor", _payload(ids, save_as_draft=True)
        )
        assert draft["status"] == "DRAFT"
        assert draft["fuel"]["entry_status"] == "PENDING"

        edited = await AccountsService.update_voucher_entry(
            TENANT,
            "actor",
            draft["id"],
            _payload(ids, amount="2100.00", quantity="21.00", reading="12521.50"),
            can_post=False,
        )
        assert edited["total_debit"] == 2100.0
        assert edited["fuel"]["quantity_litres"] == 21.0
        async with factory() as session:
            row = (await session.execute(select(FuelEntry))).scalar_one()
            assert row.total_amount == Decimal("2100.00")
            assert row.rate_per_litre == Decimal("100.00")

        await AccountsService.post_voucher(TENANT, "actor", draft["id"])
        cancelled = await AccountsService.cancel_voucher(
            TENANT, "actor", draft["id"], "duplicate fuel entry"
        )
        assert cancelled["status"] == "CANCELLED"
        async with factory() as session:
            entries = (await session.execute(select(LedgerEntry))).scalars().all()
            assert len(entries) == 4
            assert sum(e.debit for e in entries) == sum(e.credit for e in entries)
            row = (await session.execute(select(FuelEntry))).scalar_one()
            assert row.status == "CANCELLED"
            assert row.cancellation_reason == "duplicate fuel entry"
        report = await AccountsService.fuel_entry_report(TENANT)
        assert report["summary"]["total"] == 0.0


@pytest.mark.asyncio
async def test_manage_fuel_filters_sorting_and_summary(monkeypatch):
    factory, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        await AccountsService.create_voucher_entry(
            TENANT, "actor", _payload(ids, amount="2000.00", idempotency_key="manage-1")
        )
        await AccountsService.create_voucher_entry(
            TENANT,
            "actor",
            _payload(
                ids,
                quantity="10.00",
                amount="900.00",
                reading="12510.00",
                payment_mode="BANK_TRANSFER",
                cash_account_id=ids["bank"]["id"],
                idempotency_key="manage-2",
            ),
        )

        summary = await AccountsService.fuel_entry_summary(TENANT, {"source_domain": "FUEL_ENTRY"})
        assert summary["count"] == 2
        assert summary["total_amount"] == 2900.0
        assert summary["total_quantity"] == 30.0
        assert summary["avg_cost_per_litre"] == pytest.approx(96.67, rel=0.01)

        filtered = await AccountsService.fuel_entry_summary(
            TENANT, {"source_domain": "FUEL_ENTRY", "amount_min": "1500"}
        )
        assert filtered["count"] == 1
        assert filtered["total_amount"] == 2000.0
        bank_only = await AccountsService.fuel_entry_summary(
            TENANT, {"source_domain": "FUEL_ENTRY", "credit_account_id": ids["bank"]["id"]}
        )
        assert bank_only["count"] == 1
        assert bank_only["total_amount"] == 900.0
        empty = await AccountsService.fuel_entry_summary(
            TENANT, {"source_domain": "FUEL_ENTRY", "date_from": (TODAY + timedelta(days=5)).isoformat()}
        )
        assert empty["count"] == 0
        assert empty["total_amount"] == 0.0

        by_number = await AccountsService.list_vouchers_page(
            TENANT,
            {"source_domain": "FUEL_ENTRY", "voucher_no": "PV-00001", "page": 1, "page_size": 10},
        )
        assert by_number["total"] == 1
        by_vehicle = await AccountsService.list_vouchers_page(
            TENANT,
            {"source_domain": "FUEL_ENTRY", "vehicle_number": "TS09FU", "page": 1, "page_size": 10},
        )
        assert by_vehicle["total"] == 2
        by_amount = await AccountsService.list_vouchers_page(
            TENANT,
            {"source_domain": "FUEL_ENTRY", "amount_min": "1000", "amount_max": "2500", "page": 1, "page_size": 10},
        )
        assert by_amount["total"] == 1
        quantity_sorted = await AccountsService.list_vouchers_page(
            TENANT,
            {"source_domain": "FUEL_ENTRY", "sort_by": "fuel_quantity", "sort_dir": "asc", "page": 1, "page_size": 10},
        )
        assert quantity_sorted["items"][0]["fuel_quantity"] == 10.0
        reading_sorted = await AccountsService.list_vouchers_page(
            TENANT,
            {"source_domain": "FUEL_ENTRY", "sort_by": "reading", "sort_dir": "desc", "page": 1, "page_size": 10},
        )
        assert reading_sorted["items"][0]["fuel_reading"] == 12510.0


@pytest.mark.asyncio
async def test_fuel_report_filters_views_and_exports(monkeypatch):
    _, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        first = await AccountsService.create_voucher_entry(
            TENANT,
            "actor",
            _payload(ids, amount="2000.00", idempotency_key="report-1"),
        )
        await AccountsService.create_voucher_entry(
            TENANT,
            "actor",
            _payload(
                ids,
                amount="1000.00",
                quantity="10.00",
                reading="12510.00",
                payment_mode="BANK_TRANSFER",
                cash_account_id=ids["bank"]["id"],
                idempotency_key="report-2",
                campus_id="CAMPUS-A",
            ),
        )
        cancelled = await AccountsService.create_voucher_entry(
            TENANT, "actor", _payload(ids, amount="500.00", idempotency_key="report-3")
        )
        await AccountsService.cancel_voucher(TENANT, "actor", cancelled["id"], "test")

        report = await AccountsService.fuel_report_generate(
            TENANT, {}, "Test User"
        )
        assert report["summary"]["count"] == 2
        assert report["summary"]["total_amount"] == 3000.0
        assert report["summary"]["total_quantity"] == 30.0
        assert report["summary"]["cash_total"] == 2000.0
        assert report["summary"]["bank_total"] == 1000.0
        assert report["meta"]["generated_by"] == "Test User"
        assert all(row["status"] == "POSTED" for row in report["rows"])
        assert len(report["branch_wise"]) == 2
        assert len(report["date_wise"]) == 1
        assert len(report["monthly"]) == 1
        assert len(report["account_wise"]) == 1
        assert len(report["vehicle_wise"]) == 1
        assert len(report["payment_mode_wise"]) == 2
        assert len(report["consumption"]) == 2

        current = await AccountsService.fuel_report_generate(TENANT, {"branch": "current"})
        assert current["summary"]["count"] == 1
        branch = await AccountsService.fuel_report_generate(TENANT, {"branch": "CAMPUS-A"})
        assert branch["summary"]["count"] == 1
        assert branch["summary"]["total_amount"] == 1000.0
        head = await AccountsService.fuel_report_generate(
            TENANT, {"head_id": ids["fuel"]["id"]}
        )
        assert head["summary"]["count"] == 2
        wrong_head = await AccountsService.fuel_report_generate(
            TENANT, {"head_id": ids["asset"]["id"]}
        )
        assert wrong_head["summary"]["count"] == 0
        account = await AccountsService.fuel_report_generate(
            TENANT, {"account_id": ids["fuel_account"]["id"]}
        )
        assert account["summary"]["count"] == 2
        empty = await AccountsService.fuel_report_generate(
            TENANT, {"date_from": (TODAY + timedelta(days=5)).isoformat()}
        )
        assert empty["summary"]["count"] == 0
        assert empty["rows"] == []

        branches = await AccountsService.fuel_report_branches(TENANT)
        assert branches["default_branch"] == "current"
        assert any(item["value"] == "CAMPUS-A" for item in branches["branches"])

        excel = await AccountsService.fuel_report_excel(TENANT, {}, "Test User")
        workbook = load_workbook(BytesIO(excel))
        assert workbook.sheetnames == [
            "Fuel Transaction Details",
            "Fuel Summary",
            "Account Summary",
        ]
        assert workbook["Fuel Transaction Details"].max_row >= 4
        pdf = await AccountsService.fuel_report_pdf(TENANT, {}, "Test User")
        assert pdf[:4] == b"%PDF"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides, expected",
    [
        ({"fuel_entry": {"quantity_litres": "0", "reading": "10"}}, "INVALID_FUEL_QUANTITY"),
        ({"amount": "-10"}, "INVALID_AMOUNT"),
        ({"fuel_entry": {"reading": "100", "previous_reading": "12000.50"}}, "FUEL_READING_BEHIND_PREVIOUS"),
        ({"fuel_entry": {"fuel_type": "ROCKET"}}, "INVALID_FUEL_TYPE"),
        ({"fuel_entry": {"vehicle_id": "missing"}}, "VEHICLE_NOT_FOUND"),
        ({"payment_mode": "CASH", "cash_account_id": "bank"}, "PAYMENT_MODE_ACCOUNT_MISMATCH"),
    ],
)
async def test_fuel_entry_validation(monkeypatch, overrides, expected):
    _, ids = await _setup(monkeypatch)
    overrides = dict(overrides)
    base_block = _payload(ids)["fuel_entry"]
    block = overrides.get("fuel_entry")
    if block is not None:
        overrides["fuel_entry"] = {**base_block, **block}
    if overrides.get("cash_account_id") == "bank":
        overrides["cash_account_id"] = ids["bank"]["id"]
    with tenant_scope(TENANT, role="admin"):
        with pytest.raises(AccountsError) as exc:
            await AccountsService.create_voucher_entry(TENANT, "actor", _payload(ids, **overrides))
        assert str(exc.value) == expected


@pytest.mark.asyncio
async def test_fuel_masters_crud_and_usage_guard(monkeypatch):
    _, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        masters = await AccountsService.fuel_masters(TENANT)
        assert masters["types"] == [] and masters["stations"] == []
        assert "CASH" in masters["payment_modes"]

        station = await AccountsService.create_fuel_master(
            TENANT, "actor", {"kind": "STATION", "value": "Petrol Pump"}
        )
        fuel_type = await AccountsService.create_fuel_master(
            TENANT, "actor", {"kind": "TYPE", "value": "diesel"}
        )
        assert fuel_type["value"] == "DIESEL"
        category = await AccountsService.create_fuel_master(
            TENANT, "actor", {"kind": "CATEGORY", "value": "Fuel"}
        )

        with pytest.raises(AccountsError) as exc:
            await AccountsService.create_fuel_master(
                TENANT, "actor", {"kind": "STATION", "value": "Petrol Pump"}
            )
        assert str(exc.value) == "DUPLICATE_FUEL_MASTER"
        with pytest.raises(AccountsError) as exc:
            await AccountsService.create_fuel_master(TENANT, "actor", {"kind": "BAD", "value": "x"})
        assert str(exc.value) == "INVALID_FUEL_MASTER_KIND"
        with pytest.raises(AccountsError) as exc:
            await AccountsService.create_fuel_master(TENANT, "actor", {"kind": "TYPE", "value": "  "})
        assert str(exc.value) == "FUEL_MASTER_VALUE_REQUIRED"

        toggled = await AccountsService.toggle_fuel_master(TENANT, "actor", category["id"])
        assert toggled["is_active"] is False
        updated = await AccountsService.update_fuel_master(
            TENANT, "actor", station["id"], {"value": "Petrol Pump", "sort_order": 5}
        )
        assert updated["value"] == "Petrol Pump"

        config = await AccountsService.fuel_entry_config(TENANT)
        assert "Petrol Pump" in config["fuel_stations"]
        assert "DIESEL" in config["fuel_types"]

        await AccountsService.create_voucher_entry(
            TENANT, "actor", _payload(ids, idempotency_key="masters-in-use")
        )
        with pytest.raises(AccountsError) as exc:
            await AccountsService.delete_fuel_master(TENANT, "actor", station["id"])
        assert str(exc.value) == "FUEL_MASTER_IN_USE"

        removed = await AccountsService.delete_fuel_master(TENANT, "actor", category["id"])
        assert removed["deleted"] is True
        with pytest.raises(AccountsError) as exc:
            await AccountsService.delete_fuel_master(TENANT, "actor", category["id"])
        assert str(exc.value) == "FUEL_MASTER_NOT_FOUND"
