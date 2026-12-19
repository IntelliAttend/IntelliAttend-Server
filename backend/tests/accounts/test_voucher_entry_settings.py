"""Accounts Settings (simplified) + payment-method persistence.

Covers: simplified settings persistence, payment methods saved per tenant and
available to voucher entry, removed date/period/backdate restrictions no longer
block valid entry, and existing vouchers remain accessible.
"""

from datetime import date, timedelta

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.tenancy.context import tenant_scope
from app.models import AccountsSettings, FinancialYear, Institution
from app.models.academic_term import AcademicTerm
from app.models.base import Base
from app.modules.accounts.service import AccountsError, AccountsService

TENANT = "inst-entry-settings"
TODAY = date.today()


async def _setup(monkeypatch, *, settings_row=True):
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(Institution(id=TENANT, name="Settings Test", slug="settings-test"))
        session.add(AcademicTerm(id="qa-term-TENANT", institution_id=TENANT, code="2026-27-1", name="QA Term", academic_year="2026-27", semester="1", status="active"))
        if settings_row:
            session.add(
                AccountsSettings(
                    institution_id=TENANT,
                    financial_year_start_month=4,
                    payment_modes=["CASH", "BANK_TRANSFER", "CHEQUE", "UPI", "NEFT", "RTGS", "OTHER"],
                    allow_past_dates=True,
                    past_date_limit_days=365,
                )
            )
        fy_start = date(TODAY.year - 1, 4, 1) if TODAY.month < 4 else date(TODAY.year, 4, 1)
        session.add(
            FinancialYear(
                id="fy-current",
                institution_id=TENANT,
                code="FY2026-27",
                name="FY 2026-27",
                starts_on=fy_start,
                ends_on=date(fy_start.year + 1, 3, 31),
            )
        )
        await session.commit()
    monkeypatch.setattr("app.modules.accounts.service.get_session_factory", lambda: factory)

    asset = await AccountsService.create_head(
        TENANT, "actor", {"code": "ASSET", "name": "Assets", "category": "ASSET"}
    )
    expense = await AccountsService.create_head(
        TENANT, "actor", {"code": "EXP", "name": "Expenses", "category": "EXPENSE"}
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
    student = await AccountsService.create_account(
        TENANT,
        "actor",
        {"code": "ACC-X", "name": "General Expense", "head_id": expense["id"], "account_type": "GENERAL"},
    )
    return factory, {"cash": cash, "bank": bank, "head": expense, "account": student}


def _payload(ids, **overrides):
    payload = {
        "voucher_type": "PAYMENT",
        "voucher_date": TODAY.isoformat(),
        "party_name": "Sri Traders",
        "head_id": ids["head"]["id"],
        "account_id": ids["account"]["id"],
        "cash_account_id": ids["cash"]["id"],
        "payment_mode": "CASH",
        "amount": "1500.50",
        "narration": "Stationery purchase",
    }
    payload.update(overrides)
    return payload


@pytest.mark.asyncio
async def test_payment_methods_persist_and_feed_voucher_config(monkeypatch):
    _, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        saved = await AccountsService.update_settings(
            TENANT,
            "actor",
            {
                "payment_modes": ["CASH", "BANK_TRANSFER", "UPI"],
                "default_cash_account_id": ids["cash"]["id"],
                "default_bank_account_id": ids["bank"]["id"],
                "voucher_number_mode": "AUTO",
            },
        )
        assert saved["payment_modes"] == ["CASH", "BANK_TRANSFER", "UPI"]
        assert saved["default_cash_account_id"] == ids["cash"]["id"]
        assert saved["default_bank_account_id"] == ids["bank"]["id"]
        assert saved["voucher_number_mode"] == "AUTO"

        config = await AccountsService.voucher_config(TENANT)
        mode_values = [m["value"] for m in config["entry_rules"]["payment_modes"]]
        assert mode_values == ["CASH", "BANK_TRANSFER", "UPI"]
        assert config["entry_rules"]["default_cash_account_id"] == ids["cash"]["id"]
        assert config["entry_rules"]["default_bank_account_id"] == ids["bank"]["id"]


@pytest.mark.asyncio
async def test_added_payment_method_is_accepted_by_voucher_entry(monkeypatch):
    _, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        # Add a custom method (simulates "Add Payment Method" in settings)
        await AccountsService.update_settings(
            TENANT, "actor", {"payment_modes": ["CASH", "BANK_TRANSFER", "CARD"]}
        )
        result = await AccountsService.create_voucher_entry(
            TENANT, "actor", _payload(ids, payment_mode="CARD", cash_account_id=ids["bank"]["id"])
        )
        assert result["status"] == "POSTED"
        detail = await AccountsService.get_voucher(TENANT, result["id"])
        assert detail["payment_mode"] == "CARD"


@pytest.mark.asyncio
async def test_date_restrictions_removed_allow_old_backdated_entry(monkeypatch):
    factory, ids = await _setup(monkeypatch)
    # Use a date that is inside the configured FY but older than 365 days limit.
    fy_start = date(TODAY.year - 1, 4, 1) if TODAY.month < 4 else date(TODAY.year, 4, 1)
    old_date = (fy_start + timedelta(days=1)).isoformat()  # within FY, but can be very old relative to today
    with tenant_scope(TENANT, role="admin"):
        # Even if settings row contains old restrictive values, they must not block entry.
        await AccountsService.update_settings(
            TENANT,
            "actor",
            {
                "allow_past_dates": False,
                "past_date_limit_days": 1,
                "allow_future_dates": False,
                "period_lock_date": TODAY.isoformat(),
            },
        )
        saved = await AccountsService.create_voucher_entry(
            TENANT, "actor", _payload(ids, voucher_date=old_date, amount="100")
        )
        assert saved["status"] == "POSTED"
        # Existing/just-saved vouchers remain accessible.
        detail = await AccountsService.get_voucher(TENANT, saved["id"])
        assert detail["voucher_date"] == old_date


@pytest.mark.asyncio
async def test_manual_voucher_number_mode_persists(monkeypatch):
    _, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        saved = await AccountsService.update_settings(TENANT, "actor", {"voucher_number_mode": "MANUAL"})
        assert saved["voucher_number_mode"] == "MANUAL"
        with pytest.raises(AccountsError, match="VOUCHER_NUMBER_REQUIRED"):
            await AccountsService.create_voucher_entry(TENANT, "actor", _payload(ids))
        ok = await AccountsService.create_voucher_entry(
            TENANT, "actor", _payload(ids, voucher_no="MAN-001")
        )
        assert ok["voucher_no"] == "MAN-001"


@pytest.mark.asyncio
async def test_duplicate_payment_method_is_deduped(monkeypatch):
    await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        saved = await AccountsService.update_settings(
            TENANT, "actor", {"payment_modes": ["CASH", "cash", "UPI", "UPI"]}
        )
        assert saved["payment_modes"] == ["CASH", "UPI"]
