"""Accounts Management service.

The ledger is append-only and authoritative. Voucher posting, cancellation,
cheque transitions and fuel/vehicle approvals run in transactions. All balances
are computed from ledger entries; no mutable balance column is trusted.
"""

import json
import re
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import String, case, cast, func, literal_column, or_, select
from sqlalchemy.exc import IntegrityError

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select

VOUCHER_TYPES = ("PAYMENT", "RECEIPT", "CONTRA", "JOURNAL", "DEBIT_NOTE", "CREDIT_NOTE")
ACCOUNT_TYPES = ("CASH", "BANK", "RECEIVABLE", "PAYABLE", "GENERAL")
HEAD_CATEGORIES = ("ASSET", "LIABILITY", "INCOME", "EXPENSE", "CAPITAL")
CHEQUE_STATES = ("TO_BE_CLEARED", "SENT_FOR_CLEARANCE", "CLEARED", "BOUNCED", "CANCELLED")
DEFAULT_PAYMENT_MODES = ("CASH", "BANK_TRANSFER", "CHEQUE", "UPI", "NEFT", "RTGS", "OTHER")
VOUCHER_PREFIXES = {
    "PAYMENT": "PV",
    "RECEIPT": "RV",
    "CONTRA": "CV",
    "JOURNAL": "JV",
    "DEBIT_NOTE": "DN",
    "CREDIT_NOTE": "CN",
}
DEFAULT_NUMBER_FORMAT = "{PREFIX}-{SEQ:5}"
MAX_AMOUNT = Decimal("9999999999999999.99")
# Types whose first line is the business/head account and second the cash-bank
# account. RECEIPT/CREDIT_NOTE mirror the sides.
DEBIT_BUSINESS_TYPES = ("PAYMENT", "DEBIT_NOTE", "JOURNAL")
CREDIT_BUSINESS_TYPES = ("RECEIPT", "CREDIT_NOTE", "CONTRA")
VOUCHER_TYPE_LABELS = {
    "PAYMENT": "Payment",
    "RECEIPT": "Receipt",
    "CONTRA": "Contra",
    "JOURNAL": "Journal",
    "DEBIT_NOTE": "Debit Note",
    "CREDIT_NOTE": "Credit Note",
}
STATUS_LABELS = {
    "POSTED": "Active",
    "PENDING_APPROVAL": "Pending",
    "APPROVED": "Approved",
    "CANCELLED": "Cancelled",
    "DRAFT": "Draft",
}
CHEQUE_MODES = ("CHEQUE",)
VEHICLE_EXPENSE_CATEGORIES = (
    "FUEL",
    "MAINTENANCE",
    "REPAIRS",
    "INSURANCE",
    "VEHICLE_TAX",
    "OTHER",
)
# Category -> seeded head/account code. The config endpoint resolves these from
# the database; the mapping only defines which master row a category owns.
VEHICLE_CATEGORY_CODES = {
    "FUEL": ("VEH-FUEL", "ACC-VEH-FUEL"),
    "MAINTENANCE": ("VEH-MAINT", "ACC-VEH-MAINT"),
    "REPAIRS": ("VEH-REPAIR", "ACC-VEH-REPAIR"),
    "INSURANCE": ("VEH-INSUR", "ACC-VEH-INSUR"),
    "VEHICLE_TAX": ("VEH-TAX", "ACC-VEH-TAX"),
    "OTHER": ("VEH-OTHER", "ACC-VEH-OTHER"),
}
VEHICLE_CATEGORY_LABELS = {
    "FUEL": "Fuel",
    "MAINTENANCE": "Maintenance",
    "REPAIRS": "Repairs",
    "INSURANCE": "Insurance",
    "VEHICLE_TAX": "Vehicle Tax",
    "OTHER": "Other",
}
VEHICLE_EXPENSE_SOURCE = "VEHICLE_EXPENSE"
FUEL_ENTRY_SOURCE = "FUEL_ENTRY"
FUEL_TYPES = ("PETROL", "DIESEL", "CNG", "ELECTRIC", "OTHER")
FUEL_PAYMENT_MODES = ("CASH", "BANK", "UPI", "CHEQUE", "ONLINE_TRANSFER")
FUEL_MODE_LABELS = {
    "CASH": "Cash",
    "BANK": "Bank",
    "UPI": "UPI",
    "CHEQUE": "Cheque",
    "ONLINE_TRANSFER": "Online Transfer",
    "BANK_TRANSFER": "Bank Transfer",
    "NEFT": "NEFT",
    "RTGS": "RTGS",
    "OTHER": "Other",
}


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


def _date_period(column: Any, length: int) -> Any:
    """Groupable YYYY-MM / YYYY expression on both PostgreSQL and SQLite.

    The offsets must be inline literals: bind parameters make the SELECT and
    GROUP BY expressions textually different to PostgreSQL.
    """
    return func.substr(
        cast(column, String), literal_column("1"), literal_column(str(length))
    )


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


def _format_voucher_number(
    fmt: str | None,
    prefix: str,
    voucher_type: str,
    financial_year_code: str | None,
    sequence: int,
) -> str:
    """Render an admin-configurable voucher number.

    Supported tokens: ``{PREFIX}``, ``{TYPE}``, ``{FY}`` and ``{SEQ}`` with an
    optional zero-pad width (``{SEQ:5}``). Unknown braces are left untouched so
    a malformed format is visible rather than silently corrupting the number.
    """
    result = fmt or DEFAULT_NUMBER_FORMAT
    result = result.replace("{PREFIX}", prefix or VOUCHER_PREFIXES.get(voucher_type, "JV"))
    result = result.replace("{TYPE}", voucher_type)
    result = result.replace("{FY}", financial_year_code or "")

    def _pad(match: re.Match[str]) -> str:
        width = int(match.group(1) or 0)
        return str(sequence).zfill(width) if width else str(sequence)

    return re.sub(r"\{SEQ(?::(\d+))?\}", _pad, result)


def _fy_bounds(start_month: int, on_date: date) -> tuple[date, date]:
    start_month = min(max(int(start_month or 4), 1), 12)
    start_year = on_date.year if on_date.month >= start_month else on_date.year - 1
    starts_on = date(start_year, start_month, 1)
    if start_month == 1:
        ends_on = date(start_year, 12, 31)
    else:
        ends_on = date(start_year + 1, start_month, 1) - timedelta(days=1)
    return starts_on, ends_on


def _fy_code(starts_on: date, ends_on: date) -> str:
    return f"FY{starts_on.year}-{str(ends_on.year)[-2:]}"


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
                    "voucher_number_format": DEFAULT_NUMBER_FORMAT,
                    "payment_modes": list(DEFAULT_PAYMENT_MODES),
                    "allow_past_dates": True,
                    "past_date_limit_days": 365,
                }
            return {
                "institution_id": row.institution_id,
                "financial_year_start_month": row.financial_year_start_month,
                "base_currency": row.base_currency,
                "dual_approval_ceiling": _money(row.dual_approval_ceiling),
                "default_cash_account_id": row.default_cash_account_id,
                "default_bank_account_id": row.default_bank_account_id,
                "voucher_number_format": row.voucher_number_format,
                "payment_modes": list(row.payment_modes or []),
                "allow_past_dates": row.allow_past_dates,
                "past_date_limit_days": row.past_date_limit_days,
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
                "allow_past_dates",
                "past_date_limit_days",
            ):
                if key in data:
                    value = data[key]
                    if key == "dual_approval_ceiling":
                        value = _dec(value)
                    if key in ("financial_year_start_month", "past_date_limit_days"):
                        value = int(value)
                    setattr(row, key, value)
            if "voucher_number_format" in data:
                fmt = str(data["voucher_number_format"] or "").strip()
                if not fmt or len(fmt) > 80 or "{SEQ" not in fmt:
                    raise AccountsError("INVALID_NUMBER_FORMAT")
                row.voucher_number_format = fmt
            if "payment_modes" in data:
                modes_value = data["payment_modes"]
                if isinstance(modes_value, str):
                    modes_value = [part.strip() for part in modes_value.split(",")]
                modes = [str(mode).strip().upper() for mode in (modes_value or []) if str(mode).strip()]
                if not modes:
                    raise AccountsError("PAYMENT_MODES_REQUIRED")
                row.payment_modes = list(dict.fromkeys(modes))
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
        from app.models import Account, AccountHead, LedgerEntry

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
            ledger_totals = {
                account_id: Decimal(str(total or 0))
                for account_id, total in (
                    await session.execute(
                        select(
                            LedgerEntry.account_id,
                            func.coalesce(
                                func.sum(LedgerEntry.debit - LedgerEntry.credit), 0
                            ),
                        )
                        .where(LedgerEntry.institution_id == tenant_id)
                        .group_by(LedgerEntry.account_id)
                    )
                ).all()
            }
            result = []
            for account, head_name in rows:
                opening = Decimal(str(account.opening_balance or 0))
                if account.opening_nature == "CREDIT":
                    opening = -opening
                balance = opening + ledger_totals.get(account.id, Decimal("0"))
                result.append(
                    {
                        "id": account.id,
                        "code": account.code,
                        "name": account.name,
                        "head_id": account.head_id,
                        "head_name": head_name,
                        "account_type": account.account_type,
                        "bank_name": account.bank_name,
                        "bank_account_number": account.bank_account_number,
                        "branch": account.branch,
                        "ifsc": account.ifsc,
                        "opening_balance": _money(account.opening_balance),
                        "opening_nature": account.opening_nature,
                        "balance": _money(balance),
                        "is_active": account.is_active,
                    }
                )
            return result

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
    async def _accounts_settings_row(session: Any, tenant_id: str) -> Any:
        from app.models import AccountsSettings

        return (
            await session.execute(
                select(AccountsSettings).where(AccountsSettings.institution_id == tenant_id)
            )
        ).scalar_one_or_none()

    @staticmethod
    async def _financial_year_for(
        session: Any, tenant_id: str, on_date: date, required: bool = False
    ) -> Any:
        from app.models import FinancialYear

        row = (
            await session.execute(
                select(FinancialYear)
                .where(
                    FinancialYear.institution_id == tenant_id,
                    FinancialYear.is_active.is_(True),
                    FinancialYear.starts_on <= on_date,
                    FinancialYear.ends_on >= on_date,
                )
                .order_by(FinancialYear.starts_on.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if row is None and required:
            has_any = (
                await session.execute(
                    select(FinancialYear.id)
                    .where(
                        FinancialYear.institution_id == tenant_id,
                        FinancialYear.is_active.is_(True),
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if has_any is not None:
                raise AccountsError("DATE_OUTSIDE_FINANCIAL_YEAR")
        return row

    @staticmethod
    async def _next_voucher_no(
        session: Any, tenant_id: str, voucher_type: str, voucher_date: date | None = None
    ) -> str:
        from app.models import VoucherSequence

        voucher_date = voucher_date or date.today()
        settings = await AccountsService._accounts_settings_row(session, tenant_id)
        fy = await AccountsService._financial_year_for(session, tenant_id, voucher_date)
        fy_id = fy.id if fy is not None else None
        fy_condition = (
            VoucherSequence.financial_year_id.is_(None)
            if fy_id is None
            else VoucherSequence.financial_year_id == fy_id
        )
        seq = (
            await session.execute(
                select(VoucherSequence)
                .where(
                    VoucherSequence.institution_id == tenant_id,
                    VoucherSequence.voucher_type == voucher_type,
                    fy_condition,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if seq is None:
            seq = VoucherSequence(
                id=_id(),
                institution_id=tenant_id,
                financial_year_id=fy_id,
                voucher_type=voucher_type,
                prefix=VOUCHER_PREFIXES.get(voucher_type, "JV"),
                last_number=0,
            )
            session.add(seq)
            await session.flush()
        seq.last_number += 1
        fmt = settings.voucher_number_format if settings is not None else DEFAULT_NUMBER_FORMAT
        return _format_voucher_number(
            fmt,
            seq.prefix,
            voucher_type,
            fy.code if fy is not None else None,
            seq.last_number,
        )

    @staticmethod
    async def preview_voucher_number(
        tenant_id: str, voucher_type: str, voucher_date: str | None = None
    ) -> dict:
        from app.models import VoucherSequence

        if voucher_type not in VOUCHER_TYPES:
            raise AccountsError("INVALID_VOUCHER_TYPE")
        on_date = _date(voucher_date or date.today())
        factory = get_session_factory()
        async with factory() as session:
            settings = await AccountsService._accounts_settings_row(session, tenant_id)
            fy = await AccountsService._financial_year_for(session, tenant_id, on_date)
            fy_id = fy.id if fy is not None else None
            fy_condition = (
                VoucherSequence.financial_year_id.is_(None)
                if fy_id is None
                else VoucherSequence.financial_year_id == fy_id
            )
            seq = (
                await session.execute(
                    select(VoucherSequence).where(
                        VoucherSequence.institution_id == tenant_id,
                        VoucherSequence.voucher_type == voucher_type,
                        fy_condition,
                    )
                )
            ).scalar_one_or_none()
            fmt = (
                settings.voucher_number_format
                if settings is not None
                else DEFAULT_NUMBER_FORMAT
            )
            prefix = seq.prefix if seq is not None else VOUCHER_PREFIXES.get(voucher_type, "JV")
            next_sequence = (seq.last_number if seq is not None else 0) + 1
            return {
                "voucher_no": _format_voucher_number(
                    fmt, prefix, voucher_type, fy.code if fy is not None else None, next_sequence
                ),
                "voucher_number_format": fmt,
                "financial_year": fy.code if fy is not None else None,
                "preview": True,
            }

    @staticmethod
    async def voucher_parties(tenant_id: str, search: str | None = None) -> list[dict]:
        from app.models import Voucher

        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                select(Voucher.party_name, func.max(Voucher.created_at))
                .where(
                    Voucher.institution_id == tenant_id,
                    Voucher.party_name.is_not(None),
                    Voucher.party_name != "",
                )
                .group_by(Voucher.party_name)
                .order_by(func.max(Voucher.created_at).desc())
                .limit(50)
            )
            if search:
                stmt = stmt.where(Voucher.party_name.ilike(f"%{search.strip()}%"))
            rows = (await session.execute(stmt)).all()
            return [{"name": name, "last_used": used.isoformat() if used else None} for name, used in rows]

    @staticmethod
    async def voucher_config(tenant_id: str) -> dict:
        """Filter options sourced from the accounts configuration, not the UI."""
        factory = get_session_factory()
        async with factory() as session:
            settings = await AccountsService._accounts_settings_row(session, tenant_id)
            modes = (
                list(settings.payment_modes)
                if settings is not None and settings.payment_modes
                else list(DEFAULT_PAYMENT_MODES)
            )
        return {
            "voucher_types": [
                {"value": value, "label": VOUCHER_TYPE_LABELS.get(value, value.title())}
                for value in VOUCHER_TYPES
            ],
            "statuses": [
                {"value": value, "label": STATUS_LABELS.get(value, value.title())}
                for value in ("POSTED", "PENDING_APPROVAL", "APPROVED", "CANCELLED", "DRAFT")
            ],
            "payment_modes": modes,
            "groupable_columns": [
                "voucher_date", "voucher_type", "party_name", "debit_account_name",
                "credit_account_name", "payment_mode", "bank_name", "status",
            ],
        }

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

        voucher_date = _date(data.get("voucher_date"))
        factory = get_session_factory()
        async with factory() as session:
            voucher_no = await AccountsService._next_voucher_no(
                session, tenant_id, voucher_type, voucher_date
            )
            row = Voucher(
                id=_id(), institution_id=tenant_id, voucher_no=voucher_no,
                voucher_date=voucher_date, voucher_type=voucher_type,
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

    # ── voucher entry (single business form -> balanced double entry) ───────
    @staticmethod
    def _entry_amount(data: dict) -> Decimal:
        amount = _dec(data.get("amount"))
        if amount <= 0 or amount > MAX_AMOUNT:
            raise AccountsError("INVALID_AMOUNT")
        try:
            return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        except InvalidOperation as exc:
            raise AccountsError("INVALID_AMOUNT") from exc

    @staticmethod
    async def _validate_entry_date(
        session: Any, tenant_id: str, voucher_date: date, settings: Any
    ) -> Any:
        today = date.today()
        if voucher_date > today:
            raise AccountsError("FUTURE_DATE_NOT_ALLOWED")
        if settings is not None:
            if not settings.allow_past_dates and voucher_date < today:
                raise AccountsError("PAST_DATE_NOT_ALLOWED")
            limit = int(settings.past_date_limit_days or 0)
            if limit > 0 and (today - voucher_date).days > limit:
                raise AccountsError("DATE_OUTSIDE_ALLOWED_PERIOD")
        return await AccountsService._financial_year_for(
            session, tenant_id, voucher_date, required=True
        )

    @staticmethod
    async def _entry_accounts(session: Any, tenant_id: str, data: dict) -> tuple[Any, Any, Any]:
        """Resolve and validate the business head/account and the cash-bank side."""
        from app.models import Account, AccountHead

        voucher_type = str(data.get("voucher_type") or "").upper()
        account_id = data.get("head_account_id") or data.get("account_id")
        head_id = data.get("head_id")
        cash_account_id = data.get("cash_account_id") or data.get("counter_account_id")
        if not account_id:
            raise AccountsError("ACCOUNT_REQUIRED")
        if not cash_account_id:
            raise AccountsError("CASH_ACCOUNT_REQUIRED")

        business = (
            await session.execute(
                select(Account).where(
                    Account.institution_id == tenant_id, Account.id == account_id
                )
            )
        ).scalar_one_or_none()
        if business is None or not business.is_active:
            raise AccountsError("INVALID_VOUCHER_ACCOUNT")
        cash = (
            await session.execute(
                select(Account).where(
                    Account.institution_id == tenant_id, Account.id == cash_account_id
                )
            )
        ).scalar_one_or_none()
        if cash is None or not cash.is_active:
            raise AccountsError("INVALID_VOUCHER_ACCOUNT")

        if voucher_type == "CONTRA":
            if business.account_type not in ("CASH", "BANK") or cash.account_type not in (
                "CASH",
                "BANK",
            ):
                raise AccountsError("CONTRA_REQUIRES_CASH_BANK")
            if business.id == cash.id:
                raise AccountsError("CONTRA_ACCOUNTS_MUST_DIFFER")
            head = (
                await session.execute(
                    select(AccountHead).where(
                        AccountHead.institution_id == tenant_id,
                        AccountHead.id == business.head_id,
                    )
                )
            ).scalar_one_or_none()
            if head is None:
                raise AccountsError("INVALID_VOUCHER_ACCOUNT")
            return business, cash, head

        head_id = head_id or business.head_id
        if head_id != business.head_id:
            raise AccountsError("ACCOUNT_HEAD_MISMATCH")
        head = (
            await session.execute(
                select(AccountHead).where(
                    AccountHead.institution_id == tenant_id, AccountHead.id == head_id
                )
            )
        ).scalar_one_or_none()
        if head is None or not head.is_active:
            raise AccountsError("INVALID_VOUCHER_ACCOUNT")

        if voucher_type not in ("JOURNAL", "CONTRA"):
            mode = str(data.get("payment_mode") or "CASH").upper()
            if mode == "CASH" and cash.account_type != "CASH":
                raise AccountsError("PAYMENT_MODE_ACCOUNT_MISMATCH")
            if mode in ("BANK", "BANK_TRANSFER", "CHEQUE", "UPI", "NEFT", "RTGS", "ONLINE_TRANSFER") and (
                cash.account_type != "BANK"
            ):
                raise AccountsError("PAYMENT_MODE_ACCOUNT_MISMATCH")
        return business, cash, head

    @staticmethod
    def _vehicle_expense_block(data: dict, *, required: bool = False) -> dict | None:
        """Normalise the optional vehicle-expense block on a payment payload."""
        block = data.get("vehicle_expense")
        if block is None:
            if required:
                raise AccountsError("VEHICLE_EXPENSE_REQUIRED")
            return None
        if not isinstance(block, dict):
            raise AccountsError("INVALID_VEHICLE_EXPENSE")
        vehicle_id = str(block.get("vehicle_id") or "").strip()
        if not vehicle_id:
            raise AccountsError("VEHICLE_REQUIRED")
        category = str(block.get("category") or "").strip().upper()
        if category not in VEHICLE_EXPENSE_CATEGORIES:
            raise AccountsError("INVALID_VEHICLE_CATEGORY")
        driver_name = block.get("driver_name")
        driver_name = str(driver_name).strip() if driver_name else None
        if driver_name and len(driver_name) > 150:
            raise AccountsError("INVALID_DRIVER_NAME")
        return {"vehicle_id": vehicle_id, "category": category, "driver_name": driver_name}

    @staticmethod
    async def _resolve_vehicle(
        session: Any, tenant_id: str, vehicle_id: str, *, require_active: bool = True
    ) -> Any:
        from app.models import Vehicle

        vehicle = (
            await session.execute(
                select(Vehicle).where(
                    Vehicle.institution_id == tenant_id, Vehicle.id == vehicle_id
                )
            )
        ).scalar_one_or_none()
        if vehicle is None:
            raise AccountsError("VEHICLE_NOT_FOUND")
        if require_active and not vehicle.is_active:
            raise AccountsError("VEHICLE_INACTIVE")
        return vehicle

    @staticmethod
    async def _linked_vehicle_expense(
        session: Any, tenant_id: str, voucher_id: str
    ) -> Any:
        from app.models import VehicleExpense

        return (
            await session.execute(
                select(VehicleExpense).where(
                    VehicleExpense.institution_id == tenant_id,
                    VehicleExpense.voucher_id == voucher_id,
                )
            )
        ).scalar_one_or_none()

    @staticmethod
    async def _sync_linked_vehicle_expense(
        session: Any,
        tenant_id: str,
        voucher: Any,
        *,
        actor_id: str,
        block: dict,
        vehicle: Any,
        head: Any,
    ) -> Any:
        """Write or update the vehicle row bound to this voucher.

        Runs in the voucher transaction: the expense and the balanced ledger
        commit or roll back together.
        """
        from app.models import VehicleExpense

        linked = await AccountsService._linked_vehicle_expense(
            session, tenant_id, voucher.id
        )
        status = (
            "POSTED"
            if voucher.status == "POSTED"
            else ("CANCELLED" if voucher.status == "CANCELLED" else "PENDING")
        )
        if linked is None:
            linked = VehicleExpense(
                id=_id(),
                institution_id=tenant_id,
                vehicle_id=vehicle.id,
                expense_date=voucher.voucher_date,
                driver_name=block["driver_name"] or vehicle.driver_name,
                category=block["category"],
                amount=voucher.total_debit,
                payment_mode=voucher.payment_mode,
                description=voucher.description,
                status=status,
                voucher_id=voucher.id,
                created_by=actor_id,
            )
            session.add(linked)
            return linked
        linked.vehicle_id = vehicle.id
        linked.expense_date = voucher.voucher_date
        linked.driver_name = block["driver_name"] or linked.driver_name or vehicle.driver_name
        linked.category = block["category"]
        linked.amount = voucher.total_debit
        linked.payment_mode = voucher.payment_mode
        linked.description = voucher.description
        linked.status = status
        return linked

    @staticmethod
    def _fuel_entry_block(data: dict, *, required: bool = False) -> dict | None:
        """Normalise and validate the optional fuel block on a payment payload."""
        block = data.get("fuel_entry")
        if block is None:
            if required:
                raise AccountsError("FUEL_ENTRY_REQUIRED")
            return None
        if not isinstance(block, dict):
            raise AccountsError("INVALID_FUEL_ENTRY")
        vehicle_id = str(block.get("vehicle_id") or "").strip()
        if not vehicle_id:
            raise AccountsError("VEHICLE_REQUIRED")
        quantity = _dec(block.get("quantity_litres"))
        if quantity <= 0:
            raise AccountsError("INVALID_FUEL_QUANTITY")
        reading = _dec(block.get("reading") or 0)
        if reading < 0:
            raise AccountsError("INVALID_FUEL_READING")
        previous = _dec(block.get("previous_reading") or 0)
        if previous < 0:
            raise AccountsError("INVALID_FUEL_READING")
        if previous and reading < previous:
            raise AccountsError("FUEL_READING_BEHIND_PREVIOUS")
        fuel_type = str(block.get("fuel_type") or "DIESEL").strip().upper()
        if fuel_type not in FUEL_TYPES:
            raise AccountsError("INVALID_FUEL_TYPE")
        fuel_station = str(block.get("fuel_station") or "").strip()
        if len(fuel_station) > 150:
            raise AccountsError("INVALID_FUEL_STATION")
        driver_name = block.get("driver_name")
        driver_name = str(driver_name).strip() if driver_name else None
        if driver_name and len(driver_name) > 150:
            raise AccountsError("INVALID_DRIVER_NAME")
        return {
            "vehicle_id": vehicle_id,
            "quantity_litres": quantity,
            "reading": reading,
            "previous_reading": previous,
            "fuel_type": fuel_type,
            "fuel_station": fuel_station,
            "driver_name": driver_name,
        }

    @staticmethod
    async def _linked_fuel_entry(session: Any, tenant_id: str, voucher_id: str) -> Any:
        from app.models import FuelEntry

        return (
            await session.execute(
                select(FuelEntry).where(
                    FuelEntry.institution_id == tenant_id,
                    FuelEntry.voucher_id == voucher_id,
                )
            )
        ).scalar_one_or_none()

    @staticmethod
    async def _last_fuel_reading(
        session: Any, tenant_id: str, vehicle_id: str, exclude_voucher_id: str | None = None
    ) -> Decimal:
        from app.models import FuelEntry, Voucher

        stmt = (
            select(FuelEntry.current_reading)
            .join(Voucher, Voucher.id == FuelEntry.voucher_id)
            .where(
                FuelEntry.institution_id == tenant_id,
                Voucher.institution_id == tenant_id,
                FuelEntry.vehicle_id == vehicle_id,
                Voucher.status != "CANCELLED",
            )
            .order_by(Voucher.voucher_date.desc(), Voucher.created_at.desc())
            .limit(1)
        )
        if exclude_voucher_id:
            stmt = stmt.where(FuelEntry.voucher_id != exclude_voucher_id)
        value = (await session.execute(stmt)).scalar_one_or_none()
        return _dec(value or 0)

    @staticmethod
    async def _sync_linked_fuel_entry(
        session: Any,
        tenant_id: str,
        voucher: Any,
        *,
        actor_id: str,
        block: dict,
        vehicle: Any,
        business: Any,
        cash: Any,
    ) -> Any:
        """Write the fuel row in the same transaction as the voucher/ledger."""
        from app.models import FuelEntry

        linked = await AccountsService._linked_fuel_entry(session, tenant_id, voucher.id)
        previous = block["previous_reading"] or await AccountsService._last_fuel_reading(
            session, tenant_id, vehicle.id, voucher.id
        )
        if previous and block["reading"] < previous:
            raise AccountsError("FUEL_READING_BEHIND_PREVIOUS")
        status = (
            "POSTED"
            if voucher.status == "POSTED"
            else ("CANCELLED" if voucher.status == "CANCELLED" else "PENDING")
        )
        rate = voucher.total_debit / block["quantity_litres"]
        values = {
            "entry_no": voucher.voucher_no,
            "entry_date": voucher.voucher_date,
            "party_name": voucher.party_name,
            "vehicle_id": vehicle.id,
            "fuel_type": block["fuel_type"],
            "fuel_station": block["fuel_station"] or voucher.party_name or "",
            "quantity_litres": block["quantity_litres"],
            "rate_per_litre": rate,
            "total_amount": voucher.total_debit,
            "odometer_reading": block["reading"],
            "previous_reading": previous,
            "current_reading": block["reading"],
            "driver_name": block["driver_name"] or vehicle.driver_name,
            "payment_mode": voucher.payment_mode,
            "remarks": voucher.description,
            "debit_account_id": business.id,
            "credit_account_id": cash.id,
            "cash_account_id": cash.id,
            "status": status,
            "voucher_id": voucher.id,
            "updated_by": actor_id,
            "updated_at": _now(),
        }
        if linked is None:
            linked = FuelEntry(
                id=_id(), institution_id=tenant_id, created_by=actor_id, **values
            )
            session.add(linked)
            return linked
        for key, value in values.items():
            setattr(linked, key, value)
        return linked

    @staticmethod
    async def _sync_voucher_cheque(
        session: Any, tenant_id: str, actor_id: str, row: Any, data: dict, cash: Any
    ) -> None:
        """Keep the cheque register consistent with an editable voucher.

        Only cheque-mode vouchers own a cheque row; switching the mode away
        removes the row again (valid only while the voucher is still editable).
        """
        from app.models import Cheque

        existing = (
            (
                await session.execute(
                    select(Cheque)
                    .where(
                        Cheque.institution_id == tenant_id,
                        Cheque.voucher_id == row.id,
                    )
                    .order_by(Cheque.created_at)
                )
            )
            .scalars()
            .all()
        )
        is_cheque = row.payment_mode == "CHEQUE" and row.voucher_type in (
            "PAYMENT",
            "RECEIPT",
            "DEBIT_NOTE",
            "CREDIT_NOTE",
        )
        if not is_cheque:
            for cheque in existing:
                await session.delete(cheque)
            return

        cheque_no = str(data.get("cheque_no") or row.reference_no or "").strip()
        if not cheque_no:
            raise AccountsError("CHEQUE_NO_REQUIRED")
        if len(cheque_no) > 60:
            raise AccountsError("INVALID_CHEQUE_NO")
        bank_name = str(
            data.get("bank_name") or (cash.bank_name if cash is not None else "") or ""
        ).strip()
        if len(bank_name) > 150:
            raise AccountsError("INVALID_BANK_NAME")
        cheque_date = _date(data.get("cheque_date") or row.voucher_date)
        cheque = existing[0] if existing else None
        if cheque is None:
            cheque = Cheque(
                id=_id(),
                institution_id=tenant_id,
                voucher_id=row.id,
                cheque_no=cheque_no,
                bank_name=bank_name or "—",
                account_name=cash.name if cash is not None else None,
                account_id=cash.id if cash is not None else None,
                cheque_date=cheque_date,
                amount=row.total_debit,
                party_name=row.party_name,
                status="TO_BE_CLEARED",
                created_by=actor_id,
            )
            session.add(cheque)
        else:
            cheque.cheque_no = cheque_no
            cheque.bank_name = bank_name or cheque.bank_name
            cheque.account_name = cash.name if cash is not None else cheque.account_name
            cheque.account_id = cash.id if cash is not None else cheque.account_id
            cheque.cheque_date = cheque_date
            cheque.amount = row.total_debit
            cheque.party_name = row.party_name
        for extra in existing[1:]:
            await session.delete(extra)
        try:
            await session.flush()
        except IntegrityError as exc:
            raise AccountsError("DUPLICATE_CHEQUE") from exc

    @staticmethod
    async def _post_lines(
        session: Any, tenant_id: str, actor_id: str, row: Any, lines: list[Any]
    ) -> None:
        """Write the append-only ledger entries for a voucher's lines."""
        from app.models import LedgerEntry

        for line in lines:
            current = (
                await session.execute(
                    select(
                        func.coalesce(func.sum(LedgerEntry.debit - LedgerEntry.credit), 0)
                    ).where(
                        LedgerEntry.institution_id == tenant_id,
                        LedgerEntry.account_id == line.account_id,
                    )
                )
            ).scalar_one() or Decimal("0")
            balance = Decimal(str(current)) + (line.debit - line.credit)
            session.add(
                LedgerEntry(
                    id=_id(),
                    institution_id=tenant_id,
                    voucher_id=row.id,
                    account_id=line.account_id,
                    head_id=line.head_id,
                    entry_date=row.voucher_date,
                    value_date=row.voucher_date,
                    debit=line.debit,
                    credit=line.credit,
                    balance_after=balance,
                    source_domain=row.source_domain,
                    reference_no=row.reference_no,
                    narration=line.narration,
                    actor_id=actor_id,
                    posted_at=_now(),
                )
            )

    @staticmethod
    async def _voucher_detail(session: Any, tenant_id: str, voucher_id: str) -> dict:
        from app.models import (
            Account,
            AccountHead,
            Artifact,
            Cheque,
            FuelEntry,
            User,
            Vehicle,
            VehicleExpense,
            Voucher,
            VoucherLine,
        )

        row = (
            await session.execute(
                select(Voucher).where(
                    Voucher.institution_id == tenant_id, Voucher.id == voucher_id
                )
            )
        ).scalar_one_or_none()
        if row is None or row.institution_id != tenant_id:
            raise AccountsError("VOUCHER_NOT_FOUND")
        lines = (
            await session.execute(
                select(
                    VoucherLine,
                    Account.name,
                    Account.code,
                    Account.account_type,
                    Account.bank_name,
                    AccountHead.name,
                    AccountHead.code,
                )
                .join(Account, Account.id == VoucherLine.account_id)
                .join(AccountHead, AccountHead.id == VoucherLine.head_id)
                .where(
                    VoucherLine.institution_id == tenant_id,
                    VoucherLine.voucher_id == row.id,
                )
                .order_by(VoucherLine.line_order)
            )
        ).all()
        debit_line = next((entry for entry in lines if entry[0].debit > 0), None)
        credit_line = next((entry for entry in lines if entry[0].credit > 0), None)
        cash_line = next(
            (entry for entry in lines if entry[3] in ("CASH", "BANK")),
            None,
        )
        cheque = (
            await session.execute(
                select(Cheque)
                .where(
                    Cheque.institution_id == tenant_id,
                    Cheque.voucher_id == row.id,
                )
                .order_by(Cheque.cheque_date.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        is_cheque = row.payment_mode in CHEQUE_MODES
        vehicle_row = (
            await session.execute(
                select(VehicleExpense, Vehicle)
                .join(Vehicle, Vehicle.id == VehicleExpense.vehicle_id)
                .where(
                    VehicleExpense.institution_id == tenant_id,
                    VehicleExpense.voucher_id == row.id,
                )
                .limit(1)
            )
        ).first()
        vehicle = None
        if vehicle_row is not None:
            expense, linked_vehicle = vehicle_row
            vehicle = {
                "expense_id": expense.id,
                "vehicle_id": linked_vehicle.id,
                "vehicle_number": linked_vehicle.vehicle_number,
                "vehicle_name": linked_vehicle.vehicle_name,
                "vehicle_type": linked_vehicle.vehicle_type,
                "driver_name": expense.driver_name or linked_vehicle.driver_name,
                "category": expense.category,
                "category_label": VEHICLE_CATEGORY_LABELS.get(
                    expense.category, expense.category.replace("_", " ").title()
                ),
                "expense_status": expense.status,
            }
        fuel_row = (
            await session.execute(
                select(FuelEntry, Vehicle)
                .join(Vehicle, Vehicle.id == FuelEntry.vehicle_id)
                .where(
                    FuelEntry.institution_id == tenant_id,
                    FuelEntry.voucher_id == row.id,
                )
                .limit(1)
            )
        ).first()
        fuel = None
        if fuel_row is not None:
            entry, fuel_vehicle = fuel_row
            previous = _dec(entry.previous_reading or 0)
            current = _dec(entry.current_reading or entry.odometer_reading or 0)
            quantity = _dec(entry.quantity_litres)
            fuel = {
                "entry_id": entry.id,
                "vehicle_id": fuel_vehicle.id,
                "vehicle_number": fuel_vehicle.vehicle_number,
                "vehicle_name": fuel_vehicle.vehicle_name,
                "vehicle_type": fuel_vehicle.vehicle_type,
                "fuel_type": entry.fuel_type or fuel_vehicle.fuel_type,
                "fuel_station": entry.fuel_station,
                "driver_name": entry.driver_name or fuel_vehicle.driver_name,
                "quantity_litres": _money(quantity),
                "rate_per_litre": _money(entry.rate_per_litre),
                "previous_reading": _money(previous),
                "current_reading": _money(current),
                "consumption_per_litre": (
                    _money((current - previous) / quantity) if current > previous and quantity > 0 else None
                ),
                "entry_status": entry.status,
            }
        attachments = (
            await session.execute(
                select(Artifact)
                .where(
                    Artifact.institution_id == tenant_id,
                    Artifact.entity_type == "voucher",
                    Artifact.entity_id == row.id,
                    Artifact.is_active.is_(True),
                )
                .order_by(Artifact.created_at)
            )
        ).scalars().all()
        actor_ids = {
            value
            for value in (
                row.created_by,
                row.updated_by,
                row.approved_by,
                row.posted_by,
                row.cancelled_by,
            )
            if value
        }
        names: dict[str, str] = {}
        if actor_ids:
            names = {
                user_id: name
                for user_id, name in (
                    await session.execute(
                        scope_select(select(User.id, User.name), User)
                        .where(User.institution_id == tenant_id, User.id.in_(actor_ids))
                    )
                ).all()
            }
        return {
            "id": row.id,
            "voucher_no": row.voucher_no,
            "voucher_date": row.voucher_date.isoformat(),
            "voucher_type": row.voucher_type,
            "source_domain": row.source_domain,
            "campus_id": row.campus_id,
            "payment_mode": row.payment_mode,
            "reference_no": row.reference_no,
            "party_name": row.party_name,
            "description": row.description,
            "remarks": row.remarks,
            "total_debit": _money(row.total_debit),
            "total_credit": _money(row.total_credit),
            "status": row.status,
            "created_by": row.created_by,
            "created_by_name": names.get(row.created_by or ""),
            "updated_by": row.updated_by,
            "approved_by": row.approved_by,
            "posted_by": row.posted_by,
            "cancelled_by": row.cancelled_by,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            "approved_at": row.approved_at.isoformat() if row.approved_at else None,
            "posted_at": row.posted_at.isoformat() if row.posted_at else None,
            "cancelled_at": row.cancelled_at.isoformat() if row.cancelled_at else None,
            "cancellation_reason": row.cancellation_reason,
            "idempotency_key": row.idempotency_key,
            "duplicate": False,
            "vehicle": vehicle,
            "fuel": fuel,
            "debit_account_name": (
                f"{debit_line[1]} ({debit_line[2]})" if debit_line else None
            ),
            "credit_account_name": (
                f"{credit_line[1]} ({credit_line[2]})" if credit_line else None
            ),
            "head_name": debit_line[5] if debit_line else (cash_line[5] if cash_line else None),
            "bank_account_name": cash_line[1] if cash_line else None,
            "bank_name": (
                cheque.bank_name
                if cheque
                else (cash_line[4] if cash_line else None)
            ),
            "cheque_no": (
                cheque.cheque_no if cheque else (row.reference_no if is_cheque else None)
            ),
            "cheque_date": cheque.cheque_date.isoformat() if cheque else None,
            "lines": [
                {
                    "id": line.id,
                    "account_id": line.account_id,
                    "account_name": account_name,
                    "account_code": account_code,
                    "account_type": account_type,
                    "head_id": line.head_id,
                    "head_name": head_name,
                    "head_code": head_code,
                    "debit": _money(line.debit),
                    "credit": _money(line.credit),
                    "narration": line.narration,
                }
                for line, account_name, account_code, account_type, _bank, head_name, head_code in lines
            ],
            "attachments": [
                {
                    "id": artifact.id,
                    "file_name": artifact.original_name
                    or artifact.storage_path.rsplit("/", 1)[-1],
                    "mime": artifact.mime,
                    "size_bytes": artifact.size_bytes,
                    "security_status": artifact.security_status,
                    "created_at": artifact.created_at.isoformat()
                    if artifact.created_at
                    else None,
                }
                for artifact in attachments
            ],
        }

    @staticmethod
    async def create_voucher_entry(
        tenant_id: str, actor_id: str, data: dict, can_post: bool = True
    ) -> dict:
        """Create one balanced voucher from the single-form entry payload.

        The client never supplies debit/credit totals. The server derives the
        two lines from the transaction type, validates the accounting period,
        posts the ledger inside the same transaction and binds attachments.
        """
        from app.models import Account, Voucher, VoucherLine

        voucher_type = str(data.get("voucher_type") or "").upper()
        if voucher_type not in VOUCHER_TYPES:
            raise AccountsError("INVALID_VOUCHER_TYPE")
        vehicle_block = AccountsService._vehicle_expense_block(data)
        fuel_block = AccountsService._fuel_entry_block(data)
        if vehicle_block is not None and fuel_block is not None:
            raise AccountsError("INVALID_FUEL_ENTRY")
        if vehicle_block is not None or fuel_block is not None:
            # Both are payments: expense debit, cash/bank credit.
            voucher_type = "PAYMENT"
        amount = AccountsService._entry_amount(data)
        voucher_date = _date(data.get("voucher_date") or date.today())
        party_name = str(data.get("party_name") or "").strip()
        narration = str(data.get("narration") or data.get("description") or "").strip()
        payment_mode = str(data.get("payment_mode") or "CASH").upper()
        reference_no = (
            str(data.get("reference_no")).strip() if data.get("reference_no") else None
        )
        idempotency_key = (
            str(data.get("idempotency_key")).strip()
            if data.get("idempotency_key")
            else None
        )
        if len(party_name) > 150:
            raise AccountsError("INVALID_PARTY_NAME")
        if len(narration) > 2000:
            raise AccountsError("NARRATION_TOO_LONG")
        if idempotency_key and len(idempotency_key) > 80:
            raise AccountsError("INVALID_IDEMPOTENCY_KEY")
        if voucher_type in ("PAYMENT", "RECEIPT", "DEBIT_NOTE", "CREDIT_NOTE") and not party_name:
            raise AccountsError("PARTY_REQUIRED")
        attachment_ids = list(dict.fromkeys(str(v) for v in (data.get("attachment_ids") or [])))
        if len(attachment_ids) > 10:
            raise AccountsError("TOO_MANY_ATTACHMENTS")

        factory = get_session_factory()
        async with factory() as session:
            if idempotency_key:
                existing = (
                    await session.execute(
                        select(Voucher).where(
                            Voucher.institution_id == tenant_id,
                            Voucher.idempotency_key == idempotency_key,
                        )
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    detail = await AccountsService._voucher_detail(
                        session, tenant_id, existing.id
                    )
                    detail["duplicate"] = True
                    return detail

            settings = await AccountsService._accounts_settings_row(session, tenant_id)
            allowed_modes = list(settings.payment_modes) if settings is not None else list(
                DEFAULT_PAYMENT_MODES
            )
            if fuel_block is not None:
                allowed_modes = list(dict.fromkeys([*allowed_modes, *FUEL_PAYMENT_MODES]))
            if voucher_type not in ("CONTRA", "JOURNAL") and payment_mode not in allowed_modes:
                raise AccountsError("INVALID_PAYMENT_MODE")
            fy = await AccountsService._validate_entry_date(
                session, tenant_id, voucher_date, settings
            )
            business, cash, head = await AccountsService._entry_accounts(
                session, tenant_id, {**data, "voucher_type": voucher_type}
            )
            vehicle = None
            if vehicle_block is not None or fuel_block is not None:
                if head.category != "EXPENSE":
                    raise AccountsError("INVALID_EXPENSE_ACCOUNT")
                vehicle_id = (
                    vehicle_block["vehicle_id"] if vehicle_block is not None else fuel_block["vehicle_id"]
                )
                vehicle = await AccountsService._resolve_vehicle(
                    session, tenant_id, vehicle_id
                )

            business_debit = voucher_type in DEBIT_BUSINESS_TYPES
            voucher_no = await AccountsService._next_voucher_no(
                session, tenant_id, voucher_type, voucher_date
            )
            draft = bool(data.get("save_as_draft"))
            posted = bool(can_post and not draft)
            status = "DRAFT" if draft else ("POSTED" if posted else "PENDING_APPROVAL")
            now = _now()
            row = Voucher(
                id=_id(),
                institution_id=tenant_id,
                financial_year_id=fy.id if fy is not None else None,
                voucher_no=voucher_no,
                voucher_date=voucher_date,
                voucher_type=voucher_type,
                source_domain=(
                    FUEL_ENTRY_SOURCE
                    if fuel_block is not None
                    else (VEHICLE_EXPENSE_SOURCE if vehicle_block is not None else "ACCOUNTS")
                ),
                campus_id=data.get("campus_id"),
                payment_mode=payment_mode,
                reference_no=reference_no,
                party_name=party_name or None,
                idempotency_key=idempotency_key,
                description=narration or None,
                remarks=data.get("remarks"),
                total_debit=amount,
                total_credit=amount,
                status=status,
                created_by=actor_id,
                updated_by=actor_id,
                approved_by=actor_id if posted else None,
                approved_at=now if posted else None,
                posted_by=actor_id if posted else None,
                posted_at=now if posted else None,
            )
            session.add(row)
            await session.flush()

            lines = [
                VoucherLine(
                    id=_id(),
                    institution_id=tenant_id,
                    voucher_id=row.id,
                    account_id=business.id,
                    head_id=head.id,
                    debit=amount if business_debit else Decimal("0"),
                    credit=Decimal("0") if business_debit else amount,
                    narration=narration or None,
                    line_order=1,
                ),
                VoucherLine(
                    id=_id(),
                    institution_id=tenant_id,
                    voucher_id=row.id,
                    account_id=cash.id,
                    head_id=cash.head_id,
                    debit=Decimal("0") if business_debit else amount,
                    credit=amount if business_debit else Decimal("0"),
                    narration=narration or None,
                    line_order=2,
                ),
            ]
            for line in lines:
                session.add(line)
            if posted:
                await AccountsService._post_lines(session, tenant_id, actor_id, row, lines)
            await AccountsService._sync_voucher_cheque(
                session, tenant_id, actor_id, row, data, cash
            )
            if vehicle_block is not None and vehicle is not None:
                await AccountsService._sync_linked_vehicle_expense(
                    session,
                    tenant_id,
                    row,
                    actor_id=actor_id,
                    block=vehicle_block,
                    vehicle=vehicle,
                    head=head,
                )
            if fuel_block is not None and vehicle is not None:
                await AccountsService._sync_linked_fuel_entry(
                    session,
                    tenant_id,
                    row,
                    actor_id=actor_id,
                    block=fuel_block,
                    vehicle=vehicle,
                    business=business,
                    cash=cash,
                )

            if attachment_ids:
                from app.services.storage.artifact_service import (
                    ArtifactService,
                    ArtifactServiceError,
                )

                try:
                    await ArtifactService.bind(
                        session,
                        artifact_ids=attachment_ids,
                        entity_type="voucher",
                        entity_id=row.id,
                        actor_id=actor_id,
                    )
                except ArtifactServiceError as exc:
                    raise AccountsError(exc.code) from exc

            _audit(
                session,
                tenant_id,
                "voucher",
                row.id,
                "created",
                actor_id,
                after={
                    "voucher_no": row.voucher_no,
                    "voucher_type": voucher_type,
                    "amount": _money(amount),
                    "party_name": party_name,
                    "status": status,
                },
            )
            if posted:
                _audit(
                    session,
                    tenant_id,
                    "voucher",
                    row.id,
                    "posted",
                    actor_id,
                    after={"status": "POSTED", "amount": _money(amount)},
                )
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                if idempotency_key:
                    existing = (
                        await session.execute(
                            select(Voucher).where(
                                Voucher.institution_id == tenant_id,
                                Voucher.idempotency_key == idempotency_key,
                            )
                        )
                    ).scalar_one_or_none()
                    if existing is not None:
                        detail = await AccountsService._voucher_detail(
                            session, tenant_id, existing.id
                        )
                        detail["duplicate"] = True
                        return detail
                raise AccountsError("DUPLICATE_VOUCHER_NUMBER") from exc
            return await AccountsService._voucher_detail(session, tenant_id, row.id)

    @staticmethod
    async def update_voucher_entry(
        tenant_id: str, actor_id: str, voucher_id: str, data: dict, can_post: bool = True
    ) -> dict:
        """Edit a draft/pending voucher. Posted vouchers are corrected by reversal."""
        from app.models import Voucher, VoucherLine

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(Voucher).where(
                        Voucher.institution_id == tenant_id, Voucher.id == voucher_id
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise AccountsError("VOUCHER_NOT_FOUND")
            if row.status not in ("DRAFT", "PENDING_APPROVAL"):
                raise AccountsError("VOUCHER_NOT_EDITABLE")

            linked_expense = await AccountsService._linked_vehicle_expense(
                session, tenant_id, row.id
            )
            linked_fuel = await AccountsService._linked_fuel_entry(session, tenant_id, row.id)
            vehicle_block = AccountsService._vehicle_expense_block(data)
            fuel_block = AccountsService._fuel_entry_block(data)
            if vehicle_block is not None and fuel_block is not None:
                raise AccountsError("INVALID_FUEL_ENTRY")
            if fuel_block is None and linked_fuel is not None:
                fuel_block = {
                    "vehicle_id": linked_fuel.vehicle_id,
                    "quantity_litres": linked_fuel.quantity_litres,
                    "reading": linked_fuel.current_reading or _dec(0),
                    "previous_reading": linked_fuel.previous_reading or _dec(0),
                    "fuel_type": linked_fuel.fuel_type or "DIESEL",
                    "fuel_station": linked_fuel.fuel_station or "",
                    "driver_name": linked_fuel.driver_name,
                }
            if vehicle_block is None and linked_expense is not None:
                vehicle_block = {
                    "vehicle_id": linked_expense.vehicle_id,
                    "category": linked_expense.category,
                    "driver_name": linked_expense.driver_name,
                }

            voucher_type = str(data.get("voucher_type") or row.voucher_type).upper()
            if vehicle_block is not None or fuel_block is not None:
                voucher_type = "PAYMENT"
            if voucher_type not in VOUCHER_TYPES:
                raise AccountsError("INVALID_VOUCHER_TYPE")
            amount = AccountsService._entry_amount(data)
            voucher_date = _date(data.get("voucher_date") or row.voucher_date)
            party_name = str(data.get("party_name") or "").strip()
            narration = str(data.get("narration") or data.get("description") or "").strip()
            payment_mode = str(data.get("payment_mode") or row.payment_mode).upper()
            if len(party_name) > 150:
                raise AccountsError("INVALID_PARTY_NAME")
            if len(narration) > 2000:
                raise AccountsError("NARRATION_TOO_LONG")
            if voucher_type in ("PAYMENT", "RECEIPT", "DEBIT_NOTE", "CREDIT_NOTE") and not party_name:
                raise AccountsError("PARTY_REQUIRED")
            attachment_ids = list(
                dict.fromkeys(str(v) for v in (data.get("attachment_ids") or []))
            )
            if len(attachment_ids) > 10:
                raise AccountsError("TOO_MANY_ATTACHMENTS")

            settings = await AccountsService._accounts_settings_row(session, tenant_id)
            allowed_modes = list(settings.payment_modes) if settings is not None else list(
                DEFAULT_PAYMENT_MODES
            )
            if fuel_block is not None:
                allowed_modes = list(dict.fromkeys([*allowed_modes, *FUEL_PAYMENT_MODES]))
            if voucher_type not in ("CONTRA", "JOURNAL") and payment_mode not in allowed_modes:
                raise AccountsError("INVALID_PAYMENT_MODE")
            fy = await AccountsService._validate_entry_date(
                session, tenant_id, voucher_date, settings
            )
            business, cash, head = await AccountsService._entry_accounts(
                session, tenant_id, {**data, "voucher_type": voucher_type}
            )
            vehicle = None
            if vehicle_block is not None or fuel_block is not None:
                if head.category != "EXPENSE":
                    raise AccountsError("INVALID_EXPENSE_ACCOUNT")
                vehicle_id = (
                    vehicle_block["vehicle_id"] if vehicle_block is not None else fuel_block["vehicle_id"]
                )
                vehicle = await AccountsService._resolve_vehicle(
                    session,
                    tenant_id,
                    vehicle_id,
                    require_active=linked_expense is None and linked_fuel is None,
                )
            business_debit = voucher_type in DEBIT_BUSINESS_TYPES
            before = {
                "voucher_type": row.voucher_type,
                "voucher_date": row.voucher_date.isoformat(),
                "amount": _money(row.total_debit),
                "party_name": row.party_name,
                "status": row.status,
            }

            for line in (
                await session.execute(
                    select(VoucherLine).where(
                        VoucherLine.institution_id == tenant_id,
                        VoucherLine.voucher_id == row.id,
                    )
                )
            ).scalars().all():
                await session.delete(line)
            await session.flush()

            row.voucher_type = voucher_type
            row.voucher_date = voucher_date
            if fuel_block is not None:
                row.source_domain = FUEL_ENTRY_SOURCE
            elif vehicle_block is not None:
                row.source_domain = VEHICLE_EXPENSE_SOURCE
            row.financial_year_id = fy.id if fy is not None else None
            row.payment_mode = payment_mode
            row.reference_no = (
                str(data.get("reference_no")).strip() if data.get("reference_no") else None
            )
            row.party_name = party_name or None
            row.description = narration or None
            row.remarks = data.get("remarks")
            row.total_debit = amount
            row.total_credit = amount
            row.updated_by = actor_id
            row.updated_at = _now()
            if data.get("save_as_draft"):
                row.status = "DRAFT"
            elif can_post:
                row.status = "POSTED"
                row.approved_by = row.approved_by or actor_id
                row.approved_at = row.approved_at or _now()
                row.posted_by = actor_id
                row.posted_at = _now()
            else:
                row.status = "PENDING_APPROVAL"
            lines = [
                VoucherLine(
                    id=_id(),
                    institution_id=tenant_id,
                    voucher_id=row.id,
                    account_id=business.id,
                    head_id=head.id,
                    debit=amount if business_debit else Decimal("0"),
                    credit=Decimal("0") if business_debit else amount,
                    narration=narration or None,
                    line_order=1,
                ),
                VoucherLine(
                    id=_id(),
                    institution_id=tenant_id,
                    voucher_id=row.id,
                    account_id=cash.id,
                    head_id=cash.head_id,
                    debit=Decimal("0") if business_debit else amount,
                    credit=amount if business_debit else Decimal("0"),
                    narration=narration or None,
                    line_order=2,
                ),
            ]
            for line in lines:
                session.add(line)
            if row.status == "POSTED":
                await AccountsService._post_lines(session, tenant_id, actor_id, row, lines)
            await AccountsService._sync_voucher_cheque(
                session, tenant_id, actor_id, row, data, cash
            )
            if vehicle_block is not None and vehicle is not None:
                await AccountsService._sync_linked_vehicle_expense(
                    session,
                    tenant_id,
                    row,
                    actor_id=actor_id,
                    block=vehicle_block,
                    vehicle=vehicle,
                    head=head,
                )
            if fuel_block is not None and vehicle is not None:
                await AccountsService._sync_linked_fuel_entry(
                    session,
                    tenant_id,
                    row,
                    actor_id=actor_id,
                    block=fuel_block,
                    vehicle=vehicle,
                    business=business,
                    cash=cash,
                )
            if attachment_ids:
                from app.services.storage.artifact_service import (
                    ArtifactService,
                    ArtifactServiceError,
                )

                try:
                    await ArtifactService.bind(
                        session,
                        artifact_ids=attachment_ids,
                        entity_type="voucher",
                        entity_id=row.id,
                        actor_id=actor_id,
                    )
                except ArtifactServiceError as exc:
                    raise AccountsError(exc.code) from exc
            _audit(
                session,
                tenant_id,
                "voucher",
                row.id,
                "updated",
                actor_id,
                before=before,
                after={
                    "voucher_type": voucher_type,
                    "voucher_date": voucher_date.isoformat(),
                    "amount": _money(amount),
                    "party_name": party_name,
                    "status": row.status,
                },
            )
            await session.commit()
            return await AccountsService._voucher_detail(session, tenant_id, row.id)

    @staticmethod
    def _voucher_filters(stmt: Any, tenant_id: str, filters: dict) -> Any:
        from app.models import FuelEntry, Vehicle, VehicleExpense, Voucher, VoucherLine

        if filters.get("voucher_type"):
            stmt = stmt.where(Voucher.voucher_type == filters["voucher_type"])
        if filters.get("source_domain"):
            stmt = stmt.where(Voucher.source_domain == filters["source_domain"])
        if filters.get("voucher_id"):
            stmt = stmt.where(Voucher.id == filters["voucher_id"])
        if filters.get("status"):
            stmt = stmt.where(Voucher.status == filters["status"])
        if filters.get("payment_mode"):
            stmt = stmt.where(Voucher.payment_mode == filters["payment_mode"])
        if filters.get("date_from"):
            stmt = stmt.where(Voucher.voucher_date >= _date(filters["date_from"]))
        if filters.get("date_to"):
            stmt = stmt.where(Voucher.voucher_date <= _date(filters["date_to"]))
        if filters.get("party"):
            stmt = stmt.where(Voucher.party_name.ilike(f"%{filters['party']}%"))
        if filters.get("search"):
            term = f"%{filters['search'].strip()}%"
            vehicle_match = (
                select(VehicleExpense.voucher_id)
                .join(Vehicle, Vehicle.id == VehicleExpense.vehicle_id)
                .where(
                    VehicleExpense.institution_id == tenant_id,
                    VehicleExpense.voucher_id.is_not(None),
                    or_(
                        Vehicle.vehicle_number.ilike(term),
                        Vehicle.vehicle_name.ilike(term),
                        VehicleExpense.category.ilike(term),
                        VehicleExpense.driver_name.ilike(term),
                    ),
                )
            )
            fuel_match = (
                select(FuelEntry.voucher_id)
                .join(Vehicle, Vehicle.id == FuelEntry.vehicle_id)
                .where(
                    FuelEntry.institution_id == tenant_id,
                    FuelEntry.voucher_id.is_not(None),
                    or_(
                        Vehicle.vehicle_number.ilike(term),
                        Vehicle.vehicle_name.ilike(term),
                        FuelEntry.fuel_type.ilike(term),
                        FuelEntry.party_name.ilike(term),
                    ),
                )
            )
            stmt = stmt.where(
                or_(
                    Voucher.voucher_no.ilike(term),
                    Voucher.party_name.ilike(term),
                    Voucher.reference_no.ilike(term),
                    Voucher.description.ilike(term),
                    Voucher.id.in_(vehicle_match),
                    Voucher.id.in_(fuel_match),
                )
            )
        if filters.get("vehicle_id"):
            stmt = stmt.where(
                or_(
                    Voucher.id.in_(
                        select(VehicleExpense.voucher_id).where(
                            VehicleExpense.institution_id == tenant_id,
                            VehicleExpense.vehicle_id == filters["vehicle_id"],
                        )
                    ),
                    Voucher.id.in_(
                        select(FuelEntry.voucher_id).where(
                            FuelEntry.institution_id == tenant_id,
                            FuelEntry.vehicle_id == filters["vehicle_id"],
                        )
                    ),
                )
            )
        if filters.get("expense_category"):
            stmt = stmt.where(
                Voucher.id.in_(
                    select(VehicleExpense.voucher_id).where(
                        VehicleExpense.institution_id == tenant_id,
                        VehicleExpense.category == filters["expense_category"],
                    )
                )
            )
        if filters.get("vehicle_number"):
            term = f"%{filters['vehicle_number']}%"
            stmt = stmt.where(
                or_(
                    Voucher.id.in_(
                        select(VehicleExpense.voucher_id)
                        .join(Vehicle, Vehicle.id == VehicleExpense.vehicle_id)
                        .where(
                            VehicleExpense.institution_id == tenant_id,
                            Vehicle.vehicle_number.ilike(term),
                        )
                    ),
                    Voucher.id.in_(
                        select(FuelEntry.voucher_id)
                        .join(Vehicle, Vehicle.id == FuelEntry.vehicle_id)
                        .where(
                            FuelEntry.institution_id == tenant_id,
                            Vehicle.vehicle_number.ilike(term),
                        )
                    ),
                )
            )
        if filters.get("head_id"):
            stmt = stmt.where(
                Voucher.id.in_(
                    select(VoucherLine.voucher_id).where(
                        VoucherLine.institution_id == tenant_id,
                        VoucherLine.head_id == filters["head_id"],
                    )
                )
            )
        if filters.get("account_id"):
            stmt = stmt.where(
                Voucher.id.in_(
                    select(VoucherLine.voucher_id).where(
                        VoucherLine.institution_id == tenant_id,
                        VoucherLine.account_id == filters["account_id"],
                    )
                )
            )
        if filters.get("voucher_no"):
            stmt = stmt.where(Voucher.voucher_no.ilike(f"%{filters['voucher_no']}%"))
        if filters.get("debit_account_id"):
            stmt = stmt.where(
                Voucher.id.in_(
                    select(VoucherLine.voucher_id).where(
                        VoucherLine.institution_id == tenant_id,
                        VoucherLine.account_id == filters["debit_account_id"],
                        VoucherLine.debit > 0,
                    )
                )
            )
        if filters.get("credit_account_id"):
            stmt = stmt.where(
                Voucher.id.in_(
                    select(VoucherLine.voucher_id).where(
                        VoucherLine.institution_id == tenant_id,
                        VoucherLine.account_id == filters["credit_account_id"],
                        VoucherLine.credit > 0,
                    )
                )
            )
        if filters.get("amount_min") not in (None, ""):
            stmt = stmt.where(Voucher.total_debit >= _dec(filters["amount_min"]))
        if filters.get("amount_max") not in (None, ""):
            stmt = stmt.where(Voucher.total_debit <= _dec(filters["amount_max"]))
        if filters.get("fuel_type"):
            stmt = stmt.where(
                Voucher.id.in_(
                    select(FuelEntry.voucher_id).where(
                        FuelEntry.institution_id == tenant_id,
                        FuelEntry.fuel_type == str(filters["fuel_type"]).upper(),
                    )
                )
            )
        return stmt

    @staticmethod
    async def list_vouchers(tenant_id: str, filters: dict | None = None) -> list[dict]:
        page = await AccountsService.list_vouchers_page(
            tenant_id, {**(filters or {}), "page": 1, "page_size": 500}
        )
        return page["items"]

    @staticmethod
    async def list_vouchers_page(tenant_id: str, filters: dict | None = None) -> dict:
        from app.models import (
            Account,
            AccountHead,
            Artifact,
            Cheque,
            FuelEntry,
            User,
            Vehicle,
            VehicleExpense,
            Voucher,
            VoucherLine,
        )

        filters = filters or {}
        page = max(1, int(filters.get("page") or 1))
        page_size = min(100, max(1, int(filters.get("page_size") or 20)))
        sort_by = str(filters.get("sort_by") or "date").lower()
        sort_dir = str(filters.get("sort_dir") or "desc").lower()
        factory = get_session_factory()
        async with factory() as session:
            base = scope_select(select(Voucher), Voucher).where(
                Voucher.institution_id == tenant_id
            )
            base = AccountsService._voucher_filters(base, tenant_id, filters)
            if sort_by in ("fuel_quantity", "reading"):
                base = base.outerjoin(
                    FuelEntry,
                    (FuelEntry.voucher_id == Voucher.id)
                    & (FuelEntry.institution_id == tenant_id),
                )
            total = (
                await session.execute(
                    select(func.count()).select_from(base.order_by(None).subquery())
                )
            ).scalar_one()
            sort_column = {
                "amount": Voucher.total_debit,
                "voucher_no": Voucher.voucher_no,
                "date": Voucher.voucher_date,
                "status": Voucher.status,
                "party": Voucher.party_name,
                "fuel_quantity": FuelEntry.quantity_litres,
                "reading": FuelEntry.current_reading,
            }.get(sort_by, Voucher.voucher_date)
            order = (
                sort_column.asc() if sort_dir == "asc" else sort_column.desc()
            )
            rows = (
                await session.execute(
                    base.order_by(order, Voucher.created_at.desc())
                    .offset((page - 1) * page_size)
                    .limit(page_size)
                )
            ).scalars().all()

            ids = [row.id for row in rows]
            line_rows = []
            attachments: dict[str, int] = {}
            names: dict[str, str] = {}
            vehicles_by_voucher: dict[str, Any] = {}
            fuels_by_voucher: dict[str, Any] = {}
            if ids:
                line_rows = (
                    await session.execute(
                        select(
                            VoucherLine,
                            Account.name,
                            Account.code,
                            Account.account_type,
                            Account.bank_name,
                            AccountHead.name,
                        )
                        .join(Account, Account.id == VoucherLine.account_id)
                        .join(AccountHead, AccountHead.id == VoucherLine.head_id)
                        .where(
                            VoucherLine.institution_id == tenant_id,
                            VoucherLine.voucher_id.in_(ids),
                        )
                        .order_by(VoucherLine.voucher_id, VoucherLine.line_order)
                    )
                ).all()
                attachment_rows = (
                    await session.execute(
                        select(Artifact.entity_id, func.count())
                        .where(
                            Artifact.institution_id == tenant_id,
                            Artifact.entity_type == "voucher",
                            Artifact.entity_id.in_(ids),
                            Artifact.is_active.is_(True),
                        )
                        .group_by(Artifact.entity_id)
                    )
                ).all()
                attachments = {entity_id: count for entity_id, count in attachment_rows}
                cheque_rows = (
                    await session.execute(
                        select(Cheque)
                        .where(
                            Cheque.institution_id == tenant_id,
                            Cheque.voucher_id.in_(ids),
                        )
                        .order_by(Cheque.cheque_date.desc())
                    )
                ).scalars().all()
                cheques: dict[str, Any] = {}
                for cheque in cheque_rows:
                    cheques.setdefault(cheque.voucher_id, cheque)
                vehicle_rows = (
                    await session.execute(
                        select(VehicleExpense, Vehicle)
                        .join(Vehicle, Vehicle.id == VehicleExpense.vehicle_id)
                        .where(
                            VehicleExpense.institution_id == tenant_id,
                            VehicleExpense.voucher_id.in_(ids),
                        )
                    )
                ).all()
                vehicles_by_voucher = {
                    expense.voucher_id: (expense, linked_vehicle)
                    for expense, linked_vehicle in vehicle_rows
                }
                fuel_rows = (
                    await session.execute(
                        select(FuelEntry, Vehicle)
                        .join(Vehicle, Vehicle.id == FuelEntry.vehicle_id)
                        .where(
                            FuelEntry.institution_id == tenant_id,
                            FuelEntry.voucher_id.in_(ids),
                        )
                    )
                ).all()
                fuels_by_voucher = {
                    entry.voucher_id: (entry, linked_vehicle)
                    for entry, linked_vehicle in fuel_rows
                }
                actor_ids = {row.created_by for row in rows if row.created_by}
                if actor_ids:
                    names = {
                        user_id: name
                        for user_id, name in (
                            await session.execute(
                                scope_select(select(User.id, User.name), User).where(
                                    User.institution_id == tenant_id,
                                    User.id.in_(actor_ids),
                                )
                            )
                        ).all()
                    }

            by_voucher: dict[str, list[Any]] = {}
            for line, account_name, account_code, account_type, bank_name, head_name in line_rows:
                by_voucher.setdefault(line.voucher_id, []).append(
                    (line, account_name, account_code, account_type, bank_name, head_name)
                )

            items = []
            for row in rows:
                lines = by_voucher.get(row.id, [])
                business = next(
                    (line for line in lines if line[3] not in ("CASH", "BANK")), None
                )
                business = business or (lines[0] if lines else None)
                debit = next((line for line in lines if line[0].debit > 0), None)
                credit = next((line for line in lines if line[0].credit > 0), None)
                cash_line = next(
                    (line for line in lines if line[3] in ("CASH", "BANK")), None
                )
                cheque = cheques.get(row.id)
                is_cheque = row.payment_mode in CHEQUE_MODES
                vehicle_link = vehicles_by_voucher.get(row.id)
                vehicle_expense, vehicle_row = (
                    vehicle_link if vehicle_link is not None else (None, None)
                )
                fuel_link = fuels_by_voucher.get(row.id)
                fuel_entry, fuel_vehicle = fuel_link if fuel_link is not None else (None, None)
                items.append(
                    {
                        "id": row.id,
                        "voucher_no": row.voucher_no,
                        "voucher_date": row.voucher_date.isoformat(),
                        "voucher_type": row.voucher_type,
                        "source_domain": row.source_domain,
                        "total_debit": _money(row.total_debit),
                        "total_credit": _money(row.total_credit),
                        "status": row.status,
                        "payment_mode": row.payment_mode,
                        "party_name": row.party_name,
                        "reference_no": row.reference_no,
                        "description": row.description,
                        "vehicle_id": vehicle_row.id if vehicle_row is not None else None,
                        "vehicle_number": (
                            vehicle_row.vehicle_number if vehicle_row is not None else None
                        ),
                        "vehicle_name": (
                            vehicle_row.vehicle_name if vehicle_row is not None else None
                        ),
                        "vehicle_type": (
                            vehicle_row.vehicle_type if vehicle_row is not None else None
                        ),
                        "expense_category": (
                            vehicle_expense.category if vehicle_expense is not None else None
                        ),
                        "driver_name": (
                            vehicle_expense.driver_name
                            if vehicle_expense is not None
                            else None
                        ),
                        "vehicle_expense_id": (
                            vehicle_expense.id if vehicle_expense is not None else None
                        ),
                        "fuel_entry_id": fuel_entry.id if fuel_entry is not None else None,
                        "fuel_type": fuel_entry.fuel_type if fuel_entry is not None else None,
                        "fuel_quantity": (
                            _money(fuel_entry.quantity_litres) if fuel_entry is not None else None
                        ),
                        "fuel_reading": (
                            _money(fuel_entry.current_reading or fuel_entry.odometer_reading or 0)
                            if fuel_entry is not None
                            else None
                        ),
                        "fuel_rate": (
                            _money(fuel_entry.rate_per_litre) if fuel_entry is not None else None
                        ),
                        "fuel_status": fuel_entry.status if fuel_entry is not None else None,
                        "head_id": business[0].head_id if business else None,
                        "head_name": business[5] if business else None,
                        "account_id": business[0].account_id if business else None,
                        "account_name": business[1] if business else None,
                        "account_code": business[2] if business else None,
                        "debit_account_name": (
                            f"{debit[1]} ({debit[2]})" if debit else None
                        ),
                        "credit_account_name": (
                            f"{credit[1]} ({credit[2]})" if credit else None
                        ),
                        "bank_account_name": cash_line[1] if cash_line else None,
                        "bank_name": (
                            cheque.bank_name
                            if cheque
                            else (cash_line[4] if cash_line else None)
                        ),
                        "cheque_no": (
                            cheque.cheque_no if cheque else (row.reference_no if is_cheque else None)
                        ),
                        "cheque_date": (
                            cheque.cheque_date.isoformat() if cheque else None
                        ),
                        "remarks": row.description or row.remarks,
                        "created_by": row.created_by,
                        "created_by_name": names.get(row.created_by or ""),
                        "created_at": row.created_at.isoformat() if row.created_at else None,
                        "attachment_count": attachments.get(row.id, 0),
                    }
                )
            pages = max(1, (int(total) + page_size - 1) // page_size)
            return {
                "items": items,
                "total": int(total),
                "page": page,
                "page_size": page_size,
                "pages": pages,
            }

    @staticmethod
    async def list_vouchers_all(tenant_id: str, filters: dict | None = None) -> list[dict]:
        """Collect every filtered voucher for exports and client-side grouping."""
        filters = dict(filters or {})
        filters.pop("page", None)
        rows: list[dict] = []
        for page in range(1, 201):
            result = await AccountsService.list_vouchers_page(
                tenant_id, {**filters, "page": page, "page_size": 100}
            )
            rows.extend(result["items"])
            if page >= result["pages"]:
                break
        return rows

    @staticmethod
    async def _institution_row(tenant_id: str) -> Any:
        from app.models import Institution

        factory = get_session_factory()
        async with factory() as session:
            return (
                await session.execute(
                    select(Institution).where(Institution.id == tenant_id)
                )
            ).scalar_one_or_none()

    @staticmethod
    async def export_vouchers(
        tenant_id: str, filters: dict | None, format: str
    ) -> bytes:
        from app.modules.accounts.exports import (
            export_vouchers_excel,
            export_vouchers_pdf,
        )

        clean_filters = {
            key: value
            for key, value in (filters or {}).items()
            if value not in (None, "", 0) and key not in {"page", "page_size", "sort_by", "sort_dir"}
        }
        rows = await AccountsService.list_vouchers_all(tenant_id, filters)
        institution = await AccountsService._institution_row(tenant_id)
        if format == "excel":
            return export_vouchers_excel(rows, institution, clean_filters)
        if format == "pdf":
            return export_vouchers_pdf(rows, institution, clean_filters)
        raise AccountsError("INVALID_EXPORT_FORMAT")

    @staticmethod
    async def voucher_pdf(tenant_id: str, voucher_id: str) -> bytes:
        from app.modules.accounts.exports import amount_in_words, voucher_pdf

        detail = await AccountsService.get_voucher(tenant_id, voucher_id)
        detail["amount_in_words"] = amount_in_words(detail["total_debit"])
        institution = await AccountsService._institution_row(tenant_id)
        return voucher_pdf(detail, institution)

    @staticmethod
    async def get_voucher(tenant_id: str, voucher_id: str) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            return await AccountsService._voucher_detail(session, tenant_id, voucher_id)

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
        from app.models import Account, FuelEntry, LedgerEntry, VehicleExpense, Voucher, VoucherLine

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
            linked_expense = (
                await session.execute(
                    select(VehicleExpense).where(
                        VehicleExpense.institution_id == tenant_id,
                        VehicleExpense.voucher_id == row.id,
                    )
                )
            ).scalar_one_or_none()
            if linked_expense is not None:
                linked_expense.status = "POSTED"
            linked_fuel = (
                await session.execute(
                    select(FuelEntry).where(
                        FuelEntry.institution_id == tenant_id,
                        FuelEntry.voucher_id == row.id,
                    )
                )
            ).scalar_one_or_none()
            if linked_fuel is not None:
                linked_fuel.status = "POSTED"
            await session.commit()
            _audit(session, tenant_id, "voucher", row.id, "posted", actor_id,
                   after={"status": "POSTED"})
            await session.commit()
        return {"id": row.id, "status": "POSTED"}

    @staticmethod
    async def cancel_voucher(tenant_id: str, actor_id: str, voucher_id: str, reason: str | None) -> dict:
        from app.models import Cheque, FuelEntry, LedgerEntry, Voucher, VehicleExpense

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
            linked_expense = (
                await session.execute(
                    select(VehicleExpense).where(
                        VehicleExpense.institution_id == tenant_id,
                        VehicleExpense.voucher_id == row.id,
                    )
                )
            ).scalar_one_or_none()
            if linked_expense is not None:
                linked_expense.status = "CANCELLED"
            linked_fuel = (
                await session.execute(
                    select(FuelEntry).where(
                        FuelEntry.institution_id == tenant_id,
                        FuelEntry.voucher_id == row.id,
                    )
                )
            ).scalar_one_or_none()
            if linked_fuel is not None:
                linked_fuel.status = "CANCELLED"
                linked_fuel.cancellation_reason = reason
                linked_fuel.updated_by = actor_id
                linked_fuel.updated_at = _now()
            cheques = (
                (
                    await session.execute(
                        select(Cheque).where(
                            Cheque.institution_id == tenant_id,
                            Cheque.voucher_id == row.id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            for cheque in cheques:
                if cheque.status != "CANCELLED":
                    session.add(
                        _cheque_event(
                            tenant_id,
                            cheque.id,
                            cheque.status,
                            "CANCELLED",
                            actor_id,
                            reason,
                        )
                    )
                    cheque.status = "CANCELLED"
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
            month_start = today.replace(day=1)
            month_end = (
                date(today.year + 1, 1, 1)
                if today.month == 12
                else date(today.year, today.month + 1, 1)
            )
            settings = await AccountsService._accounts_settings_row(session, tenant_id)
            fy_start, fy_end = _fy_bounds(
                int(settings.financial_year_start_month or 4) if settings else 4, today
            )
            vehicle_filters = {
                "date_from": filters.get("date_from"),
                "date_to": filters.get("date_to"),
            }
            vehicle_summary = await AccountsService._vehicle_expense_totals(
                session, tenant_id, vehicle_filters
            )
            vehicle_month = await AccountsService._vehicle_expense_totals(
                session,
                tenant_id,
                {
                    "date_from": month_start.isoformat(),
                    "date_to": (month_end - timedelta(days=1)).isoformat(),
                },
            )
            vehicle_fy = await AccountsService._vehicle_expense_totals(
                session,
                tenant_id,
                {"date_from": fy_start.isoformat(), "date_to": fy_end.isoformat()},
            )
            from app.models import Vehicle

            vehicle_conditions = AccountsService._vehicle_expense_conditions(
                tenant_id, vehicle_filters
            )
            vehicle_by_vehicle_rows = (
                await session.execute(
                    select(
                        Vehicle.id,
                        Vehicle.vehicle_number,
                        Vehicle.vehicle_name,
                        Vehicle.vehicle_type,
                        func.count(),
                        func.coalesce(func.sum(VehicleExpense.amount), 0),
                    )
                    .select_from(VehicleExpense)
                    .join(Voucher, Voucher.id == VehicleExpense.voucher_id)
                    .join(Vehicle, Vehicle.id == VehicleExpense.vehicle_id)
                    .where(
                        VehicleExpense.institution_id == tenant_id,
                        Voucher.institution_id == tenant_id,
                        *vehicle_conditions,
                    )
                    .group_by(
                        Vehicle.id, Vehicle.vehicle_number, Vehicle.vehicle_name, Vehicle.vehicle_type
                    )
                    .order_by(func.sum(VehicleExpense.amount).desc())
                    .limit(20)
                )
            ).all()
            vehicle_expenses = {
                "total": vehicle_summary["total"],
                "count": vehicle_summary["count"],
                "current_month": vehicle_month["total"],
                "current_month_count": vehicle_month["count"],
                "current_fy": vehicle_fy["total"],
                "current_fy_count": vehicle_fy["count"],
                "cash_total": vehicle_summary["cash_total"],
                "bank_total": vehicle_summary["bank_total"],
                "financial_year_start": fy_start.isoformat(),
                "financial_year_end": fy_end.isoformat(),
                "by_vehicle": [
                    {
                        "vehicle_id": vehicle_id,
                        "vehicle_number": number,
                        "vehicle_name": name,
                        "vehicle_type": vehicle_type,
                        "count": int(count or 0),
                        "total": _money(Decimal(str(total or 0))),
                    }
                    for vehicle_id, number, name, vehicle_type, count, total in vehicle_by_vehicle_rows
                ],
            }
            (
                total_payments,
                total_receipts,
                total_vouchers,
                pending_approvals,
                today_transactions,
                monthly_transactions,
            ) = (
                await session.execute(
                    select(
                        func.coalesce(
                            func.sum(
                                case(
                                    (
                                        (Voucher.voucher_type == "PAYMENT")
                                        & (Voucher.status == "POSTED"),
                                        Voucher.total_debit,
                                    ),
                                    else_=0,
                                )
                            ),
                            0,
                        ),
                        func.coalesce(
                            func.sum(
                                case(
                                    (
                                        (Voucher.voucher_type == "RECEIPT")
                                        & (Voucher.status == "POSTED"),
                                        Voucher.total_debit,
                                    ),
                                    else_=0,
                                )
                            ),
                            0,
                        ),
                        func.count(),
                        func.coalesce(
                            func.sum(
                                case(
                                    (Voucher.status == "PENDING_APPROVAL", 1), else_=0
                                )
                            ),
                            0,
                        ),
                        func.coalesce(
                            func.sum(
                                case(
                                    (
                                        (Voucher.voucher_date == today)
                                        & (Voucher.status != "CANCELLED"),
                                        1,
                                    ),
                                    else_=0,
                                )
                            ),
                            0,
                        ),
                        func.coalesce(
                            func.sum(
                                case(
                                    (
                                        (Voucher.voucher_date >= month_start)
                                        & (Voucher.voucher_date < month_end)
                                        & (Voucher.status != "CANCELLED"),
                                        1,
                                    ),
                                    else_=0,
                                )
                            ),
                            0,
                        ),
                    ).where(
                        Voucher.institution_id == tenant_id,
                        Voucher.status != "CANCELLED",
                    )
                )
            ).one()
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
                "total_payments": _money(Decimal(str(total_payments or 0))),
                "total_receipts": _money(Decimal(str(total_receipts or 0))),
                "total_vouchers": int(total_vouchers or 0),
                "pending_approvals": int(pending_approvals or 0),
                "today_transactions": int(today_transactions or 0),
                "monthly_transactions": int(monthly_transactions or 0),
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
                "vehicle_expenses": vehicle_expenses,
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
                 "vehicle_type": v.vehicle_type, "fuel_type": v.fuel_type,
                 "driver_name": v.driver_name, "is_active": v.is_active}
                for v in rows
            ]

    @staticmethod
    async def create_vehicle(tenant_id: str, data: dict) -> dict:
        from app.models import Vehicle

        vehicle_number = str(data.get("vehicle_number") or "").strip()
        vehicle_name = str(data.get("vehicle_name") or "").strip()
        if not vehicle_number or len(vehicle_number) > 40:
            raise AccountsError("INVALID_VEHICLE_NUMBER")
        if not vehicle_name or len(vehicle_name) > 150:
            raise AccountsError("INVALID_VEHICLE_NAME")
        vehicle_type = str(data.get("vehicle_type") or "").strip() or None
        if vehicle_type and len(vehicle_type) > 40:
            raise AccountsError("INVALID_VEHICLE_TYPE")
        driver_name = str(data.get("driver_name") or "").strip() or None
        if driver_name and len(driver_name) > 150:
            raise AccountsError("INVALID_DRIVER_NAME")
        fuel_type = str(data.get("fuel_type") or "").strip().upper() or None
        if fuel_type and fuel_type not in FUEL_TYPES:
            raise AccountsError("INVALID_FUEL_TYPE")
        factory = get_session_factory()
        async with factory() as session:
            row = Vehicle(
                id=_id(), institution_id=tenant_id, vehicle_number=vehicle_number,
                vehicle_name=vehicle_name, vehicle_type=vehicle_type,
                fuel_type=fuel_type, driver_name=driver_name,
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                raise AccountsError("DUPLICATE_VEHICLE") from exc
        return {
            "id": row.id,
            "vehicle_number": row.vehicle_number,
            "vehicle_type": row.vehicle_type,
        }

    @staticmethod
    def _vehicle_expense_conditions(tenant_id: str, filters: dict) -> list[Any]:
        from app.models import VehicleExpense, Voucher

        conditions: list[Any] = [
            VehicleExpense.institution_id == tenant_id,
            Voucher.institution_id == tenant_id,
            Voucher.status != "CANCELLED",
        ]
        if filters.get("date_from"):
            conditions.append(Voucher.voucher_date >= _date(filters["date_from"]))
        if filters.get("date_to"):
            conditions.append(Voucher.voucher_date <= _date(filters["date_to"]))
        if filters.get("vehicle_id"):
            conditions.append(VehicleExpense.vehicle_id == filters["vehicle_id"])
        if filters.get("category"):
            conditions.append(VehicleExpense.category == str(filters["category"]).upper())
        return conditions

    @staticmethod
    async def _vehicle_expense_totals(
        session: Any, tenant_id: str, filters: dict
    ) -> dict:
        from app.models import VehicleExpense, Voucher

        conditions = AccountsService._vehicle_expense_conditions(tenant_id, filters)
        total, count, cash_total = (
            await session.execute(
                select(
                    func.coalesce(func.sum(VehicleExpense.amount), 0),
                    func.count(),
                    func.coalesce(
                        func.sum(
                            case(
                                (VehicleExpense.payment_mode == "CASH", VehicleExpense.amount),
                                else_=0,
                            )
                        ),
                        0,
                    ),
                )
                .join(Voucher, Voucher.id == VehicleExpense.voucher_id)
                .where(*conditions)
            )
        ).one()
        total_dec = Decimal(str(total or 0))
        cash_dec = Decimal(str(cash_total or 0))
        return {
            "total": _money(total_dec),
            "count": int(count or 0),
            "cash_total": _money(cash_dec),
            "bank_total": _money(total_dec - cash_dec),
        }

    @staticmethod
    async def vehicle_expense_config(tenant_id: str) -> dict:
        from app.models import Account, AccountHead, Vehicle, VehicleExpense, Voucher

        factory = get_session_factory()
        async with factory() as session:
            settings = await AccountsService._accounts_settings_row(session, tenant_id)
            modes = (
                list(settings.payment_modes)
                if settings is not None and settings.payment_modes
                else list(DEFAULT_PAYMENT_MODES)
            )
            today = date.today()
            month_start = today.replace(day=1)
            fy_start, _fy_end = _fy_bounds(
                int(settings.financial_year_start_month or 4) if settings else 4, today
            )
            vehicles = (
                await session.execute(
                    select(Vehicle).where(
                        Vehicle.institution_id == tenant_id, Vehicle.is_active.is_(True)
                    ).order_by(Vehicle.vehicle_number)
                )
            ).scalars().all()
            totals_rows = (
                await session.execute(
                    select(
                        VehicleExpense.vehicle_id,
                        func.coalesce(func.sum(VehicleExpense.amount), 0),
                        func.coalesce(
                            func.sum(
                                case(
                                    (
                                        Voucher.voucher_date >= month_start,
                                        VehicleExpense.amount,
                                    ),
                                    else_=0,
                                )
                            ),
                            0,
                        ),
                        func.coalesce(
                            func.sum(
                                case(
                                    (Voucher.voucher_date >= fy_start, VehicleExpense.amount),
                                    else_=0,
                                )
                            ),
                            0,
                        ),
                        func.max(Voucher.voucher_date),
                        func.count(),
                    )
                    .join(Voucher, Voucher.id == VehicleExpense.voucher_id)
                    .where(
                        VehicleExpense.institution_id == tenant_id,
                        Voucher.status != "CANCELLED",
                    )
                    .group_by(VehicleExpense.vehicle_id)
                )
            ).all()
            totals = {
                vehicle_id: {
                    "total": _money(Decimal(str(total or 0))),
                    "month_total": _money(Decimal(str(month_total or 0))),
                    "year_total": _money(Decimal(str(year_total or 0))),
                    "last_expense_date": last_date.isoformat() if last_date else None,
                    "voucher_count": int(count or 0),
                }
                for vehicle_id, total, month_total, year_total, last_date, count in totals_rows
            }

            head_codes = [
                code for codes in VEHICLE_CATEGORY_CODES.values() for code in codes
            ]
            head_rows = (
                await session.execute(
                    select(AccountHead, Account)
                    .outerjoin(
                        Account,
                        (Account.head_id == AccountHead.id)
                        & (Account.institution_id == tenant_id)
                        & (Account.is_active.is_(True)),
                    )
                    .where(
                        AccountHead.institution_id == tenant_id,
                        AccountHead.code.in_(head_codes),
                        AccountHead.is_active.is_(True),
                    )
                )
            ).all()
            by_head_code: dict[str, tuple[Any, Any]] = {}
            for head_row, account_row in head_rows:
                by_head_code.setdefault(head_row.code, (head_row, account_row))
            categories = []
            for category in VEHICLE_EXPENSE_CATEGORIES:
                head_code, account_code = VEHICLE_CATEGORY_CODES.get(category, ("", ""))
                head_row, account_row = by_head_code.get(head_code, (None, None))
                categories.append(
                    {
                        "value": category,
                        "label": (
                            head_row.name
                            if head_row is not None
                            else VEHICLE_CATEGORY_LABELS.get(category, category.title())
                        ),
                        "head_id": head_row.id if head_row is not None else None,
                        "head_code": head_row.code if head_row is not None else head_code,
                        "account_id": account_row.id if account_row is not None else None,
                        "account_code": (
                            account_row.code if account_row is not None else account_code
                        ),
                    }
                )

            expense_account_rows = (
                await session.execute(
                    select(Account, AccountHead)
                    .join(AccountHead, AccountHead.id == Account.head_id)
                    .where(
                        Account.institution_id == tenant_id,
                        Account.is_active.is_(True),
                        AccountHead.institution_id == tenant_id,
                        AccountHead.is_active.is_(True),
                        AccountHead.category == "EXPENSE",
                    )
                    .order_by(AccountHead.name, Account.name)
                )
            ).all()
            expense_accounts = [
                {
                    "id": account.id,
                    "name": account.name,
                    "code": account.code,
                    "head_id": head.id,
                    "head_name": head.name,
                    "head_code": head.code,
                }
                for account, head in expense_account_rows
            ]
        return {
            "vehicles": [
                {
                    "id": vehicle.id,
                    "vehicle_number": vehicle.vehicle_number,
                    "vehicle_name": vehicle.vehicle_name,
                    "vehicle_type": vehicle.vehicle_type,
                    "driver_name": vehicle.driver_name,
                    "is_active": vehicle.is_active,
                    "totals": totals.get(
                        vehicle.id,
                        {
                            "total": 0.0,
                            "month_total": 0.0,
                            "year_total": 0.0,
                            "last_expense_date": None,
                            "voucher_count": 0,
                        },
                    ),
                }
                for vehicle in vehicles
            ],
            "categories": categories,
            "expense_accounts": expense_accounts,
            "payment_modes": modes,
            "default_cash_account_id": (
                settings.default_cash_account_id if settings is not None else None
            ),
            "default_bank_account_id": (
                settings.default_bank_account_id if settings is not None else None
            ),
            "allow_past_dates": bool(settings.allow_past_dates) if settings else True,
            "past_date_limit_days": (
                int(settings.past_date_limit_days or 0) if settings else 365
            ),
            "financial_year_start": fy_start.isoformat(),
        }

    @staticmethod
    async def vehicle_expense_report(tenant_id: str, filters: dict | None = None) -> dict:
        from app.models import Vehicle, VehicleExpense, Voucher

        filters = filters or {}
        factory = get_session_factory()
        async with factory() as session:
            settings = await AccountsService._accounts_settings_row(session, tenant_id)
            today = date.today()
            month_start = today.replace(day=1)
            month_end = (
                date(today.year + 1, 1, 1)
                if today.month == 12
                else date(today.year, today.month + 1, 1)
            )
            fy_start, fy_end = _fy_bounds(
                int(settings.financial_year_start_month or 4) if settings else 4, today
            )
            summary = await AccountsService._vehicle_expense_totals(
                session, tenant_id, filters
            )
            month_summary = await AccountsService._vehicle_expense_totals(
                session,
                tenant_id,
                {
                    **filters,
                    "date_from": month_start.isoformat(),
                    "date_to": (month_end - timedelta(days=1)).isoformat(),
                    "vehicle_id": filters.get("vehicle_id"),
                },
            )
            fy_summary = await AccountsService._vehicle_expense_totals(
                session,
                tenant_id,
                {
                    **filters,
                    "date_from": fy_start.isoformat(),
                    "date_to": fy_end.isoformat(),
                    "vehicle_id": filters.get("vehicle_id"),
                },
            )
            conditions = AccountsService._vehicle_expense_conditions(tenant_id, filters)
            by_vehicle_rows = (
                await session.execute(
                    select(
                        Vehicle.id,
                        Vehicle.vehicle_number,
                        Vehicle.vehicle_name,
                        Vehicle.vehicle_type,
                        func.count(),
                        func.coalesce(func.sum(VehicleExpense.amount), 0),
                    )
                    .select_from(VehicleExpense)
                    .join(Voucher, Voucher.id == VehicleExpense.voucher_id)
                    .join(Vehicle, Vehicle.id == VehicleExpense.vehicle_id)
                    .where(
                        VehicleExpense.institution_id == tenant_id,
                        Voucher.institution_id == tenant_id,
                        *conditions,
                    )
                    .group_by(
                        Vehicle.id, Vehicle.vehicle_number, Vehicle.vehicle_name, Vehicle.vehicle_type
                    )
                    .order_by(func.sum(VehicleExpense.amount).desc())
                )
            ).all()
            by_category_rows = (
                await session.execute(
                    select(
                        VehicleExpense.category,
                        func.count(),
                        func.coalesce(func.sum(VehicleExpense.amount), 0),
                    )
                    .join(Voucher, Voucher.id == VehicleExpense.voucher_id)
                    .where(
                        VehicleExpense.institution_id == tenant_id,
                        Voucher.institution_id == tenant_id,
                        *conditions,
                    )
                    .group_by(VehicleExpense.category)
                    .order_by(func.sum(VehicleExpense.amount).desc())
                )
            ).all()
            by_mode_rows = (
                await session.execute(
                    select(
                        VehicleExpense.payment_mode,
                        func.count(),
                        func.coalesce(func.sum(VehicleExpense.amount), 0),
                    )
                    .join(Voucher, Voucher.id == VehicleExpense.voucher_id)
                    .where(
                        VehicleExpense.institution_id == tenant_id,
                        Voucher.institution_id == tenant_id,
                        *conditions,
                    )
                    .group_by(VehicleExpense.payment_mode)
                )
            ).all()
            monthly_rows = (
                await session.execute(
                    select(
                        _date_period(Voucher.voucher_date, 7),
                        func.coalesce(func.sum(VehicleExpense.amount), 0),
                    )
                    .select_from(VehicleExpense)
                    .join(Voucher, Voucher.id == VehicleExpense.voucher_id)
                    .where(
                        VehicleExpense.institution_id == tenant_id,
                        Voucher.institution_id == tenant_id,
                        *conditions,
                    )
                    .group_by(_date_period(Voucher.voucher_date, 7))
                    .order_by(_date_period(Voucher.voucher_date, 7))
                )
            ).all()
            yearly_rows = (
                await session.execute(
                    select(
                        _date_period(Voucher.voucher_date, 4),
                        func.coalesce(func.sum(VehicleExpense.amount), 0),
                    )
                    .select_from(VehicleExpense)
                    .join(Voucher, Voucher.id == VehicleExpense.voucher_id)
                    .where(
                        VehicleExpense.institution_id == tenant_id,
                        Voucher.institution_id == tenant_id,
                        *conditions,
                    )
                    .group_by(_date_period(Voucher.voucher_date, 4))
                    .order_by(_date_period(Voucher.voucher_date, 4))
                )
            ).all()
            recent_rows = (
                await session.execute(
                    select(VehicleExpense, Vehicle)
                    .join(Voucher, Voucher.id == VehicleExpense.voucher_id)
                    .join(Vehicle, Vehicle.id == VehicleExpense.vehicle_id)
                    .where(
                        VehicleExpense.institution_id == tenant_id,
                        Voucher.institution_id == tenant_id,
                        *conditions,
                    )
                    .order_by(Voucher.voucher_date.desc(), Voucher.created_at.desc())
                    .limit(20)
                )
            ).all()
        return {
            "filters": filters,
            "summary": {
                **summary,
                "current_month": month_summary["total"],
                "current_month_count": month_summary["count"],
                "current_fy": fy_summary["total"],
                "current_fy_count": fy_summary["count"],
                "financial_year_start": fy_start.isoformat(),
                "financial_year_end": fy_end.isoformat(),
            },
            "by_vehicle": [
                {
                    "vehicle_id": vehicle_id,
                    "vehicle_number": number,
                    "vehicle_name": name,
                    "vehicle_type": vehicle_type,
                    "count": int(count or 0),
                    "total": _money(Decimal(str(total or 0))),
                }
                for vehicle_id, number, name, vehicle_type, count, total in by_vehicle_rows
            ],
            "by_category": [
                {
                    "category": category,
                    "label": VEHICLE_CATEGORY_LABELS.get(
                        category, category.replace("_", " ").title()
                    ),
                    "count": int(count or 0),
                    "total": _money(Decimal(str(total or 0))),
                }
                for category, count, total in by_category_rows
            ],
            "by_payment_mode": [
                {
                    "payment_mode": mode,
                    "count": int(count or 0),
                    "total": _money(Decimal(str(total or 0))),
                }
                for mode, count, total in by_mode_rows
            ],
            "monthly": [
                {"period": period, "total": _money(Decimal(str(total or 0)))}
                for period, total in monthly_rows
            ],
            "yearly": [
                {"period": period, "total": _money(Decimal(str(total or 0)))}
                for period, total in yearly_rows
            ],
            "recent": [
                {
                    "id": expense.id,
                    "voucher_id": expense.voucher_id,
                    "date": expense.expense_date.isoformat(),
                    "vehicle_id": expense.vehicle_id,
                    "vehicle_number": vehicle.vehicle_number,
                    "vehicle_name": vehicle.vehicle_name,
                    "category": expense.category,
                    "amount": _money(expense.amount),
                    "payment_mode": expense.payment_mode,
                    "status": expense.status,
                }
                for expense, vehicle in recent_rows
            ],
        }

    @staticmethod
    async def vehicle_expense_export(
        tenant_id: str, filters: dict | None, format: str
    ) -> bytes:
        from app.modules.accounts.exports import (
            export_vehicle_expenses_excel,
            export_vehicle_expenses_pdf,
        )

        clean_filters = {
            key: value
            for key, value in (filters or {}).items()
            if value not in (None, "", 0)
            and key not in {"page", "page_size", "sort_by", "sort_dir"}
        }
        rows = await AccountsService.list_vouchers_all(
            tenant_id, {**(filters or {}), "source_domain": VEHICLE_EXPENSE_SOURCE}
        )
        institution = await AccountsService._institution_row(tenant_id)
        if format == "excel":
            return export_vehicle_expenses_excel(rows, institution, clean_filters)
        if format == "pdf":
            return export_vehicle_expenses_pdf(rows, institution, clean_filters)
        raise AccountsError("INVALID_EXPORT_FORMAT")

    @staticmethod
    async def vehicle_expense_voucher_excel(tenant_id: str, voucher_id: str) -> bytes:
        from app.modules.accounts.exports import export_vehicle_expenses_excel

        row = await AccountsService.get_voucher(tenant_id, voucher_id)
        if row.get("vehicle") is None:
            raise AccountsError("VEHICLE_EXPENSE_NOT_FOUND")
        item = await AccountsService._voucher_list_item(tenant_id, voucher_id)
        institution = await AccountsService._institution_row(tenant_id)
        return export_vehicle_expenses_excel(
            [item], institution, {"Voucher": row.get("voucher_no")}
        )

    @staticmethod
    async def _voucher_list_item(tenant_id: str, voucher_id: str) -> dict:
        page = await AccountsService.list_vouchers_page(
            tenant_id, {"voucher_id": voucher_id, "page": 1, "page_size": 1}
        )
        if not page["items"]:
            raise AccountsError("VOUCHER_NOT_FOUND")
        return page["items"][0]

    # ── fuel entry: config, reports and exports ──────────────────────────────
    @staticmethod
    async def fuel_entry_config(tenant_id: str) -> dict:
        from app.models import Account, AccountHead, FuelEntry, Vehicle, Voucher

        factory = get_session_factory()
        async with factory() as session:
            settings = await AccountsService._accounts_settings_row(session, tenant_id)
            configured_modes = (
                list(settings.payment_modes)
                if settings is not None and settings.payment_modes
                else list(DEFAULT_PAYMENT_MODES)
            )
            modes = list(dict.fromkeys([*configured_modes, *FUEL_PAYMENT_MODES]))
            today = date.today()
            month_start = today.replace(day=1)
            fy_start, _fy_end = _fy_bounds(
                int(settings.financial_year_start_month or 4) if settings else 4, today
            )
            vehicles = (
                await session.execute(
                    select(Vehicle).where(
                        Vehicle.institution_id == tenant_id, Vehicle.is_active.is_(True)
                    ).order_by(Vehicle.vehicle_number)
                )
            ).scalars().all()
            fuel_rows = (
                await session.execute(
                    select(
                        FuelEntry.vehicle_id,
                        func.coalesce(func.sum(FuelEntry.total_amount), 0),
                        func.coalesce(func.sum(FuelEntry.quantity_litres), 0),
                        func.coalesce(
                            func.sum(
                                case(
                                    (Voucher.voucher_date >= month_start, FuelEntry.total_amount),
                                    else_=0,
                                )
                            ),
                            0,
                        ),
                        func.coalesce(
                            func.sum(
                                case(
                                    (Voucher.voucher_date >= fy_start, FuelEntry.total_amount),
                                    else_=0,
                                )
                            ),
                            0,
                        ),
                        func.max(FuelEntry.current_reading),
                        func.max(Voucher.voucher_date),
                        func.count(),
                    )
                    .join(Voucher, Voucher.id == FuelEntry.voucher_id)
                    .where(
                        FuelEntry.institution_id == tenant_id,
                        Voucher.institution_id == tenant_id,
                        Voucher.status != "CANCELLED",
                    )
                    .group_by(FuelEntry.vehicle_id)
                )
            ).all()
            totals = {
                vehicle_id: {
                    "total": _money(Decimal(str(total or 0))),
                    "quantity": _money(Decimal(str(quantity or 0))),
                    "month_total": _money(Decimal(str(month_total or 0))),
                    "year_total": _money(Decimal(str(year_total or 0))),
                    "last_reading": _money(Decimal(str(last_reading or 0))),
                    "last_fuel_date": last_date.isoformat() if last_date else None,
                    "voucher_count": int(count or 0),
                }
                for vehicle_id, total, quantity, month_total, year_total, last_reading, last_date, count in fuel_rows
            }
            head_rows = (
                await session.execute(
                    select(AccountHead)
                    .where(
                        AccountHead.institution_id == tenant_id,
                        AccountHead.is_active.is_(True),
                    )
                    .order_by(AccountHead.category, AccountHead.name)
                )
            ).scalars().all()
            heads = [
                {
                    "id": head.id,
                    "name": head.name,
                    "code": head.code,
                    "category": head.category,
                }
                for head in head_rows
            ]
            account_rows = (
                await session.execute(
                    select(Account, AccountHead)
                    .join(AccountHead, AccountHead.id == Account.head_id)
                    .where(
                        Account.institution_id == tenant_id,
                        Account.is_active.is_(True),
                        AccountHead.institution_id == tenant_id,
                        AccountHead.is_active.is_(True),
                    )
                    .order_by(AccountHead.name, Account.name)
                )
            ).all()
            accounts = [
                {
                    "id": account.id,
                    "name": account.name,
                    "code": account.code,
                    "head_id": head.id,
                    "head_name": head.name,
                    "head_code": head.code,
                    "account_type": account.account_type,
                    "bank_name": account.bank_name,
                    "category": head.category,
                }
                for account, head in account_rows
            ]
        return {
            "vehicles": [
                {
                    "id": vehicle.id,
                    "vehicle_number": vehicle.vehicle_number,
                    "vehicle_name": vehicle.vehicle_name,
                    "vehicle_type": vehicle.vehicle_type,
                    "fuel_type": vehicle.fuel_type,
                    "driver_name": vehicle.driver_name,
                    "totals": totals.get(
                        vehicle.id,
                        {
                            "total": 0.0,
                            "quantity": 0.0,
                            "month_total": 0.0,
                            "year_total": 0.0,
                            "last_reading": 0.0,
                            "last_fuel_date": None,
                            "voucher_count": 0,
                        },
                    ),
                }
                for vehicle in vehicles
            ],
            "heads": heads,
            "accounts": accounts,
            "payment_modes": list(FUEL_PAYMENT_MODES),
            "fuel_types": list(FUEL_TYPES),
            "default_cash_account_id": (
                settings.default_cash_account_id if settings is not None else None
            ),
            "default_bank_account_id": (
                settings.default_bank_account_id if settings is not None else None
            ),
            "allow_past_dates": bool(settings.allow_past_dates) if settings else True,
            "past_date_limit_days": (
                int(settings.past_date_limit_days or 0) if settings else 365
            ),
            "financial_year_start": fy_start.isoformat(),
            "next_voucher_number": "PAYMENT",
        }

    @staticmethod
    def _fuel_conditions(tenant_id: str, filters: dict) -> list[Any]:
        from app.models import FuelEntry, Voucher

        conditions = [
            FuelEntry.institution_id == tenant_id,
            Voucher.institution_id == tenant_id,
            Voucher.status != "CANCELLED",
        ]
        if filters.get("date_from"):
            conditions.append(Voucher.voucher_date >= _date(filters["date_from"]))
        if filters.get("date_to"):
            conditions.append(Voucher.voucher_date <= _date(filters["date_to"]))
        if filters.get("vehicle_id"):
            conditions.append(FuelEntry.vehicle_id == filters["vehicle_id"])
        if filters.get("payment_mode"):
            conditions.append(FuelEntry.payment_mode == filters["payment_mode"])
        if filters.get("fuel_type"):
            conditions.append(FuelEntry.fuel_type == str(filters["fuel_type"]).upper())
        return conditions

    @staticmethod
    async def fuel_entry_summary(tenant_id: str, filters: dict | None = None) -> dict:
        """Filtered totals for the Manage Fuel summary cards."""
        from app.models import FuelEntry, Voucher

        factory = get_session_factory()
        async with factory() as session:
            voucher_ids = AccountsService._voucher_filters(
                select(Voucher.id).where(
                    Voucher.institution_id == tenant_id,
                    Voucher.source_domain == FUEL_ENTRY_SOURCE,
                ),
                tenant_id,
                filters or {},
            ).subquery()
            count = (
                await session.execute(select(func.count()).select_from(voucher_ids))
            ).scalar_one()
            amount, quantity = (
                await session.execute(
                    select(
                        func.coalesce(func.sum(FuelEntry.total_amount), 0),
                        func.coalesce(func.sum(FuelEntry.quantity_litres), 0),
                    ).where(
                        FuelEntry.institution_id == tenant_id,
                        FuelEntry.voucher_id.in_(select(voucher_ids.c.id)),
                    )
                )
            ).one()
        amount_dec = Decimal(str(amount or 0))
        quantity_dec = Decimal(str(quantity or 0))
        return {
            "count": int(count or 0),
            "total_amount": _money(amount_dec),
            "total_quantity": _money(quantity_dec),
            "avg_cost_per_litre": (
                _money(amount_dec / quantity_dec) if quantity_dec > 0 else 0.0
            ),
            "filters": filters or {},
        }

    @staticmethod
    async def fuel_entry_report(tenant_id: str, filters: dict | None = None) -> dict:
        from app.models import (
            Account,
            AccountHead,
            FuelEntry,
            LedgerEntry,
            Vehicle,
            Voucher,
        )

        filters = filters or {}
        factory = get_session_factory()
        async with factory() as session:
            settings = await AccountsService._accounts_settings_row(session, tenant_id)
            today = date.today()
            month_start = today.replace(day=1)
            fy_start, fy_end = _fy_bounds(
                int(settings.financial_year_start_month or 4) if settings else 4, today
            )
            conditions = AccountsService._fuel_conditions(tenant_id, filters)
            totals_row = (
                await session.execute(
                    select(
                        func.coalesce(func.sum(FuelEntry.total_amount), 0),
                        func.coalesce(func.sum(FuelEntry.quantity_litres), 0),
                        func.count(),
                    )
                    .join(Voucher, Voucher.id == FuelEntry.voucher_id)
                    .where(*conditions)
                )
            ).one()
            total = Decimal(str(totals_row[0] or 0))
            quantity = Decimal(str(totals_row[1] or 0))

            async def _period_sum(expression: Any) -> Any:
                return (
                    await session.execute(
                        select(
                            expression,
                            func.coalesce(func.sum(FuelEntry.quantity_litres), 0),
                            func.coalesce(func.sum(FuelEntry.total_amount), 0),
                            func.count(),
                        )
                        .join(Voucher, Voucher.id == FuelEntry.voucher_id)
                        .where(*conditions)
                        .group_by(expression)
                        .order_by(expression)
                    )
                ).all()

            daily_rows = await _period_sum(_date_period(Voucher.voucher_date, 10))
            monthly_rows = await _period_sum(_date_period(Voucher.voucher_date, 7))
            by_vehicle_rows = (
                await session.execute(
                    select(
                        Vehicle.id,
                        Vehicle.vehicle_number,
                        Vehicle.vehicle_name,
                        Vehicle.vehicle_type,
                        func.coalesce(func.sum(FuelEntry.quantity_litres), 0),
                        func.coalesce(func.sum(FuelEntry.total_amount), 0),
                        func.count(),
                    )
                    .join(Voucher, Voucher.id == FuelEntry.voucher_id)
                    .join(Vehicle, Vehicle.id == FuelEntry.vehicle_id)
                    .where(
                        FuelEntry.institution_id == tenant_id,
                        Voucher.institution_id == tenant_id,
                        *conditions,
                    )
                    .group_by(
                        Vehicle.id,
                        Vehicle.vehicle_number,
                        Vehicle.vehicle_name,
                        Vehicle.vehicle_type,
                    )
                    .order_by(func.sum(FuelEntry.total_amount).desc())
                )
            ).all()
            by_mode_rows = (
                await session.execute(
                    select(
                        FuelEntry.payment_mode,
                        func.count(),
                        func.coalesce(func.sum(FuelEntry.total_amount), 0),
                    )
                    .join(Voucher, Voucher.id == FuelEntry.voucher_id)
                    .where(
                        FuelEntry.institution_id == tenant_id,
                        Voucher.institution_id == tenant_id,
                        *conditions,
                    )
                    .group_by(FuelEntry.payment_mode)
                    .order_by(func.sum(FuelEntry.total_amount).desc())
                )
            ).all()
            ledger_rows = (
                await session.execute(
                    select(
                        LedgerEntry,
                        Account.name,
                        Account.code,
                        AccountHead.name,
                        Voucher.voucher_no,
                    )
                    .join(Account, Account.id == LedgerEntry.account_id)
                    .join(AccountHead, AccountHead.id == LedgerEntry.head_id)
                    .join(Voucher, Voucher.id == LedgerEntry.voucher_id)
                    .where(
                        LedgerEntry.institution_id == tenant_id,
                        Account.institution_id == tenant_id,
                        AccountHead.institution_id == tenant_id,
                        Voucher.institution_id == tenant_id,
                        Voucher.source_domain == FUEL_ENTRY_SOURCE,
                    )
                    .order_by(LedgerEntry.entry_date.desc(), LedgerEntry.posted_at.desc())
                    .limit(500)
                )
            ).all()
            recent_rows = (
                await session.execute(
                    select(FuelEntry, Vehicle)
                    .join(Voucher, Voucher.id == FuelEntry.voucher_id)
                    .join(Vehicle, Vehicle.id == FuelEntry.vehicle_id)
                    .where(
                        FuelEntry.institution_id == tenant_id,
                        Voucher.institution_id == tenant_id,
                        *conditions,
                    )
                    .order_by(Voucher.voucher_date.desc(), Voucher.created_at.desc())
                    .limit(20)
                )
            ).all()

        def _avg(amount: Decimal, litres: Decimal) -> float:
            return _money(amount / litres) if litres > 0 else 0.0

        return {
            "filters": filters,
            "summary": {
                "total": _money(total),
                "total_quantity": _money(quantity),
                "count": int(totals_row[2] or 0),
                "avg_cost_per_litre": _avg(total, quantity),
                "financial_year_start": fy_start.isoformat(),
                "financial_year_end": fy_end.isoformat(),
            },
            "daily": [
                {
                    "date": period,
                    "quantity": _money(Decimal(str(litres or 0))),
                    "total": _money(Decimal(str(amount or 0))),
                    "count": int(count or 0),
                }
                for period, litres, amount, count in daily_rows
            ],
            "monthly": [
                {
                    "period": period,
                    "quantity": _money(Decimal(str(litres or 0))),
                    "total": _money(Decimal(str(amount or 0))),
                    "count": int(count or 0),
                }
                for period, litres, amount, count in monthly_rows
            ],
            "by_vehicle": [
                {
                    "vehicle_id": vehicle_id,
                    "vehicle_number": number,
                    "vehicle_name": name,
                    "vehicle_type": vehicle_type,
                    "quantity": _money(Decimal(str(litres or 0))),
                    "total": _money(Decimal(str(amount or 0))),
                    "count": int(count or 0),
                    "avg_cost_per_litre": _avg(Decimal(str(amount or 0)), Decimal(str(litres or 0))),
                }
                for vehicle_id, number, name, vehicle_type, litres, amount, count in by_vehicle_rows
            ],
            "by_payment_mode": [
                {
                    "payment_mode": mode,
                    "count": int(count or 0),
                    "total": _money(Decimal(str(amount or 0))),
                }
                for mode, count, amount in by_mode_rows
            ],
            "ledger": [
                {
                    "id": entry.id,
                    "date": entry.entry_date.isoformat(),
                    "voucher_no": voucher_no,
                    "account": f"{account_name} ({account_code})",
                    "head": head_name,
                    "debit": _money(entry.debit),
                    "credit": _money(entry.credit),
                    "narration": entry.narration,
                }
                for entry, account_name, account_code, head_name, voucher_no in ledger_rows
            ],
            "recent": [
                {
                    "id": entry.id,
                    "voucher_id": entry.voucher_id,
                    "date": entry.entry_date.isoformat(),
                    "vehicle_id": entry.vehicle_id,
                    "vehicle_number": vehicle.vehicle_number,
                    "vehicle_name": vehicle.vehicle_name,
                    "fuel_type": entry.fuel_type,
                    "quantity": _money(entry.quantity_litres),
                    "amount": _money(entry.total_amount),
                    "reading": _money(entry.current_reading or entry.odometer_reading or 0),
                    "payment_mode": entry.payment_mode,
                    "status": entry.status,
                }
                for entry, vehicle in recent_rows
            ],
        }

    @staticmethod
    async def fuel_entry_export(
        tenant_id: str, filters: dict | None, format: str
    ) -> bytes:
        from app.modules.accounts.exports import export_fuel_entries_excel, export_fuel_entries_pdf

        clean_filters = {
            key: value
            for key, value in (filters or {}).items()
            if value not in (None, "", 0)
            and key not in {"page", "page_size", "sort_by", "sort_dir"}
        }
        rows = await AccountsService.list_vouchers_all(
            tenant_id, {**(filters or {}), "source_domain": FUEL_ENTRY_SOURCE}
        )
        institution = await AccountsService._institution_row(tenant_id)
        if format == "excel":
            return export_fuel_entries_excel(rows, institution, clean_filters)
        if format == "pdf":
            return export_fuel_entries_pdf(rows, institution, clean_filters)
        raise AccountsError("INVALID_EXPORT_FORMAT")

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
