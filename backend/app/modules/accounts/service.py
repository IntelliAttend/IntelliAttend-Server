"""Accounts Management service.

The ledger is append-only and authoritative. Voucher posting, cancellation,
cheque transitions and fuel/vehicle approvals run in transactions. All balances
are computed from ledger entries; no mutable balance column is trusted.
"""

import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select

VOUCHER_TYPES = ("PAYMENT", "RECEIPT", "CONTRA", "JOURNAL", "DEBIT_NOTE", "CREDIT_NOTE")
ACCOUNT_TYPES = ("CASH", "BANK", "RECEIVABLE", "PAYABLE", "GENERAL")
HEAD_CATEGORIES = ("ASSET", "LIABILITY", "INCOME", "EXPENSE", "CAPITAL")
CHEQUE_STATES = ("TO_BE_CLEARED", "SENT_FOR_CLEARANCE", "CLEARED", "BOUNCED", "CANCELLED")


class AccountsError(ValueError):
    """Expected, user-facing accounts validation error."""


def _id() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(UTC)


def _dec(value: Any) -> Decimal:
    try:
        return Decimal(str(value or 0))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise AccountsError("INVALID_AMOUNT") from exc


def _money(value: Decimal | None) -> float:
    return float(value or 0)


def _date(value: Any) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError) as exc:
        raise AccountsError("INVALID_DATE") from exc


def _json(value: Any) -> str | None:
    return json.dumps(value, default=str) if value is not None else None


def _audit(
    session: Any,
    tenant_id: str,
    entity_type: str,
    entity_id: str,
    action: str,
    actor_id: str | None,
    before: Any = None,
    after: Any = None,
    reason: str | None = None,
) -> None:
    session.add(
        _audit_row(tenant_id, entity_type, entity_id, action, actor_id, before, after, reason)
    )


def _audit_row(
    tenant_id: str,
    entity_type: str,
    entity_id: str,
    action: str,
    actor_id: str | None,
    before: Any,
    after: Any,
    reason: str | None,
):
    from app.models import AccountsAuditEvent

    return AccountsAuditEvent(
        id=_id(),
        institution_id=tenant_id,
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        actor_id=actor_id,
        before_state=_json(before),
        after_state=_json(after),
        reason=reason,
        created_at=_now(),
    )


class AccountsService:
    # ── settings ────────────────────────────────────────────────────────────
    @staticmethod
    async def get_settings(tenant_id: str) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            from app.models import AccountsSettings

            row = (
            await session.execute(
                select(AccountsSettings).where(
                    AccountsSettings.institution_id == tenant_id
                )
            )
        ).scalar_one_or_none()
            if row is None:
                return {
                    "institution_id": tenant_id,
                    "financial_year_start_month": 4,
                    "base_currency": "INR",
                    "dual_approval_ceiling": 0.0,
                    "default_cash_account_id": None,
                    "default_bank_account_id": None,
                }
            return {
                "institution_id": row.institution_id,
                "financial_year_start_month": row.financial_year_start_month,
                "base_currency": row.base_currency,
                "dual_approval_ceiling": _money(row.dual_approval_ceiling),
                "default_cash_account_id": row.default_cash_account_id,
                "default_bank_account_id": row.default_bank_account_id,
            }

    @staticmethod
    async def update_settings(tenant_id: str, actor_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            from app.models import AccountsSettings

            row = (
            await session.execute(
                select(AccountsSettings).where(
                    AccountsSettings.institution_id == tenant_id
                )
            )
        ).scalar_one_or_none()
            if row is None:
                row = AccountsSettings(institution_id=tenant_id)
                session.add(row)
            for key in (
                "financial_year_start_month",
                "base_currency",
                "dual_approval_ceiling",
                "default_cash_account_id",
                "default_bank_account_id",
            ):
                if key in data:
                    value = data[key]
                    if key == "dual_approval_ceiling":
                        value = _dec(value)
                    setattr(row, key, value)
            row.updated_by = actor_id
            row.updated_at = _now()
            await session.commit()
        return await AccountsService.get_settings(tenant_id)

    # ── chart of accounts ───────────────────────────────────────────────────
    @staticmethod
    async def list_heads(tenant_id: str) -> list[dict]:
        from app.models import AccountHead

        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    scope_select(select(AccountHead), AccountHead)
                    .where(AccountHead.institution_id == tenant_id)
                    .order_by(AccountHead.category, AccountHead.name)
                )
            ).scalars().all()
            return [
                {
                    "id": r.id, "code": r.code, "name": r.name, "category": r.category,
                    "parent_id": r.parent_id, "nature": r.nature, "is_active": r.is_active,
                }
                for r in rows
            ]

    @staticmethod
    async def create_head(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import AccountHead

        if data.get("category") not in HEAD_CATEGORIES:
            raise AccountsError("INVALID_HEAD_CATEGORY")
        if data.get("nature", "DEBIT") not in ("DEBIT", "CREDIT"):
            raise AccountsError("INVALID_NATURE")
        factory = get_session_factory()
        async with factory() as session:
            row = AccountHead(
                id=_id(), institution_id=tenant_id, code=data["code"], name=data["name"],
                category=data["category"], parent_id=data.get("parent_id"),
                nature=data.get("nature", "DEBIT"), is_active=data.get("is_active", True),
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                raise AccountsError("DUPLICATE_HEAD_CODE") from exc
            _audit(session, tenant_id, "account_head", row.id, "created", actor_id, after={"code": row.code})
            await session.commit()
        return {"id": row.id, "code": row.code, "name": row.name}

    @staticmethod
    async def list_accounts(tenant_id: str) -> list[dict]:
        from app.models import Account, AccountHead

        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    scope_select(select(Account, AccountHead.name), Account)
                    .join(AccountHead, AccountHead.id == Account.head_id)
                    .where(Account.institution_id == tenant_id)
                    .order_by(Account.name)
                )
            ).all()
            return [
                {
                    "id": a.id, "code": a.code, "name": a.name, "head_id": a.head_id,
                    "head_name": hname, "account_type": a.account_type,
                    "bank_name": a.bank_name, "opening_balance": _money(a.opening_balance),
                    "opening_nature": a.opening_nature, "is_active": a.is_active,
                }
                for a, hname in rows
            ]

    @staticmethod
    async def create_account(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import Account

        if data.get("account_type", "GENERAL") not in ACCOUNT_TYPES:
            raise AccountsError("INVALID_ACCOUNT_TYPE")
        factory = get_session_factory()
        async with factory() as session:
            row = Account(
                id=_id(), institution_id=tenant_id, head_id=data["head_id"],
                code=data["code"], name=data["name"],
                account_type=data.get("account_type", "GENERAL"),
                bank_name=data.get("bank_name"), bank_account_number=data.get("bank_account_number"),
                branch=data.get("branch"), ifsc=data.get("ifsc"),
                opening_balance=_dec(data.get("opening_balance", 0)),
                opening_nature=data.get("opening_nature", "DEBIT"),
                is_active=data.get("is_active", True),
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                raise AccountsError("DUPLICATE_ACCOUNT_CODE") from exc
            _audit(session, tenant_id, "account", row.id, "created", actor_id, after={"code": row.code})
            await session.commit()
        return {"id": row.id, "code": row.code, "name": row.name}

    # ── vouchers ────────────────────────────────────────────────────────────
    @staticmethod
    async def _next_voucher_no(session: Any, tenant_id: str, voucher_type: str) -> str:
        from app.models import VoucherSequence

        stmt = (
            select(VoucherSequence)
            .where(
                VoucherSequence.institution_id == tenant_id,
                VoucherSequence.voucher_type == voucher_type,
                VoucherSequence.financial_year_id.is_(None),
            )
            .with_for_update()
        )
        seq = (await session.execute(stmt)).scalar_one_or_none()
        if seq is None:
            seq = VoucherSequence(
                id=_id(), institution_id=tenant_id, voucher_type=voucher_type,
                prefix={"PAYMENT": "PV", "RECEIPT": "RV", "CONTRA": "CV", "JOURNAL": "JV",
                        "DEBIT_NOTE": "DN", "CREDIT_NOTE": "CN"}.get(voucher_type, "JV"),
                last_number=0,
            )
            session.add(seq)
            await session.flush()
        seq.last_number += 1
        return f"{seq.prefix}-{seq.last_number:05d}"

    @staticmethod
    async def create_voucher(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import Account, AccountHead, Voucher, VoucherLine

        voucher_type = data.get("voucher_type")
        if voucher_type not in VOUCHER_TYPES:
            raise AccountsError("INVALID_VOUCHER_TYPE")
        lines = data.get("lines") or []
        if len(lines) < 2:
            raise AccountsError("VOUCHER_NEEDS_TWO_LINES")
        total_debit = Decimal("0")
        total_credit = Decimal("0")
        normalized = []
        for index, line in enumerate(lines, start=1):
            debit = _dec(line.get("debit", 0))
            credit = _dec(line.get("credit", 0))
            if debit < 0 or credit < 0 or (debit > 0 and credit > 0):
                raise AccountsError("INVALID_VOUCHER_LINE")
            total_debit += debit
            total_credit += credit
            normalized.append((line, debit, credit, index))
        if total_debit <= 0 or total_debit != total_credit:
            raise AccountsError("UNBALANCED_VOUCHER")

        factory = get_session_factory()
        async with factory() as session:
            voucher_no = await AccountsService._next_voucher_no(session, tenant_id, voucher_type)
            row = Voucher(
                id=_id(), institution_id=tenant_id, voucher_no=voucher_no,
                voucher_date=_date(data.get("voucher_date")), voucher_type=voucher_type,
                source_domain=data.get("source_domain", "ACCOUNTS"),
                campus_id=data.get("campus_id"), payment_mode=data.get("payment_mode", "CASH"),
                reference_no=data.get("reference_no"), description=data.get("description"),
                remarks=data.get("remarks"), total_debit=total_debit, total_credit=total_credit,
                status="PENDING_APPROVAL", created_by=actor_id,
            )
            session.add(row)
            for line, debit, credit, index in normalized:
                account = (
                    await session.execute(
                        select(Account).where(
                            Account.institution_id == tenant_id,
                            Account.id == line["account_id"],
                        )
                    )
                ).scalar_one_or_none()
                head_id = line.get("head_id") or (account.head_id if account else None)
                head = (
                    await session.execute(
                        select(AccountHead).where(
                            AccountHead.institution_id == tenant_id,
                            AccountHead.id == head_id,
                        )
                    )
                ).scalar_one_or_none() if head_id else None
                if (
                    account is None
                    or account.institution_id != tenant_id
                    or head is None
                    or head.institution_id != tenant_id
                ):
                    raise AccountsError("INVALID_VOUCHER_ACCOUNT")
                session.add(
                    VoucherLine(
                        id=_id(), institution_id=tenant_id, voucher_id=row.id,
                        account_id=account.id, head_id=head.id, debit=debit, credit=credit,
                        narration=line.get("narration"), line_order=index,
                    )
                )
            await session.commit()
            _audit(session, tenant_id, "voucher", row.id, "created", actor_id,
                   after={"voucher_no": row.voucher_no, "total": _money(total_debit)})
            await session.commit()
        return {"id": row.id, "voucher_no": row.voucher_no, "status": row.status}

    @staticmethod
    async def list_vouchers(tenant_id: str, filters: dict | None = None) -> list[dict]:
        from app.models import Voucher

        filters = filters or {}
        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(Voucher), Voucher).where(Voucher.institution_id == tenant_id)
            if filters.get("voucher_type"):
                stmt = stmt.where(Voucher.voucher_type == filters["voucher_type"])
            if filters.get("status"):
                stmt = stmt.where(Voucher.status == filters["status"])
            if filters.get("date_from"):
                stmt = stmt.where(Voucher.voucher_date >= _date(filters["date_from"]))
            if filters.get("date_to"):
                stmt = stmt.where(Voucher.voucher_date <= _date(filters["date_to"]))
            if filters.get("search"):
                stmt = stmt.where(Voucher.voucher_no.ilike(f"%{filters['search']}%"))
            rows = (await session.execute(stmt.order_by(Voucher.voucher_date.desc()).limit(500))).scalars().all()
            return [
                {
                    "id": r.id, "voucher_no": r.voucher_no, "voucher_date": r.voucher_date.isoformat(),
                    "voucher_type": r.voucher_type, "source_domain": r.source_domain,
                    "total_debit": _money(r.total_debit), "total_credit": _money(r.total_credit),
                    "status": r.status, "payment_mode": r.payment_mode,
                }
                for r in rows
            ]

    @staticmethod
    async def get_voucher(tenant_id: str, voucher_id: str) -> dict:
        from app.models import Account, Voucher, VoucherLine

        factory = get_session_factory()
        async with factory() as session:
            row = (
            await session.execute(
                select(Voucher).where(
                    Voucher.institution_id == tenant_id,
                    Voucher.id == voucher_id,
                )
            )
        ).scalar_one_or_none()
            if row is None or row.institution_id != tenant_id:
                raise AccountsError("VOUCHER_NOT_FOUND")
            lines = (
                await session.execute(
                    select(VoucherLine, Account.name)
                    .join(Account, Account.id == VoucherLine.account_id)
                    .where(
                        VoucherLine.institution_id == tenant_id,
                        VoucherLine.voucher_id == row.id,
                    )
                    .order_by(VoucherLine.line_order)
                )
            ).all()
            return {
                "id": row.id, "voucher_no": row.voucher_no, "voucher_date": row.voucher_date.isoformat(),
                "voucher_type": row.voucher_type, "source_domain": row.source_domain,
                "campus_id": row.campus_id, "payment_mode": row.payment_mode,
                "reference_no": row.reference_no, "description": row.description,
                "remarks": row.remarks, "total_debit": _money(row.total_debit),
                "total_credit": _money(row.total_credit), "status": row.status,
                "lines": [
                    {
                        "id": line.id, "account_id": line.account_id, "account_name": name,
                        "head_id": line.head_id, "debit": _money(line.debit),
                        "credit": _money(line.credit), "narration": line.narration,
                    }
                    for line, name in lines
                ],
            }

    @staticmethod
    async def approve_voucher(tenant_id: str, actor_id: str, voucher_id: str) -> dict:
        from app.models import Voucher

        factory = get_session_factory()
        async with factory() as session:
            row = (
            await session.execute(
                select(Voucher).where(
                    Voucher.institution_id == tenant_id,
                    Voucher.id == voucher_id,
                )
            )
        ).scalar_one_or_none()
            if row is None or row.institution_id != tenant_id:
                raise AccountsError("VOUCHER_NOT_FOUND")
            if row.status != "PENDING_APPROVAL":
                raise AccountsError("VOUCHER_NOT_APPROVABLE")
            row.status = "APPROVED"
            row.approved_by = actor_id
            row.approved_at = _now()
            await session.commit()
            _audit(session, tenant_id, "voucher", row.id, "approved", actor_id,
                   before={"status": "PENDING_APPROVAL"}, after={"status": "APPROVED"})
            await session.commit()
        return {"id": row.id, "status": row.status}

    @staticmethod
    async def post_voucher(tenant_id: str, actor_id: str, voucher_id: str) -> dict:
        from app.models import Account, LedgerEntry, Voucher, VoucherLine

        factory = get_session_factory()
        async with factory() as session:
            row = (
            await session.execute(
                select(Voucher).where(
                    Voucher.institution_id == tenant_id,
                    Voucher.id == voucher_id,
                )
            )
        ).scalar_one_or_none()
            if row is None or row.institution_id != tenant_id:
                raise AccountsError("VOUCHER_NOT_FOUND")
            if row.status not in ("APPROVED", "DRAFT", "PENDING_APPROVAL"):
                raise AccountsError("VOUCHER_NOT_POSTABLE")
            lines = (
                await session.execute(
                    select(VoucherLine).where(
                        VoucherLine.institution_id == tenant_id,
                        VoucherLine.voucher_id == row.id,
                    ).order_by(VoucherLine.line_order)
                )
            ).scalars().all()
            if not lines:
                raise AccountsError("VOUCHER_NEEDS_TWO_LINES")
            for line in lines:
                current = (
                    await session.execute(
                        select(func.coalesce(func.sum(LedgerEntry.debit - LedgerEntry.credit), 0)).where(
                            LedgerEntry.institution_id == tenant_id,
                            LedgerEntry.account_id == line.account_id,
                        )
                    )
                ).scalar_one() or Decimal("0")
                balance = Decimal(str(current)) + (line.debit - line.credit)
                session.add(
                    LedgerEntry(
                        id=_id(), institution_id=tenant_id, voucher_id=row.id,
                        account_id=line.account_id, head_id=line.head_id, entry_date=row.voucher_date,
                        value_date=row.voucher_date, debit=line.debit, credit=line.credit,
                        balance_after=balance, source_domain=row.source_domain,
                        reference_no=row.reference_no, narration=line.narration,
                        actor_id=actor_id, posted_at=_now(),
                    )
                )
            row.status = "POSTED"
            row.posted_by = actor_id
            row.posted_at = _now()
            if row.approved_by is None:
                row.approved_by = actor_id
            await session.commit()
            _audit(session, tenant_id, "voucher", row.id, "posted", actor_id,
                   after={"status": "POSTED"})
            await session.commit()
        return {"id": row.id, "status": "POSTED"}

    @staticmethod
    async def cancel_voucher(tenant_id: str, actor_id: str, voucher_id: str, reason: str | None) -> dict:
        from app.models import LedgerEntry, Voucher

        factory = get_session_factory()
        async with factory() as session:
            row = (
            await session.execute(
                select(Voucher).where(
                    Voucher.institution_id == tenant_id,
                    Voucher.id == voucher_id,
                )
            )
        ).scalar_one_or_none()
            if row is None or row.institution_id != tenant_id:
                raise AccountsError("VOUCHER_NOT_FOUND")
            if row.status == "CANCELLED":
                raise AccountsError("VOUCHER_ALREADY_CANCELLED")
            entries = (
                await session.execute(
                    select(LedgerEntry).where(
                        LedgerEntry.institution_id == tenant_id,
                        LedgerEntry.voucher_id == row.id,
                    )
                )
            ).scalars().all()
            for entry in entries:
                current = (
                    await session.execute(
                        select(func.coalesce(func.sum(LedgerEntry.debit - LedgerEntry.credit), 0)).where(
                            LedgerEntry.institution_id == tenant_id,
                            LedgerEntry.account_id == entry.account_id,
                        )
                    )
                ).scalar_one() or Decimal("0")
                balance = Decimal(str(current)) + (entry.credit - entry.debit)
                session.add(
                    LedgerEntry(
                        id=_id(), institution_id=tenant_id, voucher_id=row.id,
                        account_id=entry.account_id, head_id=entry.head_id,
                        entry_date=date.today(), value_date=date.today(),
                        debit=entry.credit, credit=entry.debit, balance_after=balance,
                        source_domain=row.source_domain, reference_no=row.reference_no,
                        narration=f"Reversal: {entry.narration or ''}".strip(),
                        actor_id=actor_id, reversal_of=entry.id, posted_at=_now(),
                    )
                )
            row.status = "CANCELLED"
            row.cancelled_by = actor_id
            row.cancelled_at = _now()
            row.cancellation_reason = reason
            await session.commit()
            _audit(session, tenant_id, "voucher", row.id, "cancelled", actor_id,
                   after={"status": "CANCELLED"}, reason=reason)
            await session.commit()
        return {"id": row.id, "status": "CANCELLED"}

    # ── cross-module posting ────────────────────────────────────────────────
    @staticmethod
    async def post_fee_receipt(
        session: Any, tenant_id: str, actor_id: str | None, payload: dict
    ) -> dict | None:
        """Post a Fee receipt to the central ledger from the ``fee.paid`` event.

        Runs in the outbox dispatcher's transaction. Idempotent on the receipt
        id, so an at-least-once replay never posts the money twice. The Fees UI
        and tables are untouched — this is the single bridge into Accounts.
        """
        from app.models import Account, AccountHead, LedgerEntry, Voucher

        receipt_id = payload.get("receipt_id")
        amount = _dec(payload.get("amount", 0))
        if not receipt_id or amount <= 0:
            return None

        existing = (
            await session.execute(
                select(Voucher).where(
                    Voucher.institution_id == tenant_id,
                    Voucher.source_domain == "FEES",
                    Voucher.reference_no == receipt_id,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return {"id": existing.id, "status": existing.status, "duplicate": True}

        async def _head(code: str, name: str, category: str, nature: str) -> Any:
            row = (
                await session.execute(
                    select(AccountHead).where(
                        AccountHead.institution_id == tenant_id, AccountHead.code == code
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                row = AccountHead(
                    id=_id(), institution_id=tenant_id, code=code, name=name,
                    category=category, nature=nature,
                )
                session.add(row)
                await session.flush()
            return row

        async def _account(code: str, name: str, head: Any, account_type: str) -> Any:
            row = (
                await session.execute(
                    select(Account).where(
                        Account.institution_id == tenant_id, Account.code == code
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                row = Account(
                    id=_id(), institution_id=tenant_id, head_id=head.id, code=code,
                    name=name, account_type=account_type,
                )
                session.add(row)
                await session.flush()
            return row

        asset_head = await _head("FEES-ASSET", "Fee Receipts Clearing", "ASSET", "DEBIT")
        income_head = await _head("FEES-INCOME", "Fee Income", "INCOME", "CREDIT")
        mode = str(payload.get("mode") or "CASH").upper()
        bank_mode = mode in {"BANK", "NEFT", "RTGS", "IMPS", "UPI", "CARD"}
        debit_account = await _account(
            "FEES-BANK" if bank_mode else "FEES-CASH",
            "Fee Bank Receipts" if bank_mode else "Fee Cash Receipts",
            asset_head, "BANK" if bank_mode else "CASH",
        )
        credit_account = await _account("FEE-INCOME-ACCOUNT", "Student Fee Income", income_head, "GENERAL")

        voucher_no = await AccountsService._next_voucher_no(session, tenant_id, "RECEIPT")
        voucher = Voucher(
            id=_id(), institution_id=tenant_id, voucher_no=voucher_no,
            voucher_date=date.today(), voucher_type="RECEIPT", source_domain="FEES",
            campus_id=payload.get("campus_id"), payment_mode=mode,
            reference_no=receipt_id,
            description=f"Fee receipt {payload.get('number') or receipt_id}",
            total_debit=amount, total_credit=amount, status="POSTED",
            created_by=actor_id, approved_by=actor_id, posted_by=actor_id,
            approved_at=_now(), posted_at=_now(),
        )
        session.add(voucher)
        await session.flush()

        for account, debit, credit in (
            (debit_account, amount, Decimal("0")),
            (credit_account, Decimal("0"), amount),
        ):
            current = (
                await session.execute(
                    select(func.coalesce(func.sum(LedgerEntry.debit - LedgerEntry.credit), 0)).where(
                        LedgerEntry.institution_id == tenant_id,
                        LedgerEntry.account_id == account.id,
                    )
                )
            ).scalar_one() or Decimal("0")
            session.add(
                LedgerEntry(
                    id=_id(), institution_id=tenant_id, voucher_id=voucher.id,
                    account_id=account.id, head_id=account.head_id,
                    entry_date=voucher.voucher_date, value_date=voucher.voucher_date,
                    debit=debit, credit=credit,
                    balance_after=Decimal(str(current)) + debit - credit,
                    source_domain="FEES", reference_no=receipt_id,
                    narration=voucher.description, actor_id=actor_id, posted_at=_now(),
                )
            )
        _audit(
            session, tenant_id, "voucher", voucher.id, "posted", actor_id,
            after={"status": "POSTED", "source": "FEES", "amount": _money(amount)},
        )
        return {"id": voucher.id, "voucher_no": voucher_no, "status": "POSTED"}

    # ── balances and dashboard ──────────────────────────────────────────────
    @staticmethod
    async def account_balance(session: Any, tenant_id: str, account_id: str) -> Decimal:
        from app.models import LedgerEntry

        value = (
            await session.execute(
                select(func.coalesce(func.sum(LedgerEntry.debit - LedgerEntry.credit), 0)).where(
                    LedgerEntry.institution_id == tenant_id,
                    LedgerEntry.account_id == account_id,
                )
            )
        ).scalar_one() or Decimal("0")
        return Decimal(str(value))

    @staticmethod
    async def total_by_type(session: Any, tenant_id: str, account_type: str) -> Decimal:
        from app.models import Account, LedgerEntry

        value = (
            await session.execute(
                select(func.coalesce(func.sum(LedgerEntry.debit - LedgerEntry.credit), 0))
                .join(Account, Account.id == LedgerEntry.account_id)
                .where(
                    LedgerEntry.institution_id == tenant_id,
                    Account.account_type == account_type,
                )
            )
        ).scalar_one() or Decimal("0")
        return Decimal(str(value))

    @staticmethod
    async def dashboard(tenant_id: str, filters: dict | None = None) -> dict:
        from app.models import AccountHead, Cheque, LedgerEntry, Voucher, VehicleExpense

        filters = filters or {}
        factory = get_session_factory()
        async with factory() as session:
            cash = await AccountsService.total_by_type(session, tenant_id, "CASH")
            bank = await AccountsService.total_by_type(session, tenant_id, "BANK")
            receivable = await AccountsService.total_by_type(session, tenant_id, "RECEIVABLE")
            payable = await AccountsService.total_by_type(session, tenant_id, "PAYABLE")

            # Income/expense is a property of the head category, not of the
            # account "type" (cash/bank/receivable/...). Sum from the ledger
            # joined to the head so the P&L is backed by posted entries.
            income = (
                await session.execute(
                    select(func.coalesce(func.sum(LedgerEntry.credit), 0)).join(
                        AccountHead, AccountHead.id == LedgerEntry.head_id
                    ).where(
                        LedgerEntry.institution_id == tenant_id,
                        AccountHead.category == "INCOME",
                    )
                )
            ).scalar_one() or Decimal("0")
            expense = (
                await session.execute(
                    select(func.coalesce(func.sum(LedgerEntry.debit), 0)).join(
                        AccountHead, AccountHead.id == LedgerEntry.head_id
                    ).where(
                        LedgerEntry.institution_id == tenant_id,
                        AccountHead.category == "EXPENSE",
                    )
                )
            ).scalar_one() or Decimal("0")
            today = date.today()
            today_collections = (
                await session.execute(
                    select(func.coalesce(func.sum(LedgerEntry.credit), 0)).where(
                        LedgerEntry.institution_id == tenant_id,
                        LedgerEntry.entry_date == today,
                    )
                )
            ).scalar_one() or Decimal("0")
            today_expenses = (
                await session.execute(
                    select(func.coalesce(func.sum(LedgerEntry.debit), 0)).where(
                        LedgerEntry.institution_id == tenant_id,
                        LedgerEntry.entry_date == today,
                    )
                )
            ).scalar_one() or Decimal("0")
            pending_payments = (
                await session.execute(
                    select(func.count()).select_from(Voucher).where(
                        Voucher.institution_id == tenant_id,
                        Voucher.status.in_(("DRAFT", "PENDING_APPROVAL", "APPROVED")),
                        Voucher.voucher_type.in_(("PAYMENT", "CONTRA")),
                    )
                )
            ).scalar_one()
            pending_cheques = (
                await session.execute(
                    select(func.count()).select_from(Cheque).where(
                        Cheque.institution_id == tenant_id,
                        Cheque.status.in_(("TO_BE_CLEARED", "SENT_FOR_CLEARANCE")),
                    )
                )
            ).scalar_one()
            recent = (
                await session.execute(
                    select(Voucher).where(Voucher.institution_id == tenant_id)
                    .order_by(Voucher.created_at.desc()).limit(8)
                )
            ).scalars().all()
            alerts = (
                await session.execute(
                    select(VehicleExpense).where(
                        VehicleExpense.institution_id == tenant_id,
                        VehicleExpense.status == "PENDING",
                    ).limit(5)
                )
            ).scalars().all()
            return {
                "filters": filters,
                "total_income": _money(income),
                "total_expenses": _money(expense),
                "cash_balance": _money(cash),
                "bank_balance": _money(bank),
                "receivables": _money(receivable),
                "payables": _money(payable),
                "today_collections": _money(today_collections),
                "today_expenses": _money(today_expenses),
                "pending_payments": pending_payments,
                "pending_cheques": pending_cheques,
                "recent_vouchers": [
                    {"id": v.id, "voucher_no": v.voucher_no, "status": v.status,
                     "voucher_type": v.voucher_type, "date": v.voucher_date.isoformat(),
                     "amount": _money(v.total_debit)}
                    for v in recent
                ],
                "alerts": [
                    {"id": a.id, "type": "vehicle_expense_pending", "message": f"Vehicle expense {a.id} awaiting approval"}
                    for a in alerts
                ],
                "analytics": await AccountsService.analytics(tenant_id),
            }

    @staticmethod
    async def analytics(tenant_id: str) -> dict:
        from app.models import Account, LedgerEntry

        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(LedgerEntry, Account.name, Account.account_type)
                    .join(Account, Account.id == LedgerEntry.account_id)
                    .where(LedgerEntry.institution_id == tenant_id)
                    .order_by(LedgerEntry.entry_date)
                    .limit(5000)
                )
            ).all()
            monthly: dict[str, dict] = {}
            yearly: dict[str, dict] = {}
            category: dict[str, float] = {}
            mode: dict[str, float] = {}
            for entry, name, account_type in rows:
                key = entry.entry_date.strftime("%Y-%m")
                bucket = monthly.setdefault(key, {"income": 0.0, "expense": 0.0})
                bucket["income"] += _money(entry.credit)
                bucket["expense"] += _money(entry.debit)
                ykey = entry.entry_date.strftime("%Y")
                ybucket = yearly.setdefault(ykey, {"income": 0.0, "expense": 0.0})
                ybucket["income"] += _money(entry.credit)
                ybucket["expense"] += _money(entry.debit)
                category[name] = category.get(name, 0.0) + _money(entry.debit + entry.credit)
                mode[entry.source_domain] = mode.get(entry.source_domain, 0.0) + _money(entry.debit + entry.credit)
            return {
                "monthly": [{"period": k, **v} for k, v in sorted(monthly.items())],
                "yearly": [{"period": k, **v} for k, v in sorted(yearly.items())],
                "category": [{"name": k, "value": v} for k, v in sorted(category.items())],
                "payment_mode": [{"name": k, "value": v} for k, v in sorted(mode.items())],
                "cash_flow": [{"period": k, "value": v["income"] - v["expense"]} for k, v in sorted(monthly.items())],
            }

    # ── vehicles/fuel/expenses ──────────────────────────────────────────────
    @staticmethod
    async def list_vehicles(tenant_id: str) -> list[dict]:
        from app.models import Vehicle

        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    scope_select(select(Vehicle), Vehicle).where(Vehicle.institution_id == tenant_id)
                )
            ).scalars().all()
            return [
                {"id": v.id, "vehicle_number": v.vehicle_number, "vehicle_name": v.vehicle_name,
                 "driver_name": v.driver_name, "is_active": v.is_active}
                for v in rows
            ]

    @staticmethod
    async def create_vehicle(tenant_id: str, data: dict) -> dict:
        from app.models import Vehicle

        factory = get_session_factory()
        async with factory() as session:
            row = Vehicle(
                id=_id(), institution_id=tenant_id, vehicle_number=data["vehicle_number"],
                vehicle_name=data["vehicle_name"], driver_name=data.get("driver_name"),
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                raise AccountsError("DUPLICATE_VEHICLE") from exc
        return {"id": row.id, "vehicle_number": row.vehicle_number}

    @staticmethod
    async def create_vehicle_expense(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import VehicleExpense

        factory = get_session_factory()
        async with factory() as session:
            row = VehicleExpense(
                id=_id(), institution_id=tenant_id, vehicle_id=data["vehicle_id"],
                expense_date=_date(data.get("expense_date")), driver_name=data.get("driver_name"),
                category=data["category"], amount=_dec(data["amount"]),
                payment_mode=data.get("payment_mode", "CASH"),
                receipt_artifact_id=data.get("receipt_artifact_id"),
                description=data.get("description"), status="PENDING", created_by=actor_id,
            )
            session.add(row)
            await session.commit()
            _audit(session, tenant_id, "vehicle_expense", row.id, "created", actor_id,
                   after={"amount": _money(row.amount)})
            await session.commit()
        return {"id": row.id, "status": row.status}

    @staticmethod
    async def list_vehicle_expenses(tenant_id: str) -> list[dict]:
        from app.models import Vehicle, VehicleExpense

        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    scope_select(select(VehicleExpense, Vehicle.vehicle_number), VehicleExpense)
                    .join(Vehicle, Vehicle.id == VehicleExpense.vehicle_id)
                    .where(VehicleExpense.institution_id == tenant_id)
                    .order_by(VehicleExpense.expense_date.desc()).limit(500)
                )
            ).all()
            return [
                {"id": r.id, "vehicle_number": vn, "date": r.expense_date.isoformat(),
                 "category": r.category, "amount": _money(r.amount), "status": r.status}
                for r, vn in rows
            ]

    @staticmethod
    async def approve_vehicle_expense(tenant_id: str, actor_id: str, expense_id: str) -> dict:
        from app.models import VehicleExpense

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(VehicleExpense).where(
                        VehicleExpense.institution_id == tenant_id,
                        VehicleExpense.id == expense_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None or row.institution_id != tenant_id:
                raise AccountsError("EXPENSE_NOT_FOUND")
            row.status = "APPROVED"
            row.approved_by = actor_id
            await session.commit()
            _audit(session, tenant_id, "vehicle_expense", row.id, "approved", actor_id)
            await session.commit()
        return {"id": row.id, "status": row.status}

    @staticmethod
    async def create_fuel_entry(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import FuelEntry

        quantity = _dec(data.get("quantity_litres", 0))
        rate = _dec(data.get("rate_per_litre", 0))
        if quantity <= 0 or rate < 0:
            raise AccountsError("INVALID_FUEL_QUANTITY")
        total = quantity * rate
        factory = get_session_factory()
        async with factory() as session:
            entry_no = data.get("entry_no") or f"FE-{_now():%Y%m%d%H%M%S}"
            duplicate = (
                await session.execute(
                    select(FuelEntry).where(
                        FuelEntry.institution_id == tenant_id,
                        FuelEntry.entry_no == entry_no,
                    )
                )
            ).scalar_one_or_none()
            if duplicate:
                raise AccountsError("DUPLICATE_FUEL_ENTRY")
            row = FuelEntry(
                id=_id(), institution_id=tenant_id, entry_no=entry_no,
                entry_date=_date(data.get("entry_date")), vehicle_id=data["vehicle_id"],
                fuel_type=data["fuel_type"], fuel_station=data["fuel_station"],
                quantity_litres=quantity, rate_per_litre=rate, total_amount=total,
                odometer_reading=data.get("odometer_reading"), driver_name=data.get("driver_name"),
                payment_mode=data.get("payment_mode", "CASH"),
                bill_artifact_id=data.get("bill_artifact_id"), remarks=data.get("remarks"),
                status="PENDING", created_by=actor_id,
            )
            session.add(row)
            await session.commit()
            _audit(session, tenant_id, "fuel_entry", row.id, "created", actor_id,
                   after={"total_amount": _money(total)})
            await session.commit()
        return {"id": row.id, "entry_no": row.entry_no, "total_amount": _money(total), "status": row.status}

    @staticmethod
    async def list_fuel_entries(tenant_id: str, filters: dict | None = None) -> list[dict]:
        from app.models import FuelEntry, Vehicle

        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                scope_select(select(FuelEntry, Vehicle.vehicle_number), FuelEntry)
                .join(Vehicle, Vehicle.id == FuelEntry.vehicle_id)
                .where(FuelEntry.institution_id == tenant_id)
            )
            if filters and filters.get("vehicle_number"):
                stmt = stmt.where(Vehicle.vehicle_number == filters["vehicle_number"])
            rows = (await session.execute(stmt.order_by(FuelEntry.entry_date.desc()).limit(500))).all()
            return [
                {"id": r.id, "entry_no": r.entry_no, "date": r.entry_date.isoformat(),
                 "vehicle_number": vn, "fuel_type": r.fuel_type,
                 "quantity_litres": _money(r.quantity_litres), "rate_per_litre": _money(r.rate_per_litre),
                 "total_amount": _money(r.total_amount), "status": r.status}
                for r, vn in rows
            ]

    @staticmethod
    async def approve_fuel_entry(tenant_id: str, actor_id: str, entry_id: str) -> dict:
        from app.models import FuelEntry

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(FuelEntry).where(
                        FuelEntry.institution_id == tenant_id,
                        FuelEntry.id == entry_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None or row.institution_id != tenant_id:
                raise AccountsError("FUEL_ENTRY_NOT_FOUND")
            row.status = "APPROVED"
            row.approved_by = actor_id
            await session.commit()
            _audit(session, tenant_id, "fuel_entry", row.id, "approved", actor_id)
            await session.commit()
        return {"id": row.id, "status": row.status}

    # ── cheques ─────────────────────────────────────────────────────────────
    @staticmethod
    async def create_cheque(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import Cheque

        factory = get_session_factory()
        async with factory() as session:
            row = Cheque(
                id=_id(), institution_id=tenant_id, cheque_no=data["cheque_no"],
                bank_name=data["bank_name"], account_name=data.get("account_name"),
                account_id=data.get("account_id"), cheque_date=_date(data.get("cheque_date")),
                amount=_dec(data["amount"]), party_name=data.get("party_name"),
                status="TO_BE_CLEARED", created_by=actor_id,
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                raise AccountsError("DUPLICATE_CHEQUE") from exc
            session.add(
                _audit_row(tenant_id, "cheque", row.id, "created", actor_id, None,
                           {"status": row.status}, None)
            )
            session.add(
                _cheque_event(tenant_id, row.id, None, "TO_BE_CLEARED", actor_id, None)
            )
            await session.commit()
        return {"id": row.id, "cheque_no": row.cheque_no, "status": row.status}

    @staticmethod
    async def list_cheques(tenant_id: str, status: str | None = None) -> list[dict]:
        from app.models import Cheque

        factory = get_session_factory()
        async with factory() as session:
            stmt = scope_select(select(Cheque), Cheque).where(Cheque.institution_id == tenant_id)
            if status:
                stmt = stmt.where(Cheque.status == status)
            rows = (await session.execute(stmt.order_by(Cheque.cheque_date.desc()).limit(500))).scalars().all()
            return [
                {"id": r.id, "cheque_no": r.cheque_no, "bank_name": r.bank_name,
                 "account_name": r.account_name, "date": r.cheque_date.isoformat(),
                 "amount": _money(r.amount), "party_name": r.party_name, "status": r.status,
                 "deposit_date": r.deposit_date.isoformat() if r.deposit_date else None,
                 "clearance_date": r.clearance_date.isoformat() if r.clearance_date else None}
                for r in rows
            ]

    @staticmethod
    async def transition_cheque(
        tenant_id: str, actor_id: str, cheque_id: str, to_status: str, data: dict | None = None
    ) -> dict:
        from app.models import Cheque

        if to_status not in CHEQUE_STATES:
            raise AccountsError("INVALID_CHEQUE_STATE")
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(Cheque).where(
                        Cheque.institution_id == tenant_id,
                        Cheque.id == cheque_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None or row.institution_id != tenant_id:
                raise AccountsError("CHEQUE_NOT_FOUND")
            if row.status == to_status:
                raise AccountsError("CHEQUE_STATE_UNCHANGED")
            old = row.status
            row.status = to_status
            data = data or {}
            if to_status == "SENT_FOR_CLEARANCE":
                row.deposit_date = _date(data.get("deposit_date")) if data.get("deposit_date") else date.today()
            if to_status == "CLEARED":
                row.clearance_date = _date(data.get("clearance_date")) if data.get("clearance_date") else date.today()
                row.transaction_reference = data.get("transaction_reference")
            if data.get("reconciliation_details"):
                row.reconciliation_details = data["reconciliation_details"]
            session.add(
                _cheque_event(tenant_id, row.id, old, to_status, actor_id, data.get("reason"))
            )
            _audit(session, tenant_id, "cheque", row.id, "state_changed", actor_id,
                   before={"status": old}, after={"status": to_status}, reason=data.get("reason"))
            await session.commit()
        return {"id": row.id, "status": row.status}

    # ── notifications ───────────────────────────────────────────────────────
    @staticmethod
    async def list_notification_settings(tenant_id: str) -> list[dict]:
        from app.models import AccountsNotificationSetting

        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    scope_select(select(AccountsNotificationSetting), AccountsNotificationSetting)
                    .where(AccountsNotificationSetting.institution_id == tenant_id)
                    .order_by(AccountsNotificationSetting.event_key)
                )
            ).scalars().all()
            return [
                {"id": r.id, "event_key": r.event_key, "is_enabled": r.is_enabled,
                 "recipients": json.loads(r.recipients or "[]"), "template": r.template}
                for r in rows
            ]

    @staticmethod
    async def save_notification_setting(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import AccountsNotificationSetting

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(AccountsNotificationSetting).where(
                        AccountsNotificationSetting.institution_id == tenant_id,
                        AccountsNotificationSetting.event_key == data["event_key"],
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                row = AccountsNotificationSetting(
                    id=_id(), institution_id=tenant_id, event_key=data["event_key"]
                )
                session.add(row)
            row.is_enabled = data.get("is_enabled", True)
            row.recipients = json.dumps(data.get("recipients", []))
            row.template = data.get("template")
            row.updated_by = actor_id
            await session.commit()
        return {"event_key": row.event_key, "is_enabled": row.is_enabled}

    @staticmethod
    async def notification_history(tenant_id: str) -> list[dict]:
        from app.models import AccountsNotificationHistory

        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    scope_select(select(AccountsNotificationHistory), AccountsNotificationHistory)
                    .where(AccountsNotificationHistory.institution_id == tenant_id)
                    .order_by(AccountsNotificationHistory.created_at.desc()).limit(200)
                )
            ).scalars().all()
            return [
                {"id": r.id, "event_key": r.event_key, "recipient": r.recipient,
                 "status": r.status, "sent_at": r.sent_at.isoformat() if r.sent_at else None}
                for r in rows
            ]

    # ── audit ───────────────────────────────────────────────────────────────
    @staticmethod
    async def audit_events(tenant_id: str, limit: int = 200) -> list[dict]:
        from app.models import AccountsAuditEvent

        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    scope_select(select(AccountsAuditEvent), AccountsAuditEvent)
                    .where(AccountsAuditEvent.institution_id == tenant_id)
                    .order_by(AccountsAuditEvent.created_at.desc())
                    .limit(min(max(limit, 1), 1000))
                )
            ).scalars().all()
            return [
                {
                    "id": r.id, "entity_type": r.entity_type, "entity_id": r.entity_id,
                    "action": r.action, "actor_id": r.actor_id,
                    "before": r.before_state, "after": r.after_state, "reason": r.reason,
                    "created_at": r.created_at.isoformat(),
                }
                for r in rows
            ]

    # ── reports ─────────────────────────────────────────────────────────────
    @staticmethod
    async def report(tenant_id: str, report: str, filters: dict | None = None) -> dict:
        from app.models import Account, AccountHead, FuelEntry, LedgerEntry, Vehicle, Voucher

        filters = filters or {}
        factory = get_session_factory()
        async with factory() as session:
            if report == "fuel":
                fuel_stmt = (
                    select(FuelEntry, Vehicle.vehicle_number)
                    .join(Vehicle, Vehicle.id == FuelEntry.vehicle_id)
                    .where(FuelEntry.institution_id == tenant_id)
                )
                if filters.get("date_from"):
                    fuel_stmt = fuel_stmt.where(FuelEntry.entry_date >= _date(filters["date_from"]))
                if filters.get("date_to"):
                    fuel_stmt = fuel_stmt.where(FuelEntry.entry_date <= _date(filters["date_to"]))
                fuel_rows = (await session.execute(fuel_stmt.order_by(FuelEntry.entry_date))).all()
                fuel_data = [
                    {
                        "id": f.id, "date": f.entry_date.isoformat(), "voucher": f.entry_no,
                        "account": vn, "head": f.fuel_type, "account_type": "FUEL",
                        "debit": _money(f.total_amount), "credit": 0.0, "balance": 0.0,
                    }
                    for f, vn in fuel_rows
                ]
                return {
                    "report": report,
                    "rows": fuel_data,
                    "summary": {
                        "total_debit": round(sum(r["debit"] for r in fuel_data), 2),
                        "total_credit": 0.0,
                        "count": len(fuel_data),
                    },
                }

            stmt = (
                select(LedgerEntry, Account.name, Account.account_type, AccountHead.name, Voucher.voucher_no)
                .join(Account, Account.id == LedgerEntry.account_id)
                .join(AccountHead, AccountHead.id == LedgerEntry.head_id)
                .join(Voucher, Voucher.id == LedgerEntry.voucher_id)
                .where(LedgerEntry.institution_id == tenant_id)
            )
            if filters.get("date_from"):
                stmt = stmt.where(LedgerEntry.entry_date >= _date(filters["date_from"]))
            if filters.get("date_to"):
                stmt = stmt.where(LedgerEntry.entry_date <= _date(filters["date_to"]))
            if filters.get("account_id"):
                stmt = stmt.where(LedgerEntry.account_id == filters["account_id"])
            if filters.get("head_id"):
                stmt = stmt.where(LedgerEntry.head_id == filters["head_id"])
            rows = (await session.execute(stmt.order_by(LedgerEntry.entry_date))).all()
            data = [
                {"id": e.id, "date": e.entry_date.isoformat(), "voucher": vno, "account": aname,
                 "head": hname, "account_type": atype, "debit": _money(e.debit),
                 "credit": _money(e.credit), "balance": _money(e.balance_after)}
                for e, aname, atype, hname, vno in rows
            ]
            if report == "cash_incomes":
                # A receipt debits the cash account and credits the income head.
                data = [r for r in data if r["account_type"] == "CASH" and r["debit"] > 0]
            elif report == "bank_expenses":
                # A bank payment credits the bank account and debits the expense head.
                data = [r for r in data if r["account_type"] == "BANK" and r["credit"] > 0]
            elif report == "receipts_payments":
                data = [r for r in data if r["credit"] > 0 or r["debit"] > 0]
            return {
                "report": report,
                "rows": data,
                "summary": {
                    "total_debit": round(sum(r["debit"] for r in data), 2),
                    "total_credit": round(sum(r["credit"] for r in data), 2),
                    "count": len(data),
                },
            }


def _cheque_event(tenant_id: str, cheque_id: str, from_status: str | None, to_status: str,
                  actor_id: str | None, reason: str | None):
    from app.models import ChequeEvent

    return ChequeEvent(
        id=_id(), institution_id=tenant_id, cheque_id=cheque_id,
        from_status=from_status, to_status=to_status, actor_id=actor_id,
        reason=reason, occurred_at=_now(),
    )
