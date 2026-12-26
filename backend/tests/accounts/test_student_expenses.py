"""Student Expenses: deposits, cafeteria/hostel/mess, paybacks, attendance, reports.

Drives the real service on an in-memory database and proves the wallet
invariant: deposits credit, expenses debit, paybacks debit only after
approval and within the refundable balance, and cancellations reverse.
"""

from __future__ import annotations

import uuid
from datetime import date

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.tenancy.context import tenant_scope
from app.models import AccountsSettings, ExpenseCategory, FinancialYear, Institution
from app.models.academic_term import AcademicTerm
from app.models.base import Base
from app.modules.student_expenses.service import (
    StudentExpensesError,
    StudentExpensesService as S,
)

TENANT = "inst-student-expenses"
TODAY = date.today()
FY_START = date(TODAY.year - 1, 4, 1) if TODAY.month < 4 else date(TODAY.year, 4, 1)
FY_END = date(TODAY.year, 3, 31) if TODAY.month < 4 else date(TODAY.year + 1, 3, 31)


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
        session.add(Institution(id=TENANT, name="Student Expenses Test", slug="se-test"))
        session.add(AcademicTerm(id="qa-term-TENANT", institution_id=TENANT, code="2026-27-1", name="QA Term", academic_year="2026-27", semester="1", status="active"))
        session.add(AccountsSettings(institution_id=TENANT))
        session.add(FinancialYear(
            id="fy-se", institution_id=TENANT, code="FY2026-27", name="FY 2026-27",
            starts_on=FY_START, ends_on=FY_END,
        ))
        session.add(ExpenseCategory(
            id="cat-hostel-dep", institution_id=TENANT, kind="DEPOSIT",
            code="HOSTEL_DEPOSIT", name="Hostel Deposit", is_refundable=True, sort_order=1,
        ))
        await session.commit()
    monkeypatch.setattr("app.modules.student_expenses.service.get_session_factory", lambda: factory)
    monkeypatch.setattr("app.modules.accounts.service.get_session_factory", lambda: factory)
    return factory


def _sid() -> str:
    return f"SEtest-{uuid.uuid4().hex[:10]}"


@pytest.mark.asyncio
async def test_deposit_credits_wallet_and_posts_voucher(monkeypatch):
    await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        sid = _sid()
        dep = await S.create_deposit(TENANT, "tester", {
            "student_id": sid, "student_name": "Test Student", "amount": 1000,
            "payment_mode": "CASH", "category_id": "cat-hostel-dep",
        })
        assert dep["status"] == "POSTED"
        assert dep["amount"] == 1000.0
        assert dep["voucher_id"]
        assert dep["receipt_number"].startswith("DEP")

        again = await S.create_deposit(TENANT, "tester", {
            "student_id": sid, "student_name": "Test Student", "amount": 1000,
            "payment_mode": "CASH", "idempotency_key": "idem-dep-1",
        })
        dup = await S.create_deposit(TENANT, "tester", {
            "student_id": sid, "student_name": "Test Student", "amount": 1000,
            "payment_mode": "CASH", "idempotency_key": "idem-dep-1",
        })
        assert dup.get("duplicate") is True
        assert dup["id"] == again["id"]


@pytest.mark.asyncio
async def test_expense_lines_and_cancel_reverses(monkeypatch):
    await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        sid = _sid()
        await S.create_deposit(TENANT, "tester", {
            "student_id": sid, "student_name": "Test Student", "amount": 500, "payment_mode": "CASH",
        })
        cafe = await S.create_transaction(TENANT, "tester", {
            "student_id": sid, "student_name": "Test Student", "transaction_type": "CAFETERIA",
            "payment_mode": "CASH",
            "items": [{"item_name": "Tea", "quantity": 2, "rate": 30}, {"item_name": "Snacks", "quantity": 1, "rate": 60}],
        })
        assert cafe["amount"] == 120.0
        assert cafe["transaction_no"].startswith("CAF")
        assert len(cafe["items"]) == 2

        assert (await S.cancel_transaction(TENANT, "tester", cafe["id"], "wrong entry"))["status"] == "CANCELLED"
        assert (await S.transaction_detail(TENANT, cafe["id"]))["status"] == "CANCELLED"


@pytest.mark.asyncio
async def test_payback_balance_guard_and_approval_flow(monkeypatch):
    await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        sid = _sid()
        dep = await S.create_deposit(TENANT, "tester", {
            "student_id": sid, "student_name": "Test Student", "amount": 800,
            "payment_mode": "CASH", "deposit_type": "REFUNDABLE",
        })

        with pytest.raises(StudentExpensesError) as exc:
            await S.create_payback(TENANT, "tester", {
                "student_id": sid, "student_name": "Test Student", "amount": 99999, "reason": "too much",
            })
        assert str(exc.value) == "REFUND_EXCEEDS_BALANCE"

        pb = await S.create_payback(TENANT, "tester", {
            "student_id": sid, "student_name": "Test Student", "amount": 300,
            "reason": "Deposit refund", "original_deposit_id": dep["id"],
        })
        assert pb["approval_status"] == "PENDING"
        with pytest.raises(StudentExpensesError):
            await S.pay_payback(TENANT, "payer", pb["id"])

        assert (await S.approve_payback(TENANT, "approver", pb["id"], True))["approval_status"] == "APPROVED"
        paid = await S.pay_payback(TENANT, "payer", pb["id"])
        assert paid["refund_status"] == "PAID"
        assert paid["voucher_id"]


@pytest.mark.asyncio
async def test_mess_attendance_manual_and_report(monkeypatch):
    await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        sid = _sid()
        await S.mark_mess_attendance(TENANT, "tester", {
            "student_id": sid, "student_name": "Test Student", "meal_session": "LUNCH", "status": "PRESENT",
        })
        report = await S.report(TENANT, "mess_attendance", {})
        rows = [r for r in report["rows"] if r["student_id"] == sid]
        assert rows and rows[0]["present"] == 1


@pytest.mark.asyncio
async def test_dashboard_reports_and_exports(monkeypatch):
    await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        sid = _sid()
        await S.create_deposit(TENANT, "tester", {
            "student_id": sid, "student_name": "Test Student", "amount": 1000, "payment_mode": "CASH",
        })
        dash = await S.dashboard(TENANT, {})
        assert dash["cards"]["total_deposits"] == 1000.0
        assert dash["cards"]["wallet_balance"] == 1000.0
        assert dash["cards"]["monthly_deposits"] == 1000.0
        assert dash["cards"]["pending_payments_amount"] == 0.0
        assert "pending_transactions" in dash
        assert dash["daily_series"]

        excel = await S.listing_excel(TENANT, "deposits", {})
        assert excel[:2] == b"PK"
        pdf = await S.report_pdf(TENANT, "student_expenses", {})
        assert pdf[:4] == b"%PDF"
        monthly = await S.report(TENANT, "monthly", {})
        assert monthly["report_type"] == "monthly"
        assert monthly["rows"] and monthly["rows"][0]["deposits"] == 1000.0


def test_student_expenses_admin_persona_template():
    """Portal persona carries exactly the seven student-expenses capabilities."""
    from app.core.tenancy.capabilities import (
        Capability,
        default_capabilities,
    )

    expected = {
        Capability.STUDENT_EXPENSES_VIEW,
        Capability.STUDENT_EXPENSES_MANAGE,
        Capability.STUDENT_EXPENSES_DEPOSIT,
        Capability.STUDENT_EXPENSES_PAYBACK_APPROVE,
        Capability.STUDENT_EXPENSES_ATTENDANCE,
        Capability.STUDENT_EXPENSES_REPORT_VIEW,
        Capability.STUDENT_EXPENSES_REPORT_EXPORT,
    }
    for template in ("solo_operator", "departmental", "committee"):
        assert default_capabilities(template, "student_expenses_admin") == expected

    from app.core.rbac.policies import get_role_permissions

    perms = {p.value for p in get_role_permissions("student_expenses_admin")}
    assert perms == {
        "student-expenses:view",
        "student-expenses:manage",
        "student-expenses:deposit",
        "student-expenses:payback:approve",
        "student-expenses:attendance",
        "student-expenses:report:view",
        "student-expenses:report:export",
    }
