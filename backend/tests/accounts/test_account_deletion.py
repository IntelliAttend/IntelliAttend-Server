"""Account removal safeguards.

Deleting an account is a soft delete (is_active=False) that preserves the
account row, its audit trail and all accounting history. Removal is blocked
while the account is referenced by vouchers (voucher lines), ledger entries,
opening records, fuel entries, cheques or the default account settings.
"""

from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.tenancy.context import tenant_scope
from app.models import Institution
from app.models.academic_term import AcademicTerm
from app.models.base import Base
from app.modules.accounts.service import AccountsError, AccountsService

TENANT = "inst-acct-del"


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
        session.add(Institution(id=TENANT, name="Account Del", slug="acct-del"))
        session.add(AcademicTerm(id="qa-term-TENANT", institution_id=TENANT, code="2026-27-1", name="QA Term", academic_year="2026-27", semester="1", status="active"))
        await session.commit()
    monkeypatch.setattr("app.modules.accounts.service.get_session_factory", lambda: factory)
    return factory


@pytest.mark.asyncio
async def test_delete_account_not_found(monkeypatch):
    await _setup(monkeypatch)
    with pytest.raises(AccountsError, match="ACCOUNT_NOT_FOUND"):
        await AccountsService.delete_account(TENANT, "actor", "missing-id")


@pytest.mark.asyncio
async def test_delete_account_soft_deletes_unused_account(monkeypatch):
    await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        asset = await AccountsService.create_head(
            TENANT, "actor", {"code": "ASSET", "name": "Assets", "category": "ASSET"}
        )
        unused = await AccountsService.create_account(
            TENANT, "actor",
            {"code": "UNUSED", "name": "Unused account", "head_id": asset["id"], "account_type": "GENERAL"},
        )
        accounts = await AccountsService.list_accounts(TENANT)
        assert any(account["id"] == unused["id"] for account in accounts)

        result = await AccountsService.delete_account(TENANT, "actor", unused["id"])
        assert result == {"id": unused["id"], "deleted": True}

        from app.modules.accounts import service as accounts_service

        async with accounts_service.get_session_factory()() as session:
            from app.models import Account

            row = (
                await session.execute(
                    select(Account).where(Account.id == unused["id"])
                )
            ).scalar_one()
            assert row.is_active is False

        remaining = await AccountsService.list_accounts(TENANT)
        assert all(account["id"] != unused["id"] for account in remaining)

        audit = await AccountsService.audit_events(TENANT)
        assert any(event["entity_type"] == "account" and event["action"] == "deleted" for event in audit)


@pytest.mark.asyncio
async def test_delete_account_blocked_when_referenced(monkeypatch):
    await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        asset = await AccountsService.create_head(
            TENANT, "actor", {"code": "ASSET", "name": "Assets", "category": "ASSET"}
        )
        expense_head = await AccountsService.create_head(
            TENANT, "actor", {"code": "EXP", "name": "Expenses", "category": "EXPENSE"}
        )
        cash = await AccountsService.create_account(
            TENANT, "actor",
            {"code": "CASH", "name": "Cash", "head_id": asset["id"], "account_type": "CASH"},
        )
        expense = await AccountsService.create_account(
            TENANT, "actor",
            {"code": "OFFEXP", "name": "Office Expenses", "head_id": expense_head["id"], "account_type": "GENERAL"},
        )
        voucher = await AccountsService.create_voucher(
            TENANT, "actor",
            {
                "voucher_date": date.today().isoformat(), "voucher_type": "PAYMENT",
                "lines": [
                    {"account_id": expense["id"], "debit": 100},
                    {"account_id": cash["id"], "credit": 100},
                ],
            },
        )
        with pytest.raises(AccountsError, match="ACCOUNT_IN_USE"):
            await AccountsService.delete_account(TENANT, "actor", cash["id"])

        # The account is untouched.
        accounts = await AccountsService.list_accounts(TENANT)
        assert any(account["id"] == cash["id"] for account in accounts)
