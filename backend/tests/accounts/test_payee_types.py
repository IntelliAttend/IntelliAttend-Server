"""Payee Type master: settings CRUD, voucher linkage, isolation and history.

The "Payee Type" dropdown is a tenant-scoped master (``payee_types``) managed
from Accounts Settings; vouchers reference it by FK. Deactivation only hides
it from new vouchers; historical vouchers keep their category.
"""

from datetime import date

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.tenancy.context import tenant_scope
from app.models import AccountsSettings, FinancialYear, Institution
from app.models.academic_term import AcademicTerm
from app.models.base import Base
from app.modules.accounts.service import AccountsError, AccountsService

TENANT = "inst-payee"
OTHER_TENANT = "inst-payee-other"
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
        session.add(Institution(id=TENANT, name="Payee Test", slug="payee-test"))
        session.add(AcademicTerm(id="qa-term-TENANT", institution_id=TENANT, code="2026-27-1", name="QA Term", academic_year="2026-27", semester="1", status="active"))
        session.add(Institution(id=OTHER_TENANT, name="Other", slug="payee-other"))
        session.add(AcademicTerm(id="qa-term-OTHER_TENANT", institution_id=OTHER_TENANT, code="2026-27-1", name="QA Term", academic_year="2026-27", semester="1", status="active"))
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
                id="fy-payee",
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
        TENANT, "actor",
        {"code": "CASH", "name": "Cash in Hand", "head_id": asset["id"], "account_type": "CASH"},
    )
    general = await AccountsService.create_account(
        TENANT, "actor",
        {"code": "ACC-X", "name": "General Expense", "head_id": expense["id"], "account_type": "GENERAL"},
    )
    return {"cash": cash, "head": expense, "account": general}


def _payload(ids, **overrides):
    payload = {
        "voucher_type": "PAYMENT",
        "voucher_date": TODAY.isoformat(),
        "party_name": "Ramesh Kumar",
        "head_id": ids["head"]["id"],
        "account_id": ids["account"]["id"],
        "cash_account_id": ids["cash"]["id"],
        "payment_mode": "CASH",
        "amount": "25000.00",
        "narration": "December salary",
        "save_as_draft": True,
    }
    payload.update(overrides)
    return payload


@pytest.mark.asyncio
async def test_payee_type_management_lifecycle(monkeypatch):
    await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        teacher = await AccountsService.create_payee_type(
            TENANT, "actor",
            {"name": "Teacher", "code": "TEACHER", "description": "Teaching staff", "display_order": 1},
        )
        vendor = await AccountsService.create_payee_type(
            TENANT, "actor", {"name": "Vendor", "display_order": 5}
        )
        assert vendor["code"] == "VENDOR"

        rows = await AccountsService.list_payee_types(TENANT)
        assert [row["name"] for row in rows] == ["Teacher", "Vendor"]

        with pytest.raises(AccountsError, match="PAYEE_TYPE_CODE_EXISTS"):
            await AccountsService.create_payee_type(
                TENANT, "actor", {"name": "Teacher 2", "code": "teacher"}
            )
        with pytest.raises(AccountsError, match="PAYEE_TYPE_NAME_EXISTS"):
            await AccountsService.create_payee_type(
                TENANT, "actor", {"name": "teacher", "code": "T2"}
            )

        await AccountsService.set_default_payee_type(TENANT, "actor", teacher["id"])
        await AccountsService.set_default_payee_type(TENANT, "actor", vendor["id"])
        rows = await AccountsService.list_payee_types(TENANT)
        assert [row["name"] for row in rows if row["is_default"]] == ["Vendor"]
        assert rows[0]["name"] == "Vendor"

        toggled = await AccountsService.toggle_payee_type(TENANT, "actor", vendor["id"])
        assert toggled["is_active"] is False
        assert toggled["is_default"] is False
        active = await AccountsService.list_payee_types(TENANT, include_inactive=False)
        assert [row["name"] for row in active] == ["Teacher"]

        with tenant_scope(OTHER_TENANT, role="admin"):
            assert await AccountsService.list_payee_types(OTHER_TENANT) == []
            with pytest.raises(AccountsError, match="PAYEE_TYPE_NOT_FOUND"):
                await AccountsService.update_payee_type(
                    OTHER_TENANT, "actor", teacher["id"], {"name": "Hijacked"}
                )

        await AccountsService.delete_payee_type(TENANT, "actor", vendor["id"])
        rows = await AccountsService.list_payee_types(TENANT)
        assert [row["name"] for row in rows] == ["Teacher"]
        recreated = await AccountsService.create_payee_type(
            TENANT, "actor", {"name": "Vendor", "code": "VENDOR"}
        )
        assert recreated["id"] != vendor["id"]


@pytest.mark.asyncio
async def test_payee_type_on_voucher_and_history(monkeypatch):
    ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        teacher = await AccountsService.create_payee_type(
            TENANT, "actor", {"name": "Teacher", "code": "TEACHER"}
        )
        saved = await AccountsService.create_voucher_entry(
            TENANT, "actor", _payload(ids, payee_type_id=teacher["id"])
        )
        assert saved["payee_type_id"] == teacher["id"]
        assert saved["payee_type_name"] == "Teacher"

        listed = (await AccountsService.list_vouchers_page(TENANT, {}))["items"]
        assert listed[0]["payee_type_name"] == "Teacher"

        await AccountsService.toggle_payee_type(TENANT, "actor", teacher["id"])
        with pytest.raises(AccountsError, match="PAYEE_TYPE_INACTIVE"):
            await AccountsService.create_voucher_entry(
                TENANT, "actor", _payload(ids, payee_type_id=teacher["id"])
            )
        with pytest.raises(AccountsError, match="PAYEE_TYPE_IN_USE"):
            await AccountsService.delete_payee_type(TENANT, "actor", teacher["id"])

        detail = await AccountsService.get_voucher(TENANT, saved["id"])
        assert detail["payee_type_name"] == "Teacher"
        updated = await AccountsService.update_voucher_entry(
            TENANT, "actor", saved["id"], _payload(ids, payee_type_id=teacher["id"])
        )
        assert updated["payee_type_name"] == "Teacher"

        with pytest.raises(AccountsError, match="PAYEE_TYPE_NOT_FOUND"):
            await AccountsService.create_voucher_entry(
                TENANT, "actor", _payload(ids, payee_type_id="missing")
            )
