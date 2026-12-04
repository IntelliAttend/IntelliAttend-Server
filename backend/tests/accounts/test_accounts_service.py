"""Accounts ledger invariants — proof that money movement is real.

Covers two-sided voucher validation, transactional posting, derived balances,
append-only reversals, dashboard aggregates and reports. Everything runs on an
isolated in-memory engine so the suite stays hermetic.
"""

from datetime import date, timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.tenancy.context import tenant_scope
from app.models.base import Base
from app.models.institution import Institution
from app.modules.accounts.service import AccountsError, AccountsService

TENANT = "inst-accounts-test"
TODAY = date.today()


async def _engine_factory(monkeypatch):
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(Institution(id=TENANT, name="Accounts Test", slug="accounts-test"))
        await session.commit()
    monkeypatch.setattr("app.modules.accounts.service.get_session_factory", lambda: factory)
    return factory


@pytest.mark.asyncio
async def test_voucher_post_balance_and_reversal(monkeypatch):
    await _engine_factory(monkeypatch)

    with tenant_scope(TENANT, role="admin"):
        asset = await AccountsService.create_head(
            TENANT, "actor-1", {"code": "ASSET", "name": "Assets", "category": "ASSET"}
        )
        income_head = await AccountsService.create_head(
            TENANT, "actor-1", {"code": "INCOME", "name": "Income", "category": "INCOME", "nature": "CREDIT"}
        )
        expense_head = await AccountsService.create_head(
            TENANT, "actor-1", {"code": "EXPENSE", "name": "Expenses", "category": "EXPENSE"}
        )

        await AccountsService.create_account(
            TENANT, "actor-1",
            {"code": "CASH", "name": "Cash", "head_id": asset["id"], "account_type": "CASH"},
        )
        await AccountsService.create_account(
            TENANT, "actor-1",
            {"code": "FEES", "name": "Fee Income", "head_id": income_head["id"], "account_type": "GENERAL"},
        )
        expense = await AccountsService.create_account(
            TENANT, "actor-1",
            {"code": "OFFEXP", "name": "Office Expenses", "head_id": expense_head["id"], "account_type": "GENERAL"},
        )
        accounts = await AccountsService.list_accounts(TENANT)
        cash = next(account for account in accounts if account["code"] == "CASH")

        # An unbalanced voucher must be rejected before any number is assigned.
        with pytest.raises(AccountsError, match="UNBALANCED_VOUCHER"):
            await AccountsService.create_voucher(
                TENANT, "actor-1",
                {
                    "voucher_date": TODAY.isoformat(), "voucher_type": "PAYMENT",
                    "lines": [
                        {"account_id": expense["id"], "debit": 100},
                        {"account_id": cash["id"], "credit": 99},
                    ],
                },
            )

        voucher = await AccountsService.create_voucher(
            TENANT, "actor-1",
            {
                "voucher_date": TODAY.isoformat(), "voucher_type": "PAYMENT",
                "description": "Office supplies",
                "lines": [
                    {"account_id": expense["id"], "debit": 1000, "narration": "Stationery"},
                    {"account_id": cash["id"], "credit": 1000, "narration": "Paid by cash"},
                ],
            },
        )
        assert voucher["voucher_no"] == "PV-00001"
        assert voucher["status"] == "PENDING_APPROVAL"

        detail = await AccountsService.get_voucher(TENANT, voucher["id"])
        assert detail["total_debit"] == 1000
        assert len(detail["lines"]) == 2

        await AccountsService.approve_voucher(TENANT, "approver", voucher["id"])
        await AccountsService.post_voucher(TENANT, "poster", voucher["id"])

        entries = await AccountsService.report(TENANT, "ledger")
        assert entries["summary"]["count"] == 2
        assert entries["summary"]["total_debit"] == 1000
        assert entries["summary"]["total_credit"] == 1000

        # The monkeypatch replaces the service's factory; use that same
        # factory directly for balance assertions.
        from app.modules.accounts import service as accounts_service

        async with accounts_service.get_session_factory()() as session:
            assert await AccountsService.account_balance(session, TENANT, cash["id"]) == -1000
            assert await AccountsService.account_balance(session, TENANT, expense["id"]) == 1000

        dashboard = await AccountsService.dashboard(TENANT)
        assert dashboard["total_expenses"] == 1000
        assert dashboard["total_income"] == 0
        assert dashboard["today_expenses"] == 1000

        # Cancellation never deletes rows — it appends reversing entries.
        await AccountsService.cancel_voucher(TENANT, "canceller", voucher["id"], "Duplicate entry")
        after = await AccountsService.report(TENANT, "ledger")
        assert after["summary"]["count"] == 4
        assert after["summary"]["total_debit"] == 2000
        assert after["summary"]["total_credit"] == 2000

        async with accounts_service.get_session_factory()() as session:
            assert await AccountsService.account_balance(session, TENANT, cash["id"]) == 0
            assert await AccountsService.account_balance(session, TENANT, expense["id"]) == 0

        # Every state change is audited.
        audit = await AccountsService.audit_events(TENANT)
        actions = {event["action"] for event in audit}
        assert {"created", "approved", "posted", "cancelled"} <= actions


@pytest.mark.asyncio
async def test_cheque_history_is_append_only(monkeypatch):
    await _engine_factory(monkeypatch)

    with tenant_scope(TENANT, role="admin"):
        cheque = await AccountsService.create_cheque(
            TENANT, "actor-1",
            {
                "cheque_no": "CHQ-001", "bank_name": "Test Bank",
                "cheque_date": TODAY.isoformat(), "amount": 500,
            },
        )
        assert cheque["status"] == "TO_BE_CLEARED"
        await AccountsService.transition_cheque(
            TENANT, "actor-1", cheque["id"], "SENT_FOR_CLEARANCE",
            {"deposit_date": (TODAY + timedelta(days=1)).isoformat()},
        )
        await AccountsService.transition_cheque(
            TENANT, "actor-1", cheque["id"], "CLEARED",
            {"clearance_date": (TODAY + timedelta(days=2)).isoformat()},
        )
        rows = await AccountsService.list_cheques(TENANT)
        assert rows[0]["status"] == "CLEARED"
        assert rows[0]["deposit_date"] == (TODAY + timedelta(days=1)).isoformat()

        from app.models import ChequeEvent
        from sqlalchemy import select

        from app.modules.accounts import service as accounts_service

        async with accounts_service.get_session_factory()() as session:
            events = (await session.execute(select(ChequeEvent))).scalars().all()
            assert [event.to_status for event in events] == [
                "TO_BE_CLEARED", "SENT_FOR_CLEARANCE", "CLEARED"
            ]


@pytest.mark.asyncio
async def test_fuel_total_is_backend_computed(monkeypatch):
    await _engine_factory(monkeypatch)

    with tenant_scope(TENANT, role="admin"):
        await AccountsService.create_vehicle(
            TENANT, {"vehicle_number": "AP01AB1234", "vehicle_name": "Bus 1"}
        )
        vehicles = await AccountsService.list_vehicles(TENANT)
        # A client-supplied total is deliberately ignored.
        entry = await AccountsService.create_fuel_entry(
            TENANT, "actor-1",
            {
                "entry_no": "FE-001", "entry_date": TODAY.isoformat(),
                "vehicle_id": vehicles[0]["id"], "fuel_type": "DIESEL",
                "fuel_station": "Fuel Stop", "quantity_litres": 10,
                "rate_per_litre": 95.5, "total_amount": 1,
            },
        )
        assert entry["total_amount"] == 955.0
        report = await AccountsService.report(TENANT, "fuel")
        assert report["summary"]["total_debit"] == 955.0


@pytest.mark.asyncio
async def test_fee_receipt_posts_to_ledger_once(monkeypatch):
    """The fee.paid bridge is idempotent and feeds the central ledger."""
    factory = await _engine_factory(monkeypatch)
    payload = {
        "receipt_id": "rcpt-1", "number": "RCPT-0001",
        "student_id": "stu-1", "amount": 2500, "mode": "CASH",
    }

    with tenant_scope(TENANT, role="admin"):
        async with factory() as session:
            first = await AccountsService.post_fee_receipt(session, TENANT, "system", payload)
            assert first["status"] == "POSTED"
            replay = await AccountsService.post_fee_receipt(session, TENANT, "system", payload)
            assert replay["duplicate"] is True
            await session.commit()

        ledger = await AccountsService.report(TENANT, "ledger")
        assert ledger["summary"]["count"] == 2
        assert ledger["summary"]["total_credit"] == 2500

        cash_income = await AccountsService.report(TENANT, "cash_incomes")
        assert cash_income["summary"]["total_debit"] == 2500

        dashboard = await AccountsService.dashboard(TENANT)
        assert dashboard["total_income"] == 2500
