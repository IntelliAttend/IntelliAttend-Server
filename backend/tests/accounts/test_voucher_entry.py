"""Voucher-entry workflow: balanced posting, idempotency, periods and edits.

The entry screen submits business fields only. These tests prove the service
derives the two ledger lines, enforces the accounting period, prevents
double-submits and keeps draft edits inside a transaction.
"""

from datetime import date, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.tenancy.context import tenant_scope
from app.models import (
    AcademicTerm,
    Account,
    AccountsSettings,
    Artifact,
    Cheque,
    FinancialYear,
    Institution,
    LedgerEntry,
    Voucher,
)
from app.models.base import Base
from app.modules.accounts.service import AccountsError, AccountsService

TENANT = "inst-voucher-entry"
from app.core.time import tenant_today

TODAY = tenant_today()


async def _setup(monkeypatch, *, allow_past=True, past_limit=365):
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add(Institution(id=TENANT, name="Voucher Test", slug="voucher-test"))
        session.add(AcademicTerm(id="qa-term-TENANT", institution_id=TENANT, code="2026-27-1", name="QA Term", academic_year="2026-27", semester="1", status="active"))
        session.add(
            AccountsSettings(
                institution_id=TENANT,
                financial_year_start_month=4,
                payment_modes=["CASH", "BANK_TRANSFER", "CHEQUE", "UPI", "NEFT", "RTGS", "OTHER"],
                allow_past_dates=allow_past,
                past_date_limit_days=past_limit,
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

    asset = await AccountsService.create_head(
        TENANT, "actor", {"code": "ASSET", "name": "Assets", "category": "ASSET"}
    )
    expense = await AccountsService.create_head(
        TENANT, "actor", {"code": "EXP", "name": "Student Expenses", "category": "EXPENSE"}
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
        {
            "code": "ACC-STUDENT",
            "name": "Student Expenses",
            "head_id": expense["id"],
            "account_type": "GENERAL",
        },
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
async def test_payment_entry_posts_balanced_ledger(monkeypatch):
    factory, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        result = await AccountsService.create_voucher_entry(
            TENANT, "actor", _payload(ids, idempotency_key="idem-1")
        )
        assert result["status"] == "POSTED"
        assert result["duplicate"] is not True
        assert result["party_name"] == "Sri Traders"
        assert result["total_debit"] == 1500.50
        assert len(result["lines"]) == 2
        assert result["lines"][0]["debit"] == 1500.50
        assert result["lines"][1]["credit"] == 1500.50
        assert result["voucher_no"] == "PV-00001"

        async with factory() as session:
            entries = (
                await session.execute(select(LedgerEntry))
            ).scalars().all()
            assert len(entries) == 2
            assert sum(entry.debit for entry in entries) == sum(
                entry.credit for entry in entries
            )
            vouchers = (await session.execute(select(Voucher))).scalars().all()
            assert len(vouchers) == 1
            assert vouchers[0].financial_year_id == "fy-current"
            assert vouchers[0].party_name == "Sri Traders"

        # Same idempotency key must not post twice.
        duplicate = await AccountsService.create_voucher_entry(
            TENANT, "actor", _payload(ids, idempotency_key="idem-1")
        )
        assert duplicate["duplicate"] is True
        assert duplicate["id"] == result["id"]

        async with factory() as session:
            assert len((await session.execute(select(Voucher))).scalars().all()) == 1
            assert len((await session.execute(select(LedgerEntry))).scalars().all()) == 2

        page = await AccountsService.list_vouchers_page(TENANT, {"page": 1, "page_size": 10})
        assert page["total"] == 1
        item = page["items"][0]
        assert item["head_name"] == "Student Expenses"
        assert item["account_name"] == "Student Expenses"
        assert item["created_by"] == "actor"

        dashboard = await AccountsService.dashboard(TENANT)
        assert dashboard["total_payments"] == 1500.50
        assert dashboard["total_receipts"] == 0
        assert dashboard["total_vouchers"] == 1
        assert dashboard["pending_approvals"] == 0
        assert dashboard["today_transactions"] == 1
        assert dashboard["monthly_transactions"] == 1


@pytest.mark.asyncio
async def test_voucher_with_captured_attachment_returns_filename(monkeypatch):
    """A voucher saved with a phone-captured R2 artifact must not 500.

    Artifact has no original_name column; _voucher_detail derives the file
    name from the tenant-scoped storage_path key.
    """
    factory, ids = await _setup(monkeypatch)
    async with factory() as session:
        session.add(
            Artifact(
                id="art-camera-capture",
                institution_id=TENANT,
                owner_id="actor",
                entity_type="voucher",
                entity_id=None,
                kind="voucher",
                storage_path=f"{TENANT}/artifacts/voucher/unbound/camera-capture-test.jpg",
                sha256="a" * 64,
                mime="image/jpeg",
                size_bytes=1024,
                security_status="clean",
                is_active=True,
            )
        )
        await session.commit()

    with tenant_scope(TENANT, role="admin"):
        result = await AccountsService.create_voucher_entry(
            TENANT,
            "actor",
            _payload(ids, idempotency_key="idem-capture", attachment_ids=["art-camera-capture"]),
        )
        assert result["status"] == "POSTED"
        assert len(result["attachments"]) == 1
        assert result["attachments"][0]["id"] == "art-camera-capture"
        assert result["attachments"][0]["file_name"] == "camera-capture-test.jpg"
        assert result["attachments"][0]["mime"] == "image/jpeg"


@pytest.mark.asyncio
async def test_receipt_debits_cash_and_credits_business(monkeypatch):
    _, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        result = await AccountsService.create_voucher_entry(
            TENANT,
            "actor",
            _payload(
                ids,
                voucher_type="RECEIPT",
                amount="2500",
                party_name="Parent",
                payment_mode="CASH",
            ),
        )
        by_account = {line["account_id"]: line for line in result["lines"]}
        assert by_account[ids["cash"]["id"]]["debit"] == 2500
        assert by_account[ids["account"]["id"]]["credit"] == 2500


@pytest.mark.asyncio
async def test_contra_transfer_ignores_payment_mode_and_balances_cash_bank(monkeypatch):
    _, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        result = await AccountsService.create_voucher_entry(
            TENANT,
            "actor",
            {
                "voucher_type": "CONTRA",
                "voucher_date": TODAY.isoformat(),
                "account_id": ids["bank"]["id"],
                "cash_account_id": ids["cash"]["id"],
                "payment_mode": "CHEQUE",
                "amount": "700",
                "narration": "Cash deposited into bank",
            },
        )
        by_account = {line["account_id"]: line for line in result["lines"]}
        # Contra credits the source (bank) and debits the destination (cash),
        # regardless of the stored payment mode.
        assert by_account[ids["bank"]["id"]]["credit"] == 700
        assert by_account[ids["cash"]["id"]]["debit"] == 700


@pytest.mark.asyncio
async def test_entry_validation_rejects_bad_amounts_and_modes(monkeypatch):
    _, ids = await _setup(monkeypatch, allow_past=False)
    with tenant_scope(TENANT, role="admin"):
        with pytest.raises(AccountsError, match="INVALID_AMOUNT"):
            await AccountsService.create_voucher_entry(
                TENANT, "actor", _payload(ids, amount="0")
            )
        with pytest.raises(AccountsError, match="PARTY_REQUIRED"):
            await AccountsService.create_voucher_entry(
                TENANT, "actor", _payload(ids, party_name="  ")
            )
        # Date restrictions removed: past dates are accepted (within FY).
        past = await AccountsService.create_voucher_entry(
            TENANT, "actor", _payload(ids, voucher_date=(TODAY - timedelta(days=1)).isoformat())
        )
        assert past["status"] in {"POSTED", "PENDING_APPROVAL", "DRAFT"}
        with pytest.raises(AccountsError, match="PAYMENT_MODE_ACCOUNT_MISMATCH"):
            await AccountsService.create_voucher_entry(
                TENANT, "actor", _payload(ids, cash_account_id=ids["bank"]["id"])
            )


@pytest.mark.asyncio
async def test_date_outside_financial_year_is_rejected(monkeypatch):
    _, ids = await _setup(monkeypatch, past_limit=0)
    with tenant_scope(TENANT, role="admin"):
        with pytest.raises(AccountsError, match="DATE_OUTSIDE_FINANCIAL_YEAR"):
            await AccountsService.create_voucher_entry(
                TENANT,
                "actor",
                _payload(ids, voucher_date=(TODAY - timedelta(days=400)).isoformat()),
            )


@pytest.mark.asyncio
async def test_draft_can_be_edited_then_posted(monkeypatch):
    factory, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        draft = await AccountsService.create_voucher_entry(
            TENANT, "actor", _payload(ids, save_as_draft=True)
        )
        assert draft["status"] == "DRAFT"
        async with factory() as session:
            assert len((await session.execute(select(LedgerEntry))).scalars().all()) == 0

        updated = await AccountsService.update_voucher_entry(
            TENANT,
            "editor",
            draft["id"],
            _payload(ids, amount="999.99", narration="Corrected amount"),
        )
        assert updated["status"] == "POSTED"
        assert updated["total_debit"] == 999.99
        assert updated["updated_by"] == "editor"

        async with factory() as session:
            entries = (await session.execute(select(LedgerEntry))).scalars().all()
            assert len(entries) == 2
            assert float(sum(entry.debit for entry in entries)) == 999.99
            rows = (await session.execute(select(Voucher))).scalars().all()
            assert len(rows) == 1
            assert rows[0].id == draft["id"]

        with pytest.raises(AccountsError, match="VOUCHER_NOT_EDITABLE"):
            await AccountsService.update_voucher_entry(
                TENANT, "editor", draft["id"], _payload(ids, amount="10")
            )


@pytest.mark.asyncio
async def test_cancel_reverses_ledger_without_deleting_history(monkeypatch):
    factory, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        result = await AccountsService.create_voucher_entry(TENANT, "actor", _payload(ids))
        await AccountsService.cancel_voucher(TENANT, "canceller", result["id"], "Wrong head")
        async with factory() as session:
            entries = (
                await session.execute(select(LedgerEntry))
            ).scalars().all()
            assert len(entries) == 4  # two original lines + two reversals
            assert sum(entry.debit for entry in entries) == sum(
                entry.credit for entry in entries
            )
            voucher = (
                await session.execute(select(Voucher).where(Voucher.id == result["id"]))
            ).scalar_one()
            assert voucher.status == "CANCELLED"
            assert voucher.cancellation_reason == "Wrong head"


@pytest.mark.asyncio
async def test_manage_vouchers_contract_and_exports(monkeypatch):
    factory, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        config = await AccountsService.voucher_config(TENANT)
        labels = {item["value"]: item["label"] for item in config["statuses"]}
        assert labels["POSTED"] == "Active"
        assert labels["PENDING_APPROVAL"] == "Pending"
        assert "CASH" in config["payment_modes"]
        assert {item["value"] for item in config["voucher_types"]} >= {
            "PAYMENT", "RECEIPT", "CONTRA", "JOURNAL"
        }

        result = await AccountsService.create_voucher_entry(
            TENANT,
            "actor",
            _payload(
                ids,
                cash_account_id=ids["bank"]["id"],
                payment_mode="CHEQUE",
                reference_no="CHQ-7788",
                cheque_no="CHQ-7788",
                cheque_date=TODAY.isoformat(),
                bank_name="Main Bank",
            ),
        )
        page = await AccountsService.list_vouchers_page(TENANT, {"page": 1, "page_size": 10})
        item = page["items"][0]
        assert "Student Expenses" in item["debit_account_name"]
        assert "Cash in Hand" in item["credit_account_name"] or "Bank" in item["credit_account_name"]
        assert item["cheque_no"] == "CHQ-7788"
        assert item["cheque_date"] == TODAY.isoformat()
        assert item["bank_name"] == "Main Bank"
        assert item["remarks"] == "Stationery purchase"

        async with factory() as session:
            cheque = (await session.execute(select(Cheque))).scalar_one()
            assert cheque.voucher_id == result["id"]
            assert cheque.status == "TO_BE_CLEARED"
            assert cheque.amount == result["total_debit"]

        detail = await AccountsService.get_voucher(TENANT, result["id"])
        assert detail["debit_account_name"] == item["debit_account_name"]
        assert detail["cheque_no"] == "CHQ-7788"

        excel = await AccountsService.export_vouchers(TENANT, {}, "excel")
        assert excel[:2] == b"PK"
        register_pdf = await AccountsService.export_vouchers(TENANT, {}, "pdf")
        assert register_pdf.startswith(b"%PDF")
        single_pdf = await AccountsService.voucher_pdf(TENANT, result["id"])
        assert single_pdf.startswith(b"%PDF")


@pytest.mark.asyncio
async def test_cheque_register_follows_edits_and_cancellation(monkeypatch):
    factory, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        draft = await AccountsService.create_voucher_entry(
            TENANT,
            "actor",
            _payload(
                ids,
                cash_account_id=ids["bank"]["id"],
                payment_mode="CHEQUE",
                save_as_draft=True,
                cheque_no="CHQ-9001",
                cheque_date=TODAY.isoformat(),
                bank_name="Main Bank",
            ),
        )
        assert draft["cheque_no"] == "CHQ-9001"

        async with factory() as session:
            assert (await session.execute(select(Cheque))).scalar_one().status == "TO_BE_CLEARED"

        # Switching a draft back to cash removes the pending cheque row.
        updated = await AccountsService.update_voucher_entry(
            TENANT,
            "actor",
            draft["id"],
            _payload(ids, cash_account_id=ids["cash"]["id"], payment_mode="CASH"),
        )
        assert updated["payment_mode"] == "CASH"
        assert updated["cheque_no"] is None
        async with factory() as session:
            assert (await session.execute(select(Cheque))).scalars().all() == []

        # Cancelling a posted cheque voucher keeps history and cancels the cheque.
        posted = await AccountsService.create_voucher_entry(
            TENANT,
            "actor",
            _payload(
                ids,
                cash_account_id=ids["bank"]["id"],
                payment_mode="CHEQUE",
                cheque_no="CHQ-9002",
            ),
        )
        await AccountsService.cancel_voucher(TENANT, "canceller", posted["id"], "Duplicate payment")
        async with factory() as session:
            cheque = (
                await session.execute(select(Cheque).where(Cheque.voucher_id == posted["id"]))
            ).scalar_one()
            assert cheque.status == "CANCELLED"


@pytest.mark.asyncio
async def test_cancelled_voucher_is_excluded_from_dashboard_totals(monkeypatch):
    _, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        created = await AccountsService.create_voucher_entry(
            TENANT, "actor", _payload(ids, idempotency_key="idem-cancel-dashboard")
        )
        before = await AccountsService.dashboard(TENANT)
        assert before["total_expenses"] == 1500.50

        cancelled = await AccountsService.cancel_voucher(
            TENANT, "actor", created["id"], "QA cancellation"
        )
        assert cancelled["status"] == "CANCELLED"

        after = await AccountsService.dashboard(TENANT)
        assert after["total_expenses"] == 0.0
        assert after["today_expenses"] == 0.0
        assert sum(bucket["expense"] for bucket in after["analytics"]["yearly"]) == 0.0


@pytest.mark.asyncio
async def test_backdated_voucher_is_not_counted_in_today_totals(monkeypatch):
    _, ids = await _setup(monkeypatch)
    backdated = (TODAY - timedelta(days=3)).isoformat()
    with tenant_scope(TENANT, role="admin"):
        await AccountsService.create_voucher_entry(
            TENANT, "actor", _payload(ids, voucher_date=backdated, idempotency_key="idem-backdated")
        )
        dashboard = await AccountsService.dashboard(TENANT)
        assert dashboard["total_expenses"] == 1500.50
        assert dashboard["today_expenses"] == 0.0
        assert dashboard["today_transactions"] == 0


@pytest.mark.asyncio
async def test_cancel_then_repost_counts_only_active_voucher(monkeypatch):
    _, ids = await _setup(monkeypatch)
    with tenant_scope(TENANT, role="admin"):
        first = await AccountsService.create_voucher_entry(
            TENANT, "actor", _payload(ids, idempotency_key="idem-first")
        )
        await AccountsService.cancel_voucher(TENANT, "actor", first["id"], "Superseded")
        await AccountsService.create_voucher_entry(
            TENANT,
            "actor",
            _payload(ids, idempotency_key="idem-repost", voucher_no="PV-00002"),
        )
        dashboard = await AccountsService.dashboard(TENANT)
        assert dashboard["total_expenses"] == 1500.50
        assert dashboard["today_expenses"] == 1500.50
        assert sum(b["expense"] for b in dashboard["analytics"]["yearly"]) == 1500.50
