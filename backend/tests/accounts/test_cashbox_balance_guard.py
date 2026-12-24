"""Cashbox cap: payment vouchers cannot exceed available Cash / UPI-Bank balance."""

import pytest

from app.core.tenancy.context import tenant_scope
from app.modules.accounts.service import AccountsError, AccountsService
from tests.accounts.test_accounts_service import TENANT, TODAY, _engine_factory


@pytest.mark.asyncio
async def test_payment_voucher_blocked_when_mode_balance_insufficient(monkeypatch):
    await _engine_factory(monkeypatch)
    monkeypatch.setenv("ENFORCE_CASHBOX_BALANCE_IN_TESTS", "1")

    async def _zero_box(session):
        return {
            "cash_collected": 0.0, "upi_bank_collected": 0.0,
            "cash_available": 0.0, "upi_bank_available": 0.0,
            "cash_paid": 0.0, "upi_bank_paid": 0.0, "total_spent": 0.0,
            "collections_by_mode": {}, "voucher_paid_by_mode": {},
        }

    monkeypatch.setattr("app.services.fee_service.cashbox_summary", _zero_box)

    with tenant_scope(TENANT, role="admin"):
        asset = await AccountsService.create_head(TENANT, "actor-1", {"code": "ASSET", "name": "Assets", "category": "ASSET"})
        expense_head = await AccountsService.create_head(TENANT, "actor-1", {"code": "EXPENSE", "name": "Expenses", "category": "EXPENSE"})
        cash = await AccountsService.create_account(TENANT, "actor-1", {"code": "CASH", "name": "Cash", "head_id": asset["id"], "account_type": "CASH"})
        bank = await AccountsService.create_account(TENANT, "actor-1", {"code": "BANK", "name": "Bank", "head_id": asset["id"], "account_type": "BANK"})
        expense = await AccountsService.create_account(TENANT, "actor-1", {"code": "OFFEXP", "name": "Office Expenses", "head_id": expense_head["id"], "account_type": "GENERAL"})

        base = {
            "voucher_type": "PAYMENT", "voucher_date": TODAY.isoformat(),
            "party_name": "Worker", "head_id": expense_head["id"],
            "account_id": expense["id"], "amount": "100.00",
        }
        with pytest.raises(AccountsError, match="INSUFFICIENT_CASH_BALANCE"):
            await AccountsService.create_voucher_entry(
                TENANT, "actor-1", {**base, "voucher_no": "PV-CAP-CASH", "payment_mode": "CASH", "cash_account_id": cash["id"]},
            )
        with pytest.raises(AccountsError, match="INSUFFICIENT_UPI_BALANCE"):
            await AccountsService.create_voucher_entry(
                TENANT, "actor-1", {**base, "voucher_no": "PV-CAP-UPI", "payment_mode": "UPI", "cash_account_id": bank["id"]},
            )

        # With available balance, the same payment is allowed.
        async def _funded_box(session):
            return {**await _zero_box(session), "cash_available": 500.0, "upi_bank_available": 500.0}

        monkeypatch.setattr("app.services.fee_service.cashbox_summary", _funded_box)
        saved = await AccountsService.create_voucher_entry(
            TENANT, "actor-1", {**base, "voucher_no": "PV-CAP-OK", "payment_mode": "CASH", "cash_account_id": cash["id"]},
        )
        assert saved["voucher_no"] == "PV-CAP-OK"
