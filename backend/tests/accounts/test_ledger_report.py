"""Ledger Report: opening balance, totals, running balance, filters, exports.

The report is a projection of the one append-only ``ledger_entries`` table, so
these tests post real vouchers through the ordinary entry service and then
prove the report reconciles: opening + debit - credit == closing, the running
balance follows each account's nature, and cancelled vouchers net to zero.
"""

from datetime import date, timedelta
from io import BytesIO

import pytest
from openpyxl import load_workbook
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.tenancy.context import tenant_scope
from app.models import AccountsSettings, FinancialYear, Institution
from app.models.academic_term import AcademicTerm
from app.models.base import Base
from app.modules.accounts.exports import LEDGER_COLUMNS
from app.modules.accounts.service import AccountsError, AccountsService

TENANT = "inst-ledger"
OTHER_TENANT = "inst-ledger-other"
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
        session.add(Institution(id=TENANT, name="Ledger Test School", slug="ledger-test"))
        session.add(AcademicTerm(id="qa-term-TENANT", institution_id=TENANT, code="2026-27-1", name="QA Term", academic_year="2026-27", semester="1", status="active"))
        session.add(Institution(id=OTHER_TENANT, name="Other Ledger School", slug="other-ledger"))
        session.add(AcademicTerm(id="qa-term-OTHER_TENANT", institution_id=OTHER_TENANT, code="2026-27-1", name="QA Term", academic_year="2026-27", semester="1", status="active"))
        session.add(AccountsSettings(institution_id=TENANT))
        session.add(AccountsSettings(institution_id=OTHER_TENANT))
        session.add(
            FinancialYear(
                id="fy-ledger",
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
        asset = await AccountsService.create_head(TENANT, "actor", {"code": "ASSET", "name": "Assets", "category": "ASSET"})
        expense = await AccountsService.create_head(TENANT, "actor", {"code": "EXP", "name": "Expenses", "category": "EXPENSE"})
        income = await AccountsService.create_head(TENANT, "actor", {"code": "INC", "name": "Income", "category": "INCOME", "nature": "CREDIT"})
        cash = await AccountsService.create_account(TENANT, "actor", {"code": "CASH", "name": "Cash in Hand", "head_id": asset["id"], "account_type": "CASH"})
        bank = await AccountsService.create_account(TENANT, "actor", {"code": "BANK", "name": "Main Bank", "head_id": asset["id"], "account_type": "BANK", "bank_name": "Main Bank"})
        expense_account = await AccountsService.create_account(TENANT, "actor", {"code": "EXP-1", "name": "Office Expenses", "head_id": expense["id"], "account_type": "GENERAL"})
        income_account = await AccountsService.create_account(TENANT, "actor", {"code": "INC-1", "name": "Fee Income", "head_id": income["id"], "account_type": "GENERAL"})
    return factory, {
        "asset": asset,
        "expense": expense,
        "income": income,
        "cash": cash,
        "bank": bank,
        "expense_account": expense_account,
        "income_account": income_account,
    }


async def _post(ids, *, voucher_type, days_ago, amount, business, cash, campus=None, mode="CASH", party="Party"):
    payload = {
        "voucher_type": voucher_type,
        "voucher_date": (TODAY - timedelta(days=days_ago)).isoformat(),
        "party_name": party,
        "head_id": ids[business["head"]]["id"],
        "account_id": ids[business["account"]]["id"],
        "cash_account_id": ids[cash]["id"],
        "payment_mode": mode,
        "amount": amount,
        "narration": f"{voucher_type} {amount}",
        "campus_id": campus,
        "idempotency_key": f"{voucher_type}-{days_ago}-{amount}-{campus}",
    }
    return await AccountsService.create_voucher_entry(TENANT, "actor", payload)


@pytest.mark.asyncio
async def test_ledger_opening_totals_and_closing(monkeypatch):
    _, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        await _post(ids, voucher_type="RECEIPT", days_ago=40, amount="1000.00", business={"head": "income", "account": "income_account"}, cash="cash", campus="MAIN", party="Student A")
        await _post(ids, voucher_type="PAYMENT", days_ago=20, amount="300.00", business={"head": "expense", "account": "expense_account"}, cash="cash", party="Vendor")
        await _post(ids, voucher_type="RECEIPT", days_ago=5, amount="500.00", business={"head": "income", "account": "income_account"}, cash="cash", campus="MAIN", party="Student B")

        full = await AccountsService.ledger_report(TENANT, {"account_id": ids["cash"]["id"]}, "Tester")
        assert full["opening_balance"] == 0.0
        assert full["total_debit"] == 1500.0
        assert full["total_credit"] == 300.0
        assert full["net_movement"] == 1200.0
        assert full["closing_balance"] == 1200.0
        assert full["total"] == 3  # one cash-side entry per voucher
        assert full["meta"]["nature"] == "DEBIT"
        assert full["meta"]["generated_by"] == "Tester"

        ranged = await AccountsService.ledger_report(
            TENANT,
            {"account_id": ids["cash"]["id"], "date_from": (TODAY - timedelta(days=10)).isoformat()},
        )
        assert ranged["opening_balance"] == 700.0
        assert ranged["total_debit"] == 500.0
        assert ranged["total_credit"] == 0.0
        assert ranged["closing_balance"] == 1200.0
        first = ranged["items"][0]
        assert first["running_signed"] == 1200.0

        with pytest.raises(AccountsError) as exc:
            await AccountsService.ledger_report(
                TENANT, {"date_from": TODAY.isoformat(), "date_to": (TODAY - timedelta(days=3)).isoformat()}
            )
        assert str(exc.value) == "INVALID_DATE_RANGE"


@pytest.mark.asyncio
async def test_ledger_branch_head_account_and_search_filters(monkeypatch):
    _, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        await _post(ids, voucher_type="RECEIPT", days_ago=10, amount="1000.00", business={"head": "income", "account": "income_account"}, cash="cash", campus="MAIN")
        await _post(ids, voucher_type="PAYMENT", days_ago=5, amount="300.00", business={"head": "expense", "account": "expense_account"}, cash="cash")
        await _post(ids, voucher_type="RECEIPT", days_ago=1, amount="200.00", business={"head": "income", "account": "income_account"}, cash="bank", campus="CAMPUS-B", mode="BANK_TRANSFER", party="Student B")

        branches = await AccountsService.ledger_branches(TENANT)
        values = {branch["value"] for branch in branches["branches"]}
        assert {"current", "MAIN", "CAMPUS-B"} <= values

        main = await AccountsService.ledger_report(TENANT, {"branch": "MAIN"})
        assert main["total"] == 2
        assert main["meta"]["branch"] == "Branch MAIN"
        current = await AccountsService.ledger_report(TENANT, {"branch": "current"})
        assert current["total"] == 2
        all_branches = await AccountsService.ledger_report(TENANT, {"branch": "all"})
        assert all_branches["total"] == 6

        income_only = await AccountsService.ledger_report(TENANT, {"head_id": ids["income"]["id"]})
        assert income_only["total"] == 2
        assert income_only["meta"]["head"] == "Income"
        assert income_only["meta"]["nature"] == "CREDIT"

        account_scoped = await AccountsService.ledger_report(
            TENANT, {"head_id": ids["income"]["id"], "account_id": ids["income_account"]["id"]}
        )
        assert account_scoped["total"] == 2
        assert account_scoped["total_credit"] == 1200.0

        with pytest.raises(AccountsError) as exc:
            await AccountsService.ledger_report(
                TENANT, {"head_id": ids["expense"]["id"], "account_id": ids["income_account"]["id"]}
            )
        assert str(exc.value) == "ACCOUNT_HEAD_MISMATCH"

        searched = await AccountsService.ledger_report(TENANT, {"search": "Student B"})
        assert searched["total"] == 2
        searched_voucher = await AccountsService.ledger_report(TENANT, {"search": "RV-"})
        assert searched_voucher["total"] == 4

        paged = await AccountsService.ledger_report(TENANT, {"page": 2, "page_size": 2})
        assert paged["total"] == 6
        assert len(paged["items"]) == 2
        assert paged["total_debit"] == all_branches["total_debit"]


@pytest.mark.asyncio
async def test_running_balance_follows_account_nature(monkeypatch):
    _, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        await _post(ids, voucher_type="RECEIPT", days_ago=10, amount="1000.00", business={"head": "income", "account": "income_account"}, cash="cash")
        await _post(ids, voucher_type="RECEIPT", days_ago=5, amount="500.00", business={"head": "income", "account": "income_account"}, cash="cash")

        income = await AccountsService.ledger_report(TENANT, {"account_id": ids["income_account"]["id"]})
        assert income["meta"]["nature"] == "CREDIT"
        assert [row["running_natural"] for row in income["items"]] == [1000.0, 1500.0]
        assert [row["running_signed"] for row in income["items"]] == [-1000.0, -1500.0]

        expense = await AccountsService.ledger_report(TENANT, {"account_id": ids["expense_account"]["id"]})
        assert expense["total"] == 0
        assert expense["closing_balance"] == 0.0


@pytest.mark.asyncio
async def test_cancelled_voucher_nets_to_zero_and_keeps_history(monkeypatch):
    _, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        voucher = await _post(ids, voucher_type="PAYMENT", days_ago=3, amount="300.00", business={"head": "expense", "account": "expense_account"}, cash="cash")
        await AccountsService.cancel_voucher(TENANT, "actor", voucher["id"], "Wrong amount")

        report = await AccountsService.ledger_report(TENANT, {"account_id": ids["cash"]["id"]})
        assert report["total"] == 2
        assert {row["voucher_status"] for row in report["items"]} == {"CANCELLED"}
        assert report["total_debit"] == 300.0
        assert report["total_credit"] == 300.0
        assert report["closing_balance"] == 0.0
        assert any(row["reversal_of"] for row in report["items"])


@pytest.mark.asyncio
async def test_ledger_transaction_trace_and_exports(monkeypatch):
    _, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        await _post(ids, voucher_type="RECEIPT", days_ago=2, amount="1000.00", business={"head": "income", "account": "income_account"}, cash="cash", campus="MAIN")
        report = await AccountsService.ledger_report(TENANT, {})
        entry_id = report["items"][0]["id"]
        trace = await AccountsService.ledger_transaction(TENANT, entry_id)
        assert trace["voucher"]["voucher_no"] == report["items"][0]["voucher_no"]
        assert len(trace["lines"]) == 2
        assert trace["entry"]["id"] == entry_id

        with pytest.raises(AccountsError) as exc:
            await AccountsService.ledger_transaction(OTHER_TENANT, entry_id)
        assert str(exc.value) == "LEDGER_ENTRY_NOT_FOUND"
        other = await AccountsService.ledger_report(OTHER_TENANT, {})
        assert other["total"] == 0

        excel = await AccountsService.export_ledger(TENANT, {}, "excel")
        workbook = load_workbook(BytesIO(excel))
        sheet = workbook["Ledger Report"]
        values = [str(cell.value or "") for row in sheet.iter_rows() for cell in row]
        assert any("LEDGER REPORT" in value for value in values)
        assert any("OPENING BALANCE" in value for value in values)
        assert any("CLOSING BALANCE" in value for value in values)
        assert any("Prepared By" in value for value in values)
        assert any("Authorised Signatory" in value for value in values)
        assert sheet.max_column == len(LEDGER_COLUMNS)
        pdf = await AccountsService.export_ledger(TENANT, {}, "pdf")
        assert pdf[:4] == b"%PDF"
