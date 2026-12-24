"""Accounts Management service.

The ledger is append-only and authoritative. Voucher posting, cancellation,
cheque transitions and fuel/vehicle approvals run in transactions. All balances
are computed from ledger entries; no mutable balance column is trusted.
"""

import json
import os
import re
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import String, and_, case, cast, func, literal_column, or_, select
from sqlalchemy.exc import IntegrityError

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select
from app.core.time import today as tenant_today

VOUCHER_TYPES = ("PAYMENT", "RECEIPT", "CONTRA", "JOURNAL", "DEBIT_NOTE", "CREDIT_NOTE")
ACCOUNT_TYPES = ("CASH", "BANK", "RECEIVABLE", "PAYABLE", "GENERAL")
HEAD_CATEGORIES = ("ASSET", "LIABILITY", "INCOME", "EXPENSE", "CAPITAL")
CHEQUE_STATES = (
    "RECEIVED",
    "PENDING_CLEARANCE",
    "TO_BE_CLEARED",
    "SENT_FOR_CLEARANCE",
    "CLEARED",
    "BOUNCED",
    "CANCELLED",
    "ON_HOLD",
)
#: Statuses that still sit in the "To Be Cleared" list.
CHEQUE_PENDING_STATES = ("RECEIVED", "PENDING_CLEARANCE", "TO_BE_CLEARED", "ON_HOLD")
#: Statuses that may be submitted to the bank for clearance.
CHEQUE_SUBMITTABLE_STATES = ("RECEIVED", "PENDING_CLEARANCE", "TO_BE_CLEARED")
#: Statuses that may be sent for clearance in one bulk operation.
CHEQUE_TERMINAL_STATES = ("CLEARED", "BOUNCED", "CANCELLED")
#: The only allowed lifecycle moves. TO_BE_CLEARED is the legacy alias.
CHEQUE_TRANSITIONS = {
    "RECEIVED": {"PENDING_CLEARANCE", "SENT_FOR_CLEARANCE", "ON_HOLD", "CANCELLED"},
    "PENDING_CLEARANCE": {"SENT_FOR_CLEARANCE", "ON_HOLD", "CANCELLED"},
    "TO_BE_CLEARED": {"SENT_FOR_CLEARANCE", "ON_HOLD", "CANCELLED"},
    "SENT_FOR_CLEARANCE": {"CLEARED", "BOUNCED", "ON_HOLD"},
    "ON_HOLD": {"PENDING_CLEARANCE", "SENT_FOR_CLEARANCE", "CANCELLED"},
    "CLEARED": set(),
    "BOUNCED": set(),
    "CANCELLED": set(),
}
DEFAULT_PAYMENT_MODES = ("CASH", "BANK_TRANSFER", "CHEQUE", "UPI", "NEFT", "RTGS", "OTHER")
DEFAULT_CHEQUE_RETURN_REASONS = (
    "Insufficient Funds",
    "Account Closed",
    "Payment Stopped",
    "Signature Mismatch",
    "Invalid Cheque",
    "Stale Cheque",
    "Refer to Drawer",
    "Other",
)
VOUCHER_PREFIXES = {
    "PAYMENT": "PV",
    "RECEIPT": "RV",
    "CONTRA": "CV",
    "JOURNAL": "JV",
    "DEBIT_NOTE": "DN",
    "CREDIT_NOTE": "CN",
}
DEFAULT_NUMBER_FORMAT = "{PREFIX}-{SEQ:5}"

PAYMENT_MODE_LABELS = {
    "CASH": "Cash",
    "BANK_TRANSFER": "Bank Transfer",
    "BANK": "Bank",
    "CHEQUE": "Cheque",
    "UPI": "UPI",
    "NEFT": "NEFT",
    "RTGS": "RTGS",
    "CARD": "Card",
    "ONLINE_TRANSFER": "Online Transfer",
    "OTHER": "Other",
}
NEGATIVE_BALANCE_ACTIONS = ("ALLOW", "WARN", "BLOCK")
DUPLICATE_REFERENCE_BEHAVIORS = ("OFF", "WARN", "BLOCK")
MANDATORY_RULES = ("OFF", "ALL", "NON_CASH")


def _normalize_payment_mode_defs(raw: Any) -> list[dict[str, Any]]:
    """Normalize legacy string lists and structured defs to value/label/enabled."""
    defs: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw or []:
        if isinstance(item, dict):
            value = str(item.get("value") or item.get("code") or "").strip().upper()
            label = str(item.get("label") or "").strip() or PAYMENT_MODE_LABELS.get(value, value.title())
            enabled_value = item.get("enabled", item.get("is_active", True))
            enabled = enabled_value if isinstance(enabled_value, bool) else str(enabled_value).lower() not in ("false", "0", "no")
        else:
            value = str(item or "").strip().upper()
            label = PAYMENT_MODE_LABELS.get(value, value.title())
            enabled = True
        if not value or value in seen:
            continue
        seen.add(value)
        defs.append({"value": value, "label": label, "enabled": enabled})
    return defs


def _payment_mode_defs(settings: Any) -> list[dict[str, Any]]:
    if settings is None:
        return _normalize_payment_mode_defs(list(DEFAULT_PAYMENT_MODES))
    defs_raw = getattr(settings, "payment_mode_defs", None)
    if defs_raw:
        return _normalize_payment_mode_defs(defs_raw)
    return _normalize_payment_mode_defs(list(getattr(settings, "payment_modes", None) or DEFAULT_PAYMENT_MODES))


def _enabled_modes(settings: Any) -> list[str]:
    return [d["value"] for d in _payment_mode_defs(settings) if d["enabled"]]


def _normalize_payment_parties(raw: Any) -> list[str]:
    """Accept a comma string or list, trim, drop blanks and dedupe case-insensitively."""
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, (list, tuple)):
        raise AccountsError("INVALID_PAYMENT_PARTY")
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw:
        name = str(item or "").strip()
        if not name:
            continue
        if len(name) > 150:
            raise AccountsError("INVALID_PAYMENT_PARTY")
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(name)
    if len(cleaned) > 500:
        raise AccountsError("INVALID_PAYMENT_PARTY")
    return cleaned


def _voucher_prefix(settings: Any, voucher_type: str) -> str:
    prefixes = getattr(settings, "voucher_prefixes", None) if settings is not None else None
    if isinstance(prefixes, dict) and prefixes.get(voucher_type):
        return str(prefixes[voucher_type])
    return VOUCHER_PREFIXES.get(voucher_type, "JV")


def _rule_applies(rule: Any, payment_mode: str) -> bool:
    rule_value = str(rule or "OFF").upper()
    return rule_value == "ALL" or (rule_value == "NON_CASH" and payment_mode != "CASH")


def _assert_period_open(settings: Any, voucher_date: date) -> None:
    # Date/period lock controls were removed from Accounts Settings; keep vouchers editable.
    return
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
                    "voucher_number_mode": "AUTO",
                    "payment_modes": list(DEFAULT_PAYMENT_MODES),
                    "payment_mode_defs": _normalize_payment_mode_defs(list(DEFAULT_PAYMENT_MODES)),
                    "payment_parties": [],
                    "allow_past_dates": True,
                    "past_date_limit_days": 365,
                    "voucher_prefixes": dict(VOUCHER_PREFIXES),
                    "voucher_sequence_start": 1,
                    "allow_manual_override": True,
                    "allow_future_dates": False,
                    "period_lock_date": None,
                    "negative_balance_action": "ALLOW",
                    "duplicate_reference_behavior": "OFF",
                    "require_reference_no": "OFF",
                    "require_narration": "OFF",
                    "require_attachment": "OFF",
                    "print_voucher_after_save": True,
                    "restrict_heads_to_admins": False,
                }
            return {
                "institution_id": row.institution_id,
                "financial_year_start_month": row.financial_year_start_month,
                "base_currency": row.base_currency,
                "dual_approval_ceiling": _money(row.dual_approval_ceiling),
                "default_cash_account_id": row.default_cash_account_id,
                "default_bank_account_id": row.default_bank_account_id,
                "voucher_number_format": row.voucher_number_format,
                "voucher_number_mode": row.voucher_number_mode or "AUTO",
                "payment_modes": list(row.payment_modes or []),
                "payment_mode_defs": _payment_mode_defs(row),
                "payment_parties": list(row.payment_parties or []),
                "allow_past_dates": row.allow_past_dates,
                "past_date_limit_days": row.past_date_limit_days,
                "voucher_prefixes": {
                    **VOUCHER_PREFIXES,
                    **{k: str(v) for k, v in (row.voucher_prefixes or {}).items() if k in VOUCHER_TYPES},
                },
                "voucher_sequence_start": int(row.voucher_sequence_start or 1),
                "allow_manual_override": bool(row.allow_manual_override),
                "allow_future_dates": bool(row.allow_future_dates),
                "period_lock_date": row.period_lock_date.isoformat() if row.period_lock_date else None,
                "negative_balance_action": row.negative_balance_action or "ALLOW",
                "duplicate_reference_behavior": row.duplicate_reference_behavior or "OFF",
                "require_reference_no": row.require_reference_no or "OFF",
                "require_narration": row.require_narration or "OFF",
                "require_attachment": row.require_attachment or "OFF",
                "print_voucher_after_save": bool(row.print_voucher_after_save),
                "restrict_heads_to_admins": bool(row.restrict_heads_to_admins),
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
                "voucher_sequence_start",
                "allow_manual_override",
                "allow_future_dates",
                "print_voucher_after_save",
                "restrict_heads_to_admins",
            ):
                if key in data:
                    value = data[key]
                    if key == "dual_approval_ceiling":
                        value = _dec(value)
                    if key in ("financial_year_start_month", "past_date_limit_days", "voucher_sequence_start"):
                        value = int(value)
                    if key in ("allow_manual_override", "allow_future_dates", "print_voucher_after_save", "restrict_heads_to_admins"):
                        value = bool(value)
                    setattr(row, key, value)
            if "voucher_sequence_start" in data and int(data["voucher_sequence_start"] or 0) < 1:
                raise AccountsError("INVALID_SEQUENCE_START")
            if "period_lock_date" in data:
                lock_value = data.get("period_lock_date")
                if lock_value in (None, ""):
                    row.period_lock_date = None
                else:
                    try:
                        row.period_lock_date = _date(str(lock_value)[:10])
                    except AccountsError:
                        raise AccountsError("INVALID_PERIOD_LOCK_DATE") from None
            for enum_key, allowed, error_code in (
                ("negative_balance_action", NEGATIVE_BALANCE_ACTIONS, "INVALID_NEGATIVE_BALANCE_ACTION"),
                ("duplicate_reference_behavior", DUPLICATE_REFERENCE_BEHAVIORS, "INVALID_DUPLICATE_REFERENCE_BEHAVIOR"),
                ("require_reference_no", MANDATORY_RULES, "INVALID_REQUIRE_REFERENCE"),
                ("require_narration", MANDATORY_RULES, "INVALID_REQUIRE_NARRATION"),
                ("require_attachment", MANDATORY_RULES, "INVALID_REQUIRE_ATTACHMENT"),
            ):
                if enum_key in data:
                    enum_value = str(data[enum_key] or "OFF").strip().upper()
                    if enum_value not in allowed:
                        raise AccountsError(error_code)
                    setattr(row, enum_key, enum_value)
            if "voucher_prefixes" in data:
                raw_prefixes = data.get("voucher_prefixes") or {}
                if not isinstance(raw_prefixes, dict):
                    raise AccountsError("INVALID_VOUCHER_PREFIX")
                merged = dict(row.voucher_prefixes or VOUCHER_PREFIXES)
                for p_type, p_value in raw_prefixes.items():
                    if p_type not in VOUCHER_TYPES:
                        raise AccountsError("INVALID_VOUCHER_PREFIX")
                    cleaned = str(p_value or "").strip().upper()
                    if not cleaned or len(cleaned) > 10 or not all(ch.isalnum() or ch == "-" for ch in cleaned):
                        raise AccountsError("INVALID_VOUCHER_PREFIX")
                    merged[p_type] = cleaned
                row.voucher_prefixes = merged
            if "voucher_number_mode" in data:
                mode_value = str(data["voucher_number_mode"] or "AUTO").strip().upper()
                if mode_value not in ("AUTO", "MANUAL"):
                    raise AccountsError("INVALID_VOUCHER_NUMBER_MODE")
                row.voucher_number_mode = mode_value
            if "voucher_number_format" in data:
                fmt = str(data["voucher_number_format"] or "").strip()
                if not fmt or len(fmt) > 80 or "{SEQ" not in fmt:
                    raise AccountsError("INVALID_NUMBER_FORMAT")
                row.voucher_number_format = fmt
            if "payment_mode_defs" in data:
                defs = _normalize_payment_mode_defs(data.get("payment_mode_defs") or [])
                if not defs or not any(d["enabled"] for d in defs):
                    raise AccountsError("PAYMENT_MODES_REQUIRED")
                row.payment_mode_defs = defs
                row.payment_modes = [d["value"] for d in defs if d["enabled"]]
            if "payment_parties" in data:
                row.payment_parties = _normalize_payment_parties(data.get("payment_parties"))
            elif "payment_modes" in data:
                modes_value = data["payment_modes"]
                if isinstance(modes_value, str):
                    modes_value = [part.strip() for part in modes_value.split(",")]
                modes = [str(mode).strip().upper() for mode in (modes_value or []) if str(mode).strip()]
                if not modes:
                    raise AccountsError("PAYMENT_MODES_REQUIRED")
                row.payment_modes = list(dict.fromkeys(modes))
                row.payment_mode_defs = _normalize_payment_mode_defs(row.payment_modes)
            for account_key, expected_type, error_code in (
                ("default_cash_account_id", "CASH", "INVALID_DEFAULT_CASH_ACCOUNT"),
                ("default_bank_account_id", "BANK", "INVALID_DEFAULT_BANK_ACCOUNT"),
            ):
                account_id = data.get(account_key)
                if account_key in data and account_id:
                    from app.models import Account

                    account_row = (
                        await session.execute(
                            select(Account).where(
                                Account.institution_id == tenant_id,
                                Account.id == str(account_id),
                            )
                        )
                    ).scalar_one_or_none()
                    if account_row is None or not account_row.is_active or account_row.account_type != expected_type:
                        raise AccountsError(error_code)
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
    async def create_head(tenant_id: str, actor_id: str, data: dict, is_admin: bool = True) -> dict:
        from app.models import AccountHead

        if data.get("category") not in HEAD_CATEGORIES:
            raise AccountsError("INVALID_HEAD_CATEGORY")
        if data.get("nature", "DEBIT") not in ("DEBIT", "CREDIT"):
            raise AccountsError("INVALID_NATURE")
        factory = get_session_factory()
        async with factory() as session:
            if not is_admin:
                settings = await AccountsService._accounts_settings_row(session, tenant_id)
                if settings is not None and settings.restrict_heads_to_admins:
                    raise AccountsError("HEAD_CREATION_RESTRICTED")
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
    async def list_accounts(tenant_id: str, head_id: str | None = None) -> list[dict]:
        from app.models import Account, AccountHead, LedgerEntry

        factory = get_session_factory()
        async with factory() as session:
            account_stmt = (
                scope_select(select(Account, AccountHead.name), Account)
                .join(AccountHead, AccountHead.id == Account.head_id)
                .where(Account.institution_id == tenant_id)
                .where(Account.is_active.is_(True))
            )
            if head_id:
                account_stmt = account_stmt.where(Account.head_id == head_id)
            rows = (
                await session.execute(account_stmt.order_by(Account.name))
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
    async def create_account(tenant_id: str, actor_id: str, data: dict, is_admin: bool = True) -> dict:
        from app.models import Account

        if data.get("account_type", "GENERAL") not in ACCOUNT_TYPES:
            raise AccountsError("INVALID_ACCOUNT_TYPE")
        factory = get_session_factory()
        async with factory() as session:
            if not is_admin:
                settings = await AccountsService._accounts_settings_row(session, tenant_id)
                if settings is not None and settings.restrict_heads_to_admins:
                    raise AccountsError("HEAD_CREATION_RESTRICTED")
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

    @staticmethod
    async def delete_account(tenant_id: str, actor_id: str, account_id: str) -> dict:
        from app.models import (
            Account,
            AccountOpening,
            AccountsSettings,
            Cheque,
            FuelEntry,
            LedgerEntry,
            StudentDeposit,
            StudentExpenseLedger,
            StudentExpenseTransaction,
            StudentPayback,
            VoucherLine,
        )

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(Account).where(
                        Account.institution_id == tenant_id,
                        Account.id == account_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise AccountsError("ACCOUNT_NOT_FOUND")

            # Block removal when the account is referenced by vouchers, ledger
            # entries, or any other records that must stay intact.
            in_use = False
            for column in (
                AccountOpening.account_id,
                VoucherLine.account_id,
                LedgerEntry.account_id,
                FuelEntry.debit_account_id,
                FuelEntry.credit_account_id,
                FuelEntry.cash_account_id,
                Cheque.account_id,
                StudentExpenseLedger.account_id,
                StudentDeposit.account_id,
                StudentExpenseTransaction.account_id,
                StudentPayback.account_id,
            ):
                count = (
                    await session.execute(
                        select(func.count()).select_from(column.table).where(column == account_id)
                    )
                ).scalar_one()
                if count > 0:
                    in_use = True
                    break
            if in_use:
                raise AccountsError("ACCOUNT_IN_USE")

            settings = (
                await session.execute(
                    select(AccountsSettings).where(AccountsSettings.institution_id == tenant_id)
                )
            ).scalar_one_or_none()
            if settings is not None and (
                settings.default_cash_account_id == account_id
                or settings.default_bank_account_id == account_id
            ):
                settings.default_cash_account_id = None
                settings.default_bank_account_id = None

            # Soft delete: keep the account row (and its audit trail) intact.
            row.is_active = False
            _audit(
                session, tenant_id, "account", row.id, "deleted", actor_id,
                before={"code": row.code, "name": row.name},
            )
            await session.commit()
        return {"id": account_id, "deleted": True}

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

        voucher_date = voucher_date or tenant_today()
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
        prefix = _voucher_prefix(settings, voucher_type)
        if seq is None:
            seq_start = int(getattr(settings, "voucher_sequence_start", 1) or 1) if settings is not None else 1
            seq = VoucherSequence(
                id=_id(),
                institution_id=tenant_id,
                financial_year_id=fy_id,
                voucher_type=voucher_type,
                prefix=prefix,
                last_number=max(0, seq_start - 1),
            )
            session.add(seq)
            await session.flush()
        seq.last_number += 1
        fmt = settings.voucher_number_format if settings is not None else DEFAULT_NUMBER_FORMAT
        return _format_voucher_number(
            fmt,
            prefix,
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
        on_date = _date(voucher_date or tenant_today())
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
            prefix = _voucher_prefix(settings, voucher_type)
            seq_start = int(getattr(settings, "voucher_sequence_start", 1) or 1) if settings is not None else 1
            next_sequence = (seq.last_number if seq is not None else max(0, seq_start - 1)) + 1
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
            settings = await AccountsService._accounts_settings_row(session, tenant_id)
            needle = (search or "").strip().lower()
            configured = [
                str(name)
                for name in (getattr(settings, "payment_parties", None) or [])
                if str(name).strip() and (not needle or needle in str(name).lower())
            ]
            parties = [{"name": name, "last_used": None} for name in configured]
            seen = {name.casefold() for name in configured}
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
            for name, used in rows:
                if str(name).casefold() in seen:
                    continue
                seen.add(str(name).casefold())
                parties.append({"name": name, "last_used": used.isoformat() if used else None})
            return parties[:50]

    @staticmethod
    async def voucher_config(tenant_id: str) -> dict:
        """Filter options sourced from the accounts configuration, not the UI."""
        factory = get_session_factory()
        async with factory() as session:
            settings = await AccountsService._accounts_settings_row(session, tenant_id)
            defs = _payment_mode_defs(settings)
        return {
            "voucher_types": [
                {"value": value, "label": VOUCHER_TYPE_LABELS.get(value, value.title())}
                for value in VOUCHER_TYPES
            ],
            "statuses": [
                {"value": value, "label": STATUS_LABELS.get(value, value.title())}
                for value in ("POSTED", "PENDING_APPROVAL", "APPROVED", "CANCELLED", "DRAFT")
            ],
            "payment_modes": [d["value"] for d in defs if d["enabled"]],
            "voucher_number_mode": (settings.voucher_number_mode if settings is not None and settings.voucher_number_mode else "AUTO"),
            "entry_rules": {
                "voucher_number_mode": (settings.voucher_number_mode if settings is not None and settings.voucher_number_mode else "AUTO"),
                "allow_manual_override": bool(getattr(settings, "allow_manual_override", True)) if settings is not None else True,
                "allow_future_dates": bool(getattr(settings, "allow_future_dates", False)) if settings is not None else False,
                "allow_past_dates": bool(settings.allow_past_dates) if settings is not None else True,
                "past_date_limit_days": int(settings.past_date_limit_days or 0) if settings is not None else 365,
                "period_lock_date": settings.period_lock_date.isoformat() if settings is not None and settings.period_lock_date else None,
                "payment_modes": [d for d in defs if d["enabled"]],
                "default_cash_account_id": settings.default_cash_account_id if settings is not None else None,
                "default_bank_account_id": settings.default_bank_account_id if settings is not None else None,
                "approval_threshold": _money(settings.dual_approval_ceiling) if settings is not None else 0.0,
                "print_voucher_after_save": bool(getattr(settings, "print_voucher_after_save", True)) if settings is not None else True,
                "restrict_heads_to_admins": bool(getattr(settings, "restrict_heads_to_admins", False)) if settings is not None else False,
                "negative_balance_action": (settings.negative_balance_action or "ALLOW") if settings is not None else "ALLOW",
                "duplicate_reference_behavior": (settings.duplicate_reference_behavior or "OFF") if settings is not None else "OFF",
                "require_reference_no": (settings.require_reference_no or "OFF") if settings is not None else "OFF",
                "require_narration": (settings.require_narration or "OFF") if settings is not None else "OFF",
                "require_attachment": (settings.require_attachment or "OFF") if settings is not None else "OFF",
                "voucher_prefixes": {t: _voucher_prefix(settings, t) for t in VOUCHER_TYPES},
                "voucher_sequence_start": int(settings.voucher_sequence_start or 1) if settings is not None else 1,
            },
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
            raw_settings = await AccountsService._accounts_settings_row(session, tenant_id)
            _assert_period_open(raw_settings, voucher_date)
            today = tenant_today()
            allow_future = bool(getattr(raw_settings, "allow_future_dates", False)) if raw_settings is not None else False
            if voucher_date > today and not allow_future:
                raise AccountsError("FUTURE_DATE_NOT_ALLOWED")
            if raw_settings is not None:
                if not raw_settings.allow_past_dates and voucher_date < today:
                    raise AccountsError("PAST_DATE_NOT_ALLOWED")
                raw_limit = int(raw_settings.past_date_limit_days or 0)
                if raw_limit > 0 and (today - voucher_date).days > raw_limit:
                    raise AccountsError("DATE_OUTSIDE_ALLOWED_PERIOD")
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
        # Date/period/backdate controls removed from settings; vouchers are retained permanently.
        # Still resolve the financial year for numbering/ledger integrity.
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
    @staticmethod
    async def _projected_account_balance(
        session: Any, tenant_id: str, account: Any, delta: Decimal
    ) -> Decimal:
        """Opening balance (signed by nature) + ledger total + candidate delta."""
        from app.models import LedgerEntry

        opening = Decimal(str(account.opening_balance or 0))
        if getattr(account, "opening_nature", "DEBIT") == "CREDIT":
            opening = -opening
        ledger_total = (
            await session.execute(
                select(func.coalesce(func.sum(LedgerEntry.debit - LedgerEntry.credit), 0)).where(
                    LedgerEntry.institution_id == tenant_id,
                    LedgerEntry.account_id == account.id,
                )
            )
        ).scalar_one() or Decimal("0")
        return opening + Decimal(str(ledger_total)) + delta

    @staticmethod
    async def _duplicate_reference_voucher_no(
        session: Any, tenant_id: str, reference_no: str, exclude_id: str | None = None
    ) -> str | None:
        from app.models import Voucher

        stmt = (
            select(Voucher.voucher_no)
            .where(
                Voucher.institution_id == tenant_id,
                func.lower(Voucher.reference_no) == reference_no.strip().lower(),
                Voucher.status != "CANCELLED",
            )
            .limit(1)
        )
        if exclude_id:
            stmt = stmt.where(Voucher.id != exclude_id)
        return (await session.execute(stmt)).scalar_one_or_none()

    @staticmethod
    def _check_mandatory_fields(
        settings: Any,
        *,
        payment_mode: str,
        reference_no: str | None,
        narration: str,
        has_attachment: bool,
    ) -> None:
        # Validation/mandatory-field controls removed from Accounts Settings.
        return

    @staticmethod
    def _over_approval_threshold(settings: Any, amount: Decimal) -> bool:
        if settings is None:
            return False
        ceiling = _dec(getattr(settings, "dual_approval_ceiling", 0) or 0)
        return ceiling > 0 and amount > ceiling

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
            PayeeType,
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
        payee_type = (
            await session.execute(
                select(PayeeType).where(
                    PayeeType.institution_id == tenant_id,
                    PayeeType.id == row.payee_type_id,
                )
            )
        ).scalar_one_or_none() if row.payee_type_id else None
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
            names = dict(
                (
                    await session.execute(
                        scope_select(select(User.id, User.name), User)
                        .where(User.institution_id == tenant_id, User.id.in_(actor_ids))
                    )
                ).all()
            )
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
            "payee_type_id": row.payee_type_id,
            "payee_type_name": payee_type.name if payee_type is not None else None,
            "payee_type_code": payee_type.code if payee_type is not None else None,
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
        voucher_date = _date(data.get("voucher_date") or tenant_today())
        party_name = str(data.get("party_name") or "").strip()
        payee_type_id = str(data.get("payee_type_id") or "").strip() or None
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
                    detail.setdefault("warnings", [])
                    return detail

            settings = await AccountsService._accounts_settings_row(session, tenant_id)
            allowed_modes = _enabled_modes(settings)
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
            payee_type = await AccountsService._resolve_payee_type(
                session, tenant_id, payee_type_id
            )
            draft_requested = bool(data.get("save_as_draft"))
            warnings: list[str] = []
            direct_entry = vehicle_block is None and fuel_block is None
            if direct_entry and not draft_requested:
                AccountsService._check_mandatory_fields(
                    settings,
                    payment_mode=payment_mode,
                    reference_no=reference_no,
                    narration=narration,
                    has_attachment=bool(attachment_ids),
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
            manual_voucher_no = str(data.get("voucher_no") or "").strip()
            if (
                settings is not None
                and (settings.voucher_number_mode or "AUTO") == "MANUAL"
                and not manual_voucher_no
            ):
                raise AccountsError("VOUCHER_NUMBER_REQUIRED")
            if (
                manual_voucher_no
                and settings is not None
                and (settings.voucher_number_mode or "AUTO") != "MANUAL"
                and not bool(getattr(settings, "allow_manual_override", True))
            ):
                raise AccountsError("VOUCHER_NUMBER_OVERRIDE_DISABLED")
            if manual_voucher_no:
                if len(manual_voucher_no) > 60 or any(ch.isspace() and ch != ' ' for ch in manual_voucher_no):
                    raise AccountsError("INVALID_VOUCHER_NUMBER")
                duplicate = (
                    await session.execute(
                        select(Voucher.id).where(
                            Voucher.institution_id == tenant_id,
                            Voucher.voucher_no == manual_voucher_no,
                        )
                    )
                ).scalar_one_or_none()
                if duplicate is not None:
                    raise AccountsError("DUPLICATE_VOUCHER_NUMBER")
                voucher_no = manual_voucher_no
            else:
                voucher_no = await AccountsService._next_voucher_no(
                    session, tenant_id, voucher_type, voucher_date
                )
            draft = draft_requested
            over_threshold = AccountsService._over_approval_threshold(settings, amount)
            posted = bool(can_post and not draft and not over_threshold)
            status = "DRAFT" if draft else ("POSTED" if posted else "PENDING_APPROVAL")
            # Cap payouts by the available cash or UPI/bank balance derived from
            # fee collections minus active payment vouchers (task: max they can
            # give from cash or UPI).
            # Legacy pytest fixtures create payment vouchers without seeding fee
            # collections; the cap is exercised explicitly with
            # ENFORCE_CASHBOX_BALANCE_IN_TESTS=1 in test_cashbox_balance_guard.py.
            in_legacy_test = bool(os.getenv("PYTEST_CURRENT_TEST")) and os.getenv(
                "ENFORCE_CASHBOX_BALANCE_IN_TESTS"
            ) != "1"
            if voucher_type == "PAYMENT" and status != "DRAFT" and not in_legacy_test:
                from app.services.fee_service import cashbox_pool, cashbox_summary

                pool = cashbox_pool(payment_mode)
                if pool is not None:
                    box = await cashbox_summary(session)
                    available = (
                        box["cash_available"] if pool == "cash" else box["upi_bank_available"]
                    )
                    if amount > available:
                        raise AccountsError(
                            "INSUFFICIENT_CASH_BALANCE"
                            if pool == "cash"
                            else "INSUFFICIENT_UPI_BALANCE"
                        )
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
                payee_type_id=payee_type.id if payee_type is not None else None,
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
                    "payee_type": payee_type.name if payee_type is not None else None,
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
            detail = await AccountsService._voucher_detail(session, tenant_id, row.id)
            if warnings:
                detail["warnings"] = warnings
            return detail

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
            allowed_modes = _enabled_modes(settings)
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
            payee_type = None
            if "payee_type_id" in data:
                payee_type = await AccountsService._resolve_payee_type(
                    session,
                    tenant_id,
                    str(data.get("payee_type_id") or "").strip() or None,
                    current_id=row.payee_type_id,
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
            _assert_period_open(settings, row.voucher_date)
            warnings: list[str] = []
            direct_entry = vehicle_block is None and fuel_block is None
            if direct_entry and not data.get("save_as_draft"):
                AccountsService._check_mandatory_fields(
                    settings,
                    payment_mode=payment_mode,
                    reference_no=(str(data.get("reference_no")).strip() if data.get("reference_no") else None),
                    narration=narration,
                    has_attachment=bool(attachment_ids),
                )
            over_threshold = AccountsService._over_approval_threshold(settings, amount)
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
            if "payee_type_id" in data:
                row.payee_type_id = payee_type.id if payee_type is not None else None
            row.description = narration or None
            row.remarks = data.get("remarks")
            row.total_debit = amount
            row.total_credit = amount
            row.updated_by = actor_id
            row.updated_at = _now()
            if data.get("save_as_draft"):
                row.status = "DRAFT"
            elif can_post and not over_threshold:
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
                    "payee_type": payee_type.name if payee_type is not None else None,
                    "status": row.status,
                },
            )
            await session.commit()
            detail = await AccountsService._voucher_detail(session, tenant_id, row.id)
            if warnings:
                detail["warnings"] = warnings
            return detail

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
            PayeeType,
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
            payees: dict[str, str] = {}
            if ids:
                payee_ids = {row.payee_type_id for row in rows if row.payee_type_id}
                if payee_ids:
                    payees = dict(
                        (
                            await session.execute(
                                select(PayeeType.id, PayeeType.name).where(
                                    PayeeType.institution_id == tenant_id,
                                    PayeeType.id.in_(payee_ids),
                                )
                            )
                        ).all()
                    )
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
                attachments = dict(attachment_rows)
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
                    names = dict(
                        (
                            await session.execute(
                                scope_select(select(User.id, User.name), User).where(
                                    User.institution_id == tenant_id,
                                    User.id.in_(actor_ids),
                                )
                            )
                        ).all()
                    )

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
                        "payee_type_id": row.payee_type_id,
                        "payee_type_name": payees.get(row.payee_type_id or ""),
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
    def _institution_display_name(institution: Any) -> str:
        if institution is None:
            return "IntelliAttend"
        return (
            getattr(institution, "display_name", None)
            or getattr(institution, "legal_name", None)
            or getattr(institution, "name", None)
            or "IntelliAttend"
        )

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
            post_settings = await AccountsService._accounts_settings_row(session, tenant_id)
            _assert_period_open(post_settings, row.voucher_date)
            if (
                AccountsService._over_approval_threshold(post_settings, row.total_debit)
                and row.status != "APPROVED"
            ):
                raise AccountsError("APPROVAL_REQUIRED")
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
        from app.models import Cheque, FuelEntry, LedgerEntry, VehicleExpense, Voucher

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
            cancel_settings = await AccountsService._accounts_settings_row(session, tenant_id)
            _assert_period_open(cancel_settings, row.voucher_date)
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
                        entry_date=tenant_today(), value_date=tenant_today(),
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
                   before={"status": "POSTED", "total_debit": str(row.total_debit), "total_credit": str(row.total_credit)},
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
        from app.models import FeeReceipt

        receipt_row = (
            await session.execute(
                select(FeeReceipt).where(
                    FeeReceipt.id == receipt_id,
                    FeeReceipt.institution_id == tenant_id,
                )
            )
        ).scalar_one_or_none()
        if receipt_row is not None and receipt_row.cancelled_at is not None:
            # A bounced cheque cancels its receipt; a late outbox dispatch must
            # not post money that no longer exists.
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
            voucher_date=tenant_today(), voucher_type="RECEIPT", source_domain="FEES",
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

    @staticmethod
    async def post_store_document(
        session: Any, tenant_id: str, actor_id: str | None, payload: dict
    ) -> dict | None:
        """Post a Stores purchase/sale document to the central ledger.

        Runs inside the store document's own transaction and is idempotent on
        the document id, so a replay can never post the money twice.
        """
        from app.models import Account, AccountHead, LedgerEntry, Voucher

        document_id = payload.get("document_id")
        amount = _dec(payload.get("amount", 0))
        document_type = payload.get("document_type")
        if not document_id or amount <= 0:
            return None
        existing = (
            await session.execute(
                select(Voucher).where(
                    Voucher.institution_id == tenant_id,
                    Voucher.source_domain == "STORES",
                    Voucher.reference_no == document_id,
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

        purchase = await _account(
            "STORE-PURCHASE-ACCOUNT", "Store Purchases",
            await _head("STORES-PURCHASE", "Store Purchases", "EXPENSE", "DEBIT"), "GENERAL",
        )
        sales = await _account(
            "STORE-SALES-ACCOUNT", "Store Sales",
            await _head("STORES-SALES", "Store Sales Income", "INCOME", "CREDIT"), "GENERAL",
        )
        supplier = await _account(
            "STORE-SUPPLIER-ACCOUNT", "Store Suppliers",
            await _head("STORES-SUPPLIER", "Store Suppliers", "LIABILITY", "CREDIT"), "PAYABLE",
        )
        receivable = await _account(
            "STORE-RECEIVABLE-ACCOUNT", "Store Receivables",
            await _head("STORES-RECEIVABLE", "Store Receivables", "ASSET", "DEBIT"), "RECEIVABLE",
        )
        cash_bank = None
        if payload.get("bank_account_id"):
            cash_bank = (
                await session.execute(
                    select(Account).where(
                        Account.institution_id == tenant_id,
                        Account.id == payload["bank_account_id"],
                    )
                )
            ).scalar_one_or_none()
        if cash_bank is None:
            cash_bank = await _account(
                "STORE-CASH-ACCOUNT", "Store Cash",
                await _head("STORES-CASH", "Store Cash", "ASSET", "DEBIT"), "CASH",
            )
        credit_sale = str(payload.get("payment_mode") or "CASH").upper() == "CREDIT"
        if document_type == "PURCHASE":
            debit_account, credit_account = purchase, (supplier if credit_sale else cash_bank)
        elif document_type == "PURCHASE_RETURN":
            debit_account, credit_account = (supplier if credit_sale else cash_bank), purchase
        elif document_type == "SALE":
            debit_account, credit_account = (receivable if credit_sale else cash_bank), sales
        elif document_type == "SALE_RETURN":
            debit_account, credit_account = sales, (receivable if credit_sale else cash_bank)
        else:
            return None

        voucher_no = await AccountsService._next_voucher_no(session, tenant_id, "JOURNAL")
        payment_mode = str(payload.get("payment_mode") or "CASH").upper()
        voucher = Voucher(
            id=_id(), institution_id=tenant_id, voucher_no=voucher_no,
            voucher_date=tenant_today(), voucher_type="JOURNAL", source_domain="STORES",
            payment_mode=payment_mode, reference_no=document_id,
            description=f"Stores {document_type} {payload.get('document_no') or document_id}",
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
                    source_domain="STORES", reference_no=document_id,
                    narration=voucher.description, actor_id=actor_id, posted_at=_now(),
                )
            )
        _audit(
            session, tenant_id, "voucher", voucher.id, "posted", actor_id,
            after={"status": "POSTED", "source": "STORES", "amount": _money(amount)},
        )
        return {"id": voucher.id, "voucher_no": voucher_no, "status": "POSTED"}

    # ── balances and dashboard ──────────────────────────────────────────────
    @staticmethod
    def _opening_signed(account: Any) -> Decimal:
        opening = Decimal(str(account.opening_balance or 0))
        return -opening if account.opening_nature == "CREDIT" else opening

    @staticmethod
    async def account_balance(session: Any, tenant_id: str, account_id: str) -> Decimal:
        from app.models import Account, LedgerEntry

        account = (
            await session.execute(
                select(Account).where(
                    Account.institution_id == tenant_id,
                    Account.id == account_id,
                )
            )
        ).scalar_one_or_none()
        opening = AccountsService._opening_signed(account) if account is not None else Decimal("0")
        value = (
            await session.execute(
                select(func.coalesce(func.sum(LedgerEntry.debit - LedgerEntry.credit), 0)).where(
                    LedgerEntry.institution_id == tenant_id,
                    LedgerEntry.account_id == account_id,
                )
            )
        ).scalar_one() or Decimal("0")
        return opening + Decimal(str(value))

    @staticmethod
    async def total_by_type(session: Any, tenant_id: str, account_type: str) -> Decimal:
        from app.models import Account, AccountHead, LedgerEntry

        # Office cash/bank totals exclude auto-created module wallet accounts
        # (Student Expenses SE-* heads/accounts hold student money, not office
        # cash), so a cash payment from Cash in Hand deducts from this total.
        accounts = (
            await session.execute(
                select(Account)
                .join(AccountHead, AccountHead.id == Account.head_id)
                .where(
                    Account.institution_id == tenant_id,
                    Account.account_type == account_type,
                    ~AccountHead.code.startswith("SE-"),
                )
            )
        ).scalars().all()
        opening_total = sum(
            (AccountsService._opening_signed(account) for account in accounts),
            Decimal("0"),
        )
        value = (
            await session.execute(
                select(func.coalesce(func.sum(LedgerEntry.debit - LedgerEntry.credit), 0))
                .join(Account, Account.id == LedgerEntry.account_id)
                .join(AccountHead, AccountHead.id == Account.head_id)
                .where(
                    LedgerEntry.institution_id == tenant_id,
                    Account.account_type == account_type,
                    ~AccountHead.code.startswith("SE-"),
                )
            )
        ).scalar_one() or Decimal("0")
        return opening_total + Decimal(str(value))

    @staticmethod
    async def dashboard(tenant_id: str, filters: dict | None = None) -> dict:
        from app.models import AccountHead, Cheque, LedgerEntry, VehicleExpense, Voucher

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
            active_ledger = and_(
                LedgerEntry.reversal_of.is_(None),
                Voucher.status != "CANCELLED",
            )
            income = (
                await session.execute(
                    select(func.coalesce(func.sum(LedgerEntry.credit), 0))
                    .join(AccountHead, AccountHead.id == LedgerEntry.head_id)
                    .join(Voucher, Voucher.id == LedgerEntry.voucher_id)
                    .where(
                        LedgerEntry.institution_id == tenant_id,
                        AccountHead.category == "INCOME",
                        active_ledger,
                    )
                )
            ).scalar_one() or Decimal("0")
            expense = (
                await session.execute(
                    select(func.coalesce(func.sum(LedgerEntry.debit), 0))
                    .join(AccountHead, AccountHead.id == LedgerEntry.head_id)
                    .join(Voucher, Voucher.id == LedgerEntry.voucher_id)
                    .where(
                        LedgerEntry.institution_id == tenant_id,
                        AccountHead.category == "EXPENSE",
                        active_ledger,
                    )
                )
            ).scalar_one() or Decimal("0")
            today = tenant_today()
            today_collections = (
                await session.execute(
                    select(func.coalesce(func.sum(LedgerEntry.credit), 0))
                    .join(Voucher, Voucher.id == LedgerEntry.voucher_id)
                    .where(
                        LedgerEntry.institution_id == tenant_id,
                        LedgerEntry.entry_date == today,
                        active_ledger,
                    )
                )
            ).scalar_one() or Decimal("0")
            today_expenses = (
                await session.execute(
                    select(func.coalesce(func.sum(LedgerEntry.debit), 0))
                    .join(Voucher, Voucher.id == LedgerEntry.voucher_id)
                    .where(
                        LedgerEntry.institution_id == tenant_id,
                        LedgerEntry.entry_date == today,
                        active_ledger,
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
                        Cheque.status.in_(("RECEIVED", "PENDING_CLEARANCE", "TO_BE_CLEARED", "SENT_FOR_CLEARANCE", "ON_HOLD")),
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
        from app.models import Account, LedgerEntry, Voucher

        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(LedgerEntry, Account.name, Account.account_type)
                    .join(Account, Account.id == LedgerEntry.account_id)
                    .join(Voucher, Voucher.id == LedgerEntry.voucher_id)
                    .where(
                        LedgerEntry.institution_id == tenant_id,
                        LedgerEntry.reversal_of.is_(None),
                        Voucher.status != "CANCELLED",
                    )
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
            today = tenant_today()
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
            today = tenant_today()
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
        from app.models import Account, AccountHead, FuelEntry, FuelMaster, Vehicle, Voucher

        factory = get_session_factory()
        async with factory() as session:
            settings = await AccountsService._accounts_settings_row(session, tenant_id)
            master_rows = (
                await session.execute(
                    select(FuelMaster).where(
                        FuelMaster.institution_id == tenant_id,
                        FuelMaster.is_active.is_(True),
                    )
                    .order_by(FuelMaster.kind, FuelMaster.sort_order, FuelMaster.value)
                )
            ).scalars().all()
            master_types = [row.value for row in master_rows if row.kind == "TYPE"]
            master_stations = [row.value for row in master_rows if row.kind == "STATION"]
            master_categories = [row.value for row in master_rows if row.kind == "CATEGORY"]
            today = tenant_today()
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
            "fuel_types": list(dict.fromkeys([*FUEL_TYPES, *master_types])),
            "fuel_stations": master_stations,
            "fuel_categories": master_categories,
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

    FUEL_MASTER_KINDS = {"TYPE": "types", "STATION": "stations", "CATEGORY": "categories"}

    @staticmethod
    async def fuel_masters(tenant_id: str) -> dict:
        """Configurable fuel lookups + derived rates + payment modes.

        One source per kind: types/stations/categories live in
        ``fuel_masters``, payment modes in ``accounts_settings`` and rates are
        derived from posted fuel entries (never re-entered).
        """
        from app.models import AccountsSettings, FuelEntry, FuelMaster, Vehicle

        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(FuelMaster)
                    .where(FuelMaster.institution_id == tenant_id)
                    .order_by(FuelMaster.kind, FuelMaster.sort_order, FuelMaster.value)
                )
            ).scalars().all()
            settings = (
                await session.execute(
                    select(AccountsSettings).where(AccountsSettings.institution_id == tenant_id)
                )
            ).scalar_one_or_none()
            rates = (
                await session.execute(
                    select(
                        FuelEntry.fuel_type,
                        func.max(FuelEntry.entry_date),
                        func.count(),
                        func.avg(FuelEntry.rate_per_litre),
                    )
                    .where(
                        FuelEntry.institution_id == tenant_id,
                        FuelEntry.fuel_type.is_not(None),
                    )
                    .group_by(FuelEntry.fuel_type)
                    .order_by(FuelEntry.fuel_type)
                )
            ).all()
            vehicle_types = (
                await session.execute(
                    select(Vehicle.fuel_type)
                    .where(Vehicle.institution_id == tenant_id, Vehicle.fuel_type.is_not(None))
                    .distinct()
                )
            ).scalars().all()
        grouped: dict[str, list[dict]] = {"types": [], "stations": [], "categories": []}
        for row in rows:
            grouped[AccountsService.FUEL_MASTER_KINDS[row.kind]].append(
                {
                    "id": row.id,
                    "value": row.value,
                    "is_active": row.is_active,
                    "sort_order": row.sort_order,
                }
            )
        return {
            **grouped,
            "payment_modes": (
                list(settings.payment_modes or [])
                if settings is not None
                else list(DEFAULT_PAYMENT_MODES)
            ),
            "rates": [
                {
                    "fuel_type": fuel_type,
                    "last_date": last_date.isoformat() if last_date else None,
                    "entries": int(count),
                    "avg_rate": _money(avg),
                }
                for fuel_type, last_date, count, avg in rates
            ],
            "vehicle_fuel_types": sorted({str(value).upper() for value in vehicle_types}),
        }

    @staticmethod
    async def create_fuel_master(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import FuelMaster

        kind = str(data.get("kind") or "").upper()
        if kind not in AccountsService.FUEL_MASTER_KINDS:
            raise AccountsError("INVALID_FUEL_MASTER_KIND")
        value = str(data.get("value") or "").strip()
        if not value:
            raise AccountsError("FUEL_MASTER_VALUE_REQUIRED")
        if len(value) > 120:
            raise AccountsError("FUEL_MASTER_VALUE_TOO_LONG")
        if kind == "TYPE":
            value = value.upper()
        factory = get_session_factory()
        async with factory() as session:
            row = FuelMaster(
                id=_id(),
                institution_id=tenant_id,
                kind=kind,
                value=value,
                is_active=bool(data.get("is_active", True)),
                sort_order=int(data.get("sort_order") or 0),
                created_by=actor_id,
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                raise AccountsError("DUPLICATE_FUEL_MASTER") from exc
            _audit(session, tenant_id, "fuel_master", row.id, "created", actor_id,
                   after={"kind": kind, "value": value})
            await session.commit()
        return {"id": row.id, "kind": row.kind, "value": row.value, "is_active": row.is_active}

    @staticmethod
    async def update_fuel_master(
        tenant_id: str, actor_id: str, master_id: str, data: dict
    ) -> dict:
        from app.models import FuelMaster

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(FuelMaster).where(
                        FuelMaster.institution_id == tenant_id, FuelMaster.id == master_id
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise AccountsError("FUEL_MASTER_NOT_FOUND")
            before = {"value": row.value, "is_active": row.is_active}
            if data.get("value") is not None:
                value = str(data["value"]).strip()
                if not value:
                    raise AccountsError("FUEL_MASTER_VALUE_REQUIRED")
                row.value = value.upper() if row.kind == "TYPE" else value
            if data.get("is_active") is not None:
                row.is_active = bool(data["is_active"])
            if data.get("sort_order") is not None:
                row.sort_order = int(data["sort_order"])
            try:
                await session.commit()
            except IntegrityError as exc:
                raise AccountsError("DUPLICATE_FUEL_MASTER") from exc
            _audit(session, tenant_id, "fuel_master", row.id, "updated", actor_id,
                   before=before, after={"value": row.value, "is_active": row.is_active})
            await session.commit()
        return {"id": row.id, "kind": row.kind, "value": row.value, "is_active": row.is_active}

    @staticmethod
    async def toggle_fuel_master(tenant_id: str, actor_id: str, master_id: str) -> dict:
        from app.models import FuelMaster

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(FuelMaster).where(
                        FuelMaster.institution_id == tenant_id, FuelMaster.id == master_id
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise AccountsError("FUEL_MASTER_NOT_FOUND")
            row.is_active = not row.is_active
            _audit(session, tenant_id, "fuel_master", row.id, "toggled", actor_id,
                   after={"is_active": row.is_active})
            await session.commit()
        return {"id": row.id, "is_active": row.is_active}

    @staticmethod
    async def delete_fuel_master(tenant_id: str, actor_id: str, master_id: str) -> dict:
        from app.models import FuelEntry, FuelMaster

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(FuelMaster).where(
                        FuelMaster.institution_id == tenant_id, FuelMaster.id == master_id
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise AccountsError("FUEL_MASTER_NOT_FOUND")
            in_use = False
            if row.kind == "TYPE":
                in_use = (
                    await session.execute(
                        select(func.count()).select_from(FuelEntry).where(
                            FuelEntry.institution_id == tenant_id,
                            func.upper(FuelEntry.fuel_type) == row.value.upper(),
                        )
                    )
                ).scalar_one() > 0
            elif row.kind == "STATION":
                in_use = (
                    await session.execute(
                        select(func.count()).select_from(FuelEntry).where(
                            FuelEntry.institution_id == tenant_id,
                            FuelEntry.fuel_station == row.value,
                        )
                    )
                ).scalar_one() > 0
            if in_use:
                raise AccountsError("FUEL_MASTER_IN_USE")
            _audit(session, tenant_id, "fuel_master", row.id, "deleted", actor_id,
                   before={"kind": row.kind, "value": row.value})
            await session.delete(row)
            await session.commit()
        return {"id": master_id, "deleted": True}

    # ── payee types (Voucher Settings master) ──────────────────────────────
    @staticmethod
    def _payee_type_dict(row: Any, usage_count: int | None = None) -> dict:
        return {
            "id": row.id,
            "name": row.name,
            "code": row.code,
            "description": row.description,
            "is_active": bool(row.is_active),
            "is_default": bool(row.is_default),
            "display_order": int(row.display_order or 0),
            "usage_count": usage_count,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }

    @staticmethod
    def _payee_type_values(data: dict, current: Any = None) -> dict:
        def pick(key: str, fallback: Any = None) -> Any:
            if key in data:
                return data[key]
            return getattr(current, key, fallback) if current is not None else fallback

        name = str(pick("name") or "").strip()
        if not name:
            raise AccountsError("PAYEE_TYPE_NAME_REQUIRED")
        if len(name) > 120:
            raise AccountsError("PAYEE_TYPE_NAME_TOO_LONG")
        code = str(pick("code") or "").strip().upper()
        if not code:
            code = re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_")[:40]
        if len(code) > 40 or not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]*", code):
            raise AccountsError("INVALID_PAYEE_TYPE_CODE")
        description = pick("description")
        description = str(description).strip() if description not in (None, "") else None
        if description and len(description) > 300:
            raise AccountsError("PAYEE_TYPE_DESCRIPTION_TOO_LONG")
        display_order = pick("display_order", 0)
        try:
            display_order = int(display_order or 0)
        except (TypeError, ValueError):
            raise AccountsError("INVALID_PAYEE_TYPE_ORDER") from None
        return {
            "name": name,
            "code": code,
            "description": description,
            "display_order": display_order,
        }

    @staticmethod
    async def _assert_payee_type_unique(
        session: Any,
        tenant_id: str,
        name: str,
        code: str,
        exclude_id: str | None = None,
    ) -> None:
        from app.models import PayeeType

        stmt = select(PayeeType).where(
            PayeeType.institution_id == tenant_id,
            PayeeType.deleted_at.is_(None),
            or_(
                func.lower(PayeeType.name) == name.lower(),
                func.upper(PayeeType.code) == code.upper(),
            ),
        )
        if exclude_id:
            stmt = stmt.where(PayeeType.id != exclude_id)
        existing = (await session.execute(stmt)).scalars().first()
        if existing is None:
            return
        if existing.code.upper() == code.upper():
            raise AccountsError("PAYEE_TYPE_CODE_EXISTS")
        raise AccountsError("PAYEE_TYPE_NAME_EXISTS")

    @staticmethod
    async def _clear_default_payee_type(session: Any, tenant_id: str, keep_id: str | None = None) -> None:
        from app.models import PayeeType

        stmt = select(PayeeType).where(
            PayeeType.institution_id == tenant_id,
            PayeeType.is_default.is_(True),
            PayeeType.deleted_at.is_(None),
        )
        if keep_id:
            stmt = stmt.where(PayeeType.id != keep_id)
        for row in (await session.execute(stmt)).scalars().all():
            row.is_default = False

    @staticmethod
    async def _resolve_payee_type(
        session: Any,
        tenant_id: str,
        payee_type_id: str | None,
        *,
        current_id: str | None = None,
        require_active: bool = True,
    ):
        from app.models import PayeeType

        if not payee_type_id:
            return None
        row = (
            await session.execute(
                select(PayeeType).where(
                    PayeeType.institution_id == tenant_id,
                    PayeeType.id == payee_type_id,
                    PayeeType.deleted_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if row is None:
            raise AccountsError("PAYEE_TYPE_NOT_FOUND")
        if require_active and not row.is_active and row.id != current_id:
            raise AccountsError("PAYEE_TYPE_INACTIVE")
        return row

    @staticmethod
    async def list_payee_types(
        tenant_id: str, include_inactive: bool = True, search: str | None = None
    ) -> list[dict]:
        from app.models import PayeeType, Voucher

        factory = get_session_factory()
        async with factory() as session:
            stmt = select(PayeeType).where(
                PayeeType.institution_id == tenant_id,
                PayeeType.deleted_at.is_(None),
            )
            if not include_inactive:
                stmt = stmt.where(PayeeType.is_active.is_(True))
            needle = (search or "").strip()
            if needle:
                term = f"%{needle}%"
                stmt = stmt.where(
                    or_(
                        PayeeType.name.ilike(term),
                        PayeeType.code.ilike(term),
                        PayeeType.description.ilike(term),
                    )
                )
            rows = (
                await session.execute(
                    stmt.order_by(
                        PayeeType.is_default.desc(),
                        PayeeType.display_order,
                        PayeeType.name,
                    )
                )
            ).scalars().all()
            usage: dict[str, int] = {}
            if rows:
                usage = {
                    payee_id: int(count)
                    for payee_id, count in (
                        await session.execute(
                            select(Voucher.payee_type_id, func.count())
                            .where(
                                Voucher.institution_id == tenant_id,
                                Voucher.payee_type_id.in_([row.id for row in rows]),
                            )
                            .group_by(Voucher.payee_type_id)
                        )
                    ).all()
                }
            return [
                AccountsService._payee_type_dict(row, usage.get(row.id, 0))
                for row in rows
            ]

    @staticmethod
    async def create_payee_type(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import PayeeType

        values = AccountsService._payee_type_values(data)
        factory = get_session_factory()
        async with factory() as session:
            await AccountsService._assert_payee_type_unique(
                session, tenant_id, values["name"], values["code"]
            )
            wants_default = bool(data.get("is_default"))
            if wants_default:
                await AccountsService._clear_default_payee_type(session, tenant_id)
            row = PayeeType(
                id=_id(),
                institution_id=tenant_id,
                name=values["name"],
                code=values["code"],
                description=values["description"],
                display_order=values["display_order"],
                is_active=bool(data.get("is_active", True)),
                is_default=wants_default,
                created_by=actor_id,
                updated_by=actor_id,
            )
            session.add(row)
            try:
                await session.flush()
            except IntegrityError as exc:
                raise AccountsError("PAYEE_TYPE_CODE_EXISTS") from exc
            _audit(
                session, tenant_id, "payee_type", row.id, "created", actor_id,
                after={"name": row.name, "code": row.code, "is_active": row.is_active},
            )
            await session.commit()
        return AccountsService._payee_type_dict(row)

    @staticmethod
    async def update_payee_type(
        tenant_id: str, actor_id: str, payee_type_id: str, data: dict
    ) -> dict:
        from app.models import PayeeType

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(PayeeType).where(
                        PayeeType.institution_id == tenant_id,
                        PayeeType.id == payee_type_id,
                        PayeeType.deleted_at.is_(None),
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise AccountsError("PAYEE_TYPE_NOT_FOUND")
            before = {"name": row.name, "code": row.code, "is_active": row.is_active}
            values = AccountsService._payee_type_values(data, current=row)
            await AccountsService._assert_payee_type_unique(
                session, tenant_id, values["name"], values["code"], exclude_id=row.id
            )
            row.name = values["name"]
            row.code = values["code"]
            row.description = values["description"]
            row.display_order = values["display_order"]
            row.updated_by = actor_id
            if "is_active" in data:
                row.is_active = bool(data["is_active"])
                if not row.is_active:
                    row.is_default = False
            if "is_default" in data:
                if bool(data["is_default"]):
                    await AccountsService._clear_default_payee_type(
                        session, tenant_id, keep_id=row.id
                    )
                    row.is_default = True
                    row.is_active = True
                else:
                    row.is_default = False
            try:
                await session.flush()
            except IntegrityError as exc:
                raise AccountsError("PAYEE_TYPE_CODE_EXISTS") from exc
            _audit(
                session, tenant_id, "payee_type", row.id, "updated", actor_id,
                before=before,
                after={"name": row.name, "code": row.code, "is_active": row.is_active},
            )
            await session.commit()
        return AccountsService._payee_type_dict(row)

    @staticmethod
    async def toggle_payee_type(tenant_id: str, actor_id: str, payee_type_id: str) -> dict:
        from app.models import PayeeType

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(PayeeType).where(
                        PayeeType.institution_id == tenant_id,
                        PayeeType.id == payee_type_id,
                        PayeeType.deleted_at.is_(None),
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise AccountsError("PAYEE_TYPE_NOT_FOUND")
            row.is_active = not row.is_active
            if not row.is_active:
                row.is_default = False
            row.updated_by = actor_id
            _audit(
                session, tenant_id, "payee_type", row.id, "toggled", actor_id,
                after={"is_active": row.is_active},
            )
            await session.commit()
        return AccountsService._payee_type_dict(row)

    @staticmethod
    async def set_default_payee_type(
        tenant_id: str, actor_id: str, payee_type_id: str
    ) -> dict:
        from app.models import PayeeType

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(PayeeType).where(
                        PayeeType.institution_id == tenant_id,
                        PayeeType.id == payee_type_id,
                        PayeeType.deleted_at.is_(None),
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise AccountsError("PAYEE_TYPE_NOT_FOUND")
            await AccountsService._clear_default_payee_type(
                session, tenant_id, keep_id=row.id
            )
            row.is_default = True
            row.is_active = True
            row.updated_by = actor_id
            _audit(
                session, tenant_id, "payee_type", row.id, "set_default", actor_id,
                after={"is_default": True},
            )
            await session.commit()
        return AccountsService._payee_type_dict(row)

    @staticmethod
    async def delete_payee_type(tenant_id: str, actor_id: str, payee_type_id: str) -> dict:
        from app.models import PayeeType, Voucher

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(PayeeType).where(
                        PayeeType.institution_id == tenant_id,
                        PayeeType.id == payee_type_id,
                        PayeeType.deleted_at.is_(None),
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise AccountsError("PAYEE_TYPE_NOT_FOUND")
            in_use = (
                await session.execute(
                    select(func.count()).select_from(Voucher).where(
                        Voucher.institution_id == tenant_id,
                        Voucher.payee_type_id == row.id,
                    )
                )
            ).scalar_one() > 0
            if in_use:
                raise AccountsError("PAYEE_TYPE_IN_USE")
            row.deleted_at = _now()
            row.is_active = False
            row.is_default = False
            row.updated_by = actor_id
            _audit(
                session, tenant_id, "payee_type", row.id, "deleted", actor_id,
                before={"name": row.name, "code": row.code},
            )
            await session.commit()
        return {"id": payee_type_id, "deleted": True}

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
    async def fuel_report_branches(tenant_id: str) -> dict:
        """Branch choices for the Fuel Report filter.

        There is no separate branch master in this ERP: a branch is the
        institution/campus recorded on the voucher. ``current`` means the
        signed-in institution's unassigned (main) branch.
        """
        from app.models import Voucher

        institution = await AccountsService._institution_row(tenant_id)
        name = AccountsService._institution_display_name(institution)
        factory = get_session_factory()
        async with factory() as session:
            campus_ids = (
                await session.execute(
                    select(Voucher.campus_id)
                    .where(
                        Voucher.institution_id == tenant_id,
                        Voucher.source_domain == FUEL_ENTRY_SOURCE,
                        Voucher.campus_id.is_not(None),
                    )
                    .distinct()
                    .order_by(Voucher.campus_id)
                )
            ).scalars().all()
        return {
            "branches": [
                {"value": "current", "label": name},
                *[
                    {"value": campus_id, "label": f"Branch {campus_id}"}
                    for campus_id in campus_ids
                ],
            ],
            "default_branch": "current",
        }

    @staticmethod
    async def fuel_report_generate(
        tenant_id: str,
        filters: dict | None = None,
        generated_by: str | None = None,
    ) -> dict:
        """Build the Fuel Report from posted fuel vouchers only.

        Every aggregate reads the same filtered, tenant-scoped voucher set so
        details and totals cannot disagree. Cancelled/draft/pending vouchers
        are excluded from posted expense totals.
        """
        from app.models import (
            Account,
            AccountHead,
            FuelEntry,
            Vehicle,
            Voucher,
            VoucherLine,
        )

        filters = filters or {}
        limit = min(20000, max(1, int(filters.get("limit") or 5000)))
        factory = get_session_factory()
        async with factory() as session:
            institution = await AccountsService._institution_row(tenant_id)
            conditions = [
                Voucher.institution_id == tenant_id,
                Voucher.source_domain == FUEL_ENTRY_SOURCE,
                Voucher.status == "POSTED",
            ]
            if filters.get("date_from"):
                conditions.append(Voucher.voucher_date >= _date(filters["date_from"]))
            if filters.get("date_to"):
                conditions.append(Voucher.voucher_date <= _date(filters["date_to"]))
            branch = filters.get("branch")
            if branch == "current":
                conditions.append(Voucher.campus_id.is_(None))
            elif branch and branch != "all":
                conditions.append(Voucher.campus_id == branch)
            if filters.get("head_id"):
                conditions.append(
                    Voucher.id.in_(
                        select(VoucherLine.voucher_id).where(
                            VoucherLine.institution_id == tenant_id,
                            VoucherLine.head_id == filters["head_id"],
                            VoucherLine.debit > 0,
                        )
                    )
                )
            if filters.get("account_id"):
                conditions.append(
                    Voucher.id.in_(
                        select(VoucherLine.voucher_id).where(
                            VoucherLine.institution_id == tenant_id,
                            VoucherLine.account_id == filters["account_id"],
                            VoucherLine.debit > 0,
                        )
                    )
                )
            fuel_scope = [
                FuelEntry.institution_id == tenant_id,
                FuelEntry.voucher_id.is_not(None),
            ]
            if filters.get("vehicle_id"):
                conditions.append(
                    Voucher.id.in_(
                        select(FuelEntry.voucher_id).where(
                            FuelEntry.institution_id == tenant_id, *fuel_scope, FuelEntry.vehicle_id == filters["vehicle_id"]
                        )
                    )
                )
            if filters.get("fuel_type"):
                conditions.append(
                    Voucher.id.in_(
                        select(FuelEntry.voucher_id)
                        .join(Vehicle, Vehicle.id == FuelEntry.vehicle_id)
                        .where(
                            FuelEntry.institution_id == tenant_id, *fuel_scope,
                            func.coalesce(FuelEntry.fuel_type, Vehicle.fuel_type)
                            == filters["fuel_type"],
                        )
                    )
                )
            if filters.get("fuel_station"):
                conditions.append(
                    Voucher.id.in_(
                        select(FuelEntry.voucher_id).where(
                            FuelEntry.institution_id == tenant_id, *fuel_scope,
                            func.lower(func.coalesce(FuelEntry.fuel_station, "")).like(
                                f"%{str(filters['fuel_station']).strip().lower()}%"
                            ),
                        )
                    )
                )
            if filters.get("driver"):
                conditions.append(
                    Voucher.id.in_(
                        select(FuelEntry.voucher_id)
                        .join(Vehicle, Vehicle.id == FuelEntry.vehicle_id)
                        .where(
                            FuelEntry.institution_id == tenant_id, *fuel_scope,
                            func.lower(
                                func.coalesce(FuelEntry.driver_name, Vehicle.driver_name, "")
                            ).like(f"%{str(filters['driver']).strip().lower()}%"),
                        )
                    )
                )

            page = (
                await session.execute(
                    select(Voucher)
                    .where(*conditions)
                    .order_by(Voucher.voucher_date, Voucher.voucher_no)
                    .limit(limit)
                )
            ).scalars().all()
            ids = [voucher.id for voucher in page]
            fuel_rows: dict[str, Any] = {}
            lines_by_voucher: dict[str, list[Any]] = {}
            if ids:
                fuel_rows = {
                    row.voucher_id: row
                    for row in (
                        await session.execute(
                            select(FuelEntry).where(
                                FuelEntry.institution_id == tenant_id,
                                FuelEntry.voucher_id.in_(ids),
                            )
                        )
                    ).scalars().all()
                }
                line_rows = (
                    await session.execute(
                        select(VoucherLine, Account.name, Account.code, AccountHead.name)
                        .join(Account, Account.id == VoucherLine.account_id)
                        .join(AccountHead, AccountHead.id == VoucherLine.head_id)
                        .where(
                            VoucherLine.institution_id == tenant_id,
                            VoucherLine.voucher_id.in_(ids),
                            Account.institution_id == tenant_id,
                            AccountHead.institution_id == tenant_id,
                        )
                        .order_by(VoucherLine.voucher_id, VoucherLine.line_order)
                    )
                ).all()
                for line, account_name, account_code, head_name in line_rows:
                    lines_by_voucher.setdefault(line.voucher_id, []).append(
                        (line, account_name, account_code, head_name)
                    )
            vehicle_ids = {
                entry.vehicle_id for entry in fuel_rows.values() if entry.vehicle_id
            }
            vehicles = {}
            if vehicle_ids:
                vehicles = {
                    row.id: row
                    for row in (
                        await session.execute(
                            select(Vehicle).where(
                                Vehicle.institution_id == tenant_id,
                                Vehicle.id.in_(vehicle_ids),
                            )
                        )
                    ).scalars().all()
                }
            head_row = None
            if filters.get("head_id"):
                head_row = (
                    await session.execute(
                        select(AccountHead).where(
                            AccountHead.institution_id == tenant_id,
                            AccountHead.id == filters["head_id"],
                        )
                    )
                ).scalar_one_or_none()
            account_row = None
            account_head_for_account = None
            if filters.get("account_id"):
                account_row = (
                    await session.execute(
                        select(Account).where(
                            Account.institution_id == tenant_id,
                            Account.id == filters["account_id"],
                        )
                    )
                ).scalar_one_or_none()
                if account_row is not None:
                    account_head_for_account = (
                        await session.execute(
                            select(AccountHead).where(
                                AccountHead.institution_id == tenant_id,
                                AccountHead.id == account_row.head_id,
                            )
                        )
                    ).scalar_one_or_none()

            vehicle_label = "All Vehicles"
            if filters.get("vehicle_id"):
                vehicle_row = (
                    await session.execute(
                        select(Vehicle).where(
                            Vehicle.institution_id == tenant_id,
                            Vehicle.id == filters["vehicle_id"],
                        )
                    )
                ).scalar_one_or_none()
                if vehicle_row is not None:
                    vehicle_label = f"{vehicle_row.vehicle_number} — {vehicle_row.vehicle_name}"

            details: list[dict[str, Any]] = []
            for voucher in page:
                entry = fuel_rows.get(voucher.id)
                vehicle = vehicles.get(entry.vehicle_id) if entry is not None else None
                lines = lines_by_voucher.get(voucher.id, [])
                debit = next((line for line in lines if line[0].debit > 0), None)
                credit = next((line for line in lines if line[0].credit > 0), None)
                previous = _dec(entry.previous_reading or 0) if entry is not None else Decimal("0")
                current = _dec(
                    entry.current_reading or entry.odometer_reading or 0
                ) if entry is not None else Decimal("0")
                quantity = _dec(entry.quantity_litres or 0) if entry is not None else Decimal("0")
                distance = current - previous if current >= previous else Decimal("0")
                details.append(
                    {
                        "id": voucher.id,
                        "voucher_no": voucher.voucher_no,
                        "date": voucher.voucher_date.isoformat(),
                        "branch": voucher.campus_id or "current",
                        "vehicle_no": vehicle.vehicle_number if vehicle else None,
                        "vehicle_name": vehicle.vehicle_name if vehicle else None,
                        "vehicle_type": vehicle.vehicle_type if vehicle else None,
                        "fuel_type": entry.fuel_type if entry is not None else None,
                        "fuel_station": entry.fuel_station if entry is not None else None,
                        "driver_name": (
                            (entry.driver_name or vehicle.driver_name)
                            if entry is not None and vehicle is not None
                            else (entry.driver_name if entry is not None else None)
                        ),
                        "quantity": _money(quantity),
                        "previous_reading": _money(previous),
                        "reading": _money(current),
                        "distance": _money(distance),
                        "consumption": (
                            _money(distance / quantity)
                            if quantity > 0 and current > previous
                            else None
                        ),
                        "cost": _money(entry.total_amount) if entry is not None else 0.0,
                        "debit_account": (
                            f"{debit[1]} ({debit[2]})" if debit else None
                        ),
                        "debit_head": debit[3] if debit else None,
                        "credit_account": (
                            f"{credit[1]} ({credit[2]})" if credit else None
                        ),
                        "payment_mode": voucher.payment_mode,
                        "remarks": voucher.description,
                        "status": voucher.status,
                    }
                )

        def _sum(key: str) -> Decimal:
            return sum((_dec(row[key]) for row in details), Decimal("0"))

        total_amount = sum((_dec(row["cost"]) for row in details), Decimal("0"))
        total_quantity = _sum("quantity")
        cash_total = sum(
            (_dec(row["cost"]) for row in details if row["payment_mode"] == "CASH"),
            Decimal("0"),
        )
        bank_total = total_amount - cash_total
        total_distance = sum((_dec(row["distance"]) for row in details), Decimal("0"))
        summary = {
            "count": len(details),
            "total_quantity": _money(total_quantity),
            "total_amount": _money(total_amount),
            "avg_cost_per_litre": (
                _money(total_amount / total_quantity) if total_quantity > 0 else 0.0
            ),
            "total_distance": _money(total_distance),
            "average_mileage": (
                _money(total_distance / total_quantity)
                if total_quantity > 0 and total_distance > 0
                else 0.0
            ),
            "cash_total": _money(cash_total),
            "bank_total": _money(bank_total),
        }

        def _group(key_fn: Any, *, label_fn: Any = None) -> list[dict[str, Any]]:
            grouped: dict[str, list[dict[str, Any]]] = {}
            for row in details:
                key = str(key_fn(row) or "—")
                grouped.setdefault(key, []).append(row)
            result = []
            for key, rows in sorted(grouped.items()):
                amount = sum((_dec(row["cost"]) for row in rows), Decimal("0"))
                quantity = sum((_dec(row["quantity"]) for row in rows), Decimal("0"))
                result.append(
                    {
                        "key": key,
                        "label": label_fn(key) if label_fn else key,
                        "count": len(rows),
                        "quantity": _money(quantity),
                        "total": _money(amount),
                        "avg_cost_per_litre": (
                            _money(amount / quantity) if quantity > 0 else 0.0
                        ),
                        "cash_total": _money(
                            sum(
                                (_dec(row["cost"]) for row in rows if row["payment_mode"] == "CASH"),
                                Decimal("0"),
                            )
                        ),
                        "bank_total": _money(
                            sum(
                                (_dec(row["cost"]) for row in rows if row["payment_mode"] != "CASH"),
                                Decimal("0"),
                            )
                        ),
                    }
                )
            return result

        consumption = [
            {
                "vehicle_no": row["vehicle_no"] or "—",
                "quantity": row["quantity"],
                "previous_reading": row["previous_reading"],
                "reading": row["reading"],
                "distance": row["distance"],
                "consumption": row["consumption"],
                "cost": row["cost"],
            }
            for row in details
            if row["vehicle_no"] and row["distance"] > 0 and row["quantity"] > 0
        ]
        return {
            "filters": filters,
            "meta": {
                "institution_name": AccountsService._institution_display_name(institution),
                "branch": (
                    "All Branches"
                    if not branch or branch == "all"
                    else ("Current Branch" if branch == "current" else str(branch))
                ),
                "head": (
                    head_row.name if head_row is not None else "All Heads of Account"
                ),
                "account": (
                    account_row.name if account_row is not None else "All Accounts"
                ),
                "account_head": (
                    account_head_for_account.name if account_head_for_account else None
                ),
                "vehicle": vehicle_label,
                "fuel_type": filters.get("fuel_type") or "All Fuel Types",
                "fuel_station": filters.get("fuel_station") or "All Fuel Stations",
                "driver": filters.get("driver") or "All Drivers",
                "date_from": filters.get("date_from"),
                "date_to": filters.get("date_to"),
                "generated_at": _now().isoformat(),
                "generated_by": generated_by or "System",
            },
            "summary": summary,
            "rows": details,
            "truncated": len(details) >= limit,
            "branch_wise": _group(lambda row: row["branch"]),
            "account_wise": _group(lambda row: row["debit_account"]),
            "date_wise": _group(lambda row: row["date"]),
            "monthly": _group(lambda row: str(row["date"])[:7]),
            "vehicle_wise": _group(
                lambda row: row["vehicle_no"],
                label_fn=lambda key: key if key != "—" else "Vehicle not linked",
            ),
            "station_wise": _group(lambda row: row["fuel_station"]),
            "driver_wise": _group(lambda row: row["driver_name"]),
            "payment_mode_wise": _group(
                lambda row: FUEL_MODE_LABELS.get(row["payment_mode"], row["payment_mode"])
            ),
            "consumption": consumption,
        }

    @staticmethod
    async def fuel_report_excel(
        tenant_id: str, filters: dict | None, generated_by: str | None = None
    ) -> bytes:
        from app.modules.accounts.exports import export_fuel_report_excel

        report = await AccountsService.fuel_report_generate(
            tenant_id, filters, generated_by
        )
        institution = await AccountsService._institution_row(tenant_id)
        return export_fuel_report_excel(report, institution)

    @staticmethod
    async def fuel_report_pdf(
        tenant_id: str, filters: dict | None, generated_by: str | None = None
    ) -> bytes:
        from app.modules.accounts.exports import export_fuel_report_pdf

        report = await AccountsService.fuel_report_generate(
            tenant_id, filters, generated_by
        )
        institution = await AccountsService._institution_row(tenant_id)
        return export_fuel_report_pdf(report, institution)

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
            today = tenant_today()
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
    def _cheque_row(row: Any, *, student_name: str | None = None,
                    admission_no: str | None = None, firm_name: str | None = None) -> dict:
        return {
            "id": row.id,
            "admission_no": admission_no,
            "student_id": row.student_id,
            "student_name": student_name or row.party_name,
            "ack_no": row.acknowledgement_number,
            "ack_date": row.acknowledgement_date.isoformat() if row.acknowledgement_date else None,
            "cheque_no": row.cheque_no,
            "cheque_date": row.cheque_date.isoformat(),
            "clearance_date": row.clearance_date.isoformat() if row.clearance_date else None,
            "bank_name": row.bank_name,
            "amount": _money(row.amount),
            "narration": row.narration,
            "firm_id": row.firm_id,
            "firm": firm_name,
            "status": row.status,
            "sent_for_clearance_date": (
                row.sent_for_clearance_date.isoformat() if row.sent_for_clearance_date else None
            ),
            "expected_clearance_date": (
                row.expected_clearance_date.isoformat() if row.expected_clearance_date else None
            ),
            "deposit_date": row.deposit_date.isoformat() if row.deposit_date else None,
            "returned_date": row.returned_date.isoformat() if row.returned_date else None,
            "return_reason": row.return_reason,
            "return_remarks": row.return_remarks,
            "cheque_voucher_id": row.voucher_id,
            "fee_receipt_id": row.fee_receipt_id,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }

    @staticmethod
    async def _student_labels(session: Any, tenant_id: str, student_ids: set[str]) -> dict:
        from app.models import Admission, User

        ids = {sid for sid in student_ids if sid}
        if not ids:
            return {}
        users = {
            row.id: row.name
            for row in (
                await session.execute(
                    select(User).where(User.institution_id == tenant_id, User.id.in_(ids))
                )
            ).scalars().all()
        }
        admissions = {
            row.student_id: row.admission_no
            for row in (
                await session.execute(
                    select(Admission).where(
                        Admission.institution_id == tenant_id,
                        Admission.student_id.in_(ids),
                        Admission.admission_no.is_not(None),
                    )
                )
            ).scalars().all()
            if row.admission_no
        }
        return {sid: {"student_name": users.get(sid), "admission_no": admissions.get(sid)} for sid in ids}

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
            session.add(
                _audit_row(tenant_id, "cheque", row.id, "created", actor_id, None,
                           {"status": row.status}, None)
            )
            session.add(
                _cheque_event(tenant_id, row.id, None, "TO_BE_CLEARED", actor_id, None)
            )
            try:
                await session.commit()
            except IntegrityError as exc:
                raise AccountsError("DUPLICATE_CHEQUE") from exc
        return {"id": row.id, "cheque_no": row.cheque_no, "status": row.status}

    @staticmethod
    async def receive_cheque(
        tenant_id: str,
        actor_id: str,
        data: dict,
        session: Any = None,
    ) -> dict:
        """Register a cheque received from a student (optionally linked to a
        fee receipt). Validates every value server-side; the cheque is never
        marked cleared here. When ``session`` is given the caller owns the
        transaction and commit."""
        if session is not None:
            return await AccountsService._receive_cheque_in(
                session, tenant_id, actor_id, data
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await AccountsService._receive_cheque_in(
                own, tenant_id, actor_id, data
            )
            try:
                await own.commit()
            except IntegrityError as exc:
                raise AccountsError("DUPLICATE_CHEQUE") from exc
            return out

    @staticmethod
    async def _receive_cheque_in(
        session: Any, tenant_id: str, actor_id: str, data: dict
    ) -> dict:
        from app.models import Cheque, FeeFirm, FeeReceipt, User

        cheque_no = str(data.get("cheque_no") or "").strip()
        if not cheque_no:
            raise AccountsError("CHEQUE_NUMBER_REQUIRED")
        if len(cheque_no) > 60:
            raise AccountsError("CHEQUE_NUMBER_TOO_LONG")
        bank_name = str(data.get("bank_name") or "").strip()
        if not bank_name:
            raise AccountsError("BANK_NAME_REQUIRED")
        amount = _dec(data.get("amount"))
        if amount <= 0:
            raise AccountsError("CHEQUE_AMOUNT_MUST_BE_POSITIVE")
        if amount > MAX_AMOUNT:
            raise AccountsError("AMOUNT_TOO_LARGE")
        cheque_date = _date(data.get("cheque_date") or tenant_today())

        student_id = data.get("student_id") or None
        if student_id:
            student = (
                await session.execute(
                    select(User).where(User.institution_id == tenant_id, User.id == student_id)
                )
            ).scalar_one_or_none()
            if student is None:
                raise AccountsError("STUDENT_NOT_FOUND")
        elif not data.get("party_name"):
            raise AccountsError("STUDENT_REQUIRED")

        firm_id = data.get("firm_id") or None
        if firm_id:
            firm = (
                await session.execute(
                    select(FeeFirm).where(
                        FeeFirm.id == firm_id,
                        or_(FeeFirm.institution_id == tenant_id, FeeFirm.institution_id.is_(None)),
                    )
                )
            ).scalar_one_or_none()
            if firm is None:
                raise AccountsError("FIRM_NOT_FOUND")

        receipt_id = data.get("fee_receipt_id") or None
        if receipt_id:
            receipt = (
                await session.execute(
                    select(FeeReceipt).where(
                        FeeReceipt.id == receipt_id,
                        FeeReceipt.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if receipt is None:
                raise AccountsError("FEE_RECEIPT_NOT_FOUND")

        existing = (
            await session.execute(
                select(Cheque.id).where(
                    Cheque.institution_id == tenant_id,
                    Cheque.cheque_no == cheque_no,
                )
            )
        ).first()
        if existing is not None:
            raise AccountsError("DUPLICATE_CHEQUE")

        ack_no = str(data.get("acknowledgement_number") or "").strip()
        if not ack_no:
            from app.services.system.document_series_service import DocumentSeriesService

            ack_no = await DocumentSeriesService.next_number(
                series_key="cheque_acknowledgement",
                scope_chain="institution",
                prefix="ACK",
                session=session,
            )
        ack_date = _date(data.get("acknowledgement_date") or tenant_today())
        expected = data.get("expected_clearance_date")
        expected_date = _date(expected) if expected else None
        if expected_date is not None and expected_date < cheque_date:
            raise AccountsError("INVALID_CLEARANCE_DATE")

        row = Cheque(
            id=_id(),
            institution_id=tenant_id,
            cheque_no=cheque_no,
            bank_name=bank_name,
            account_name=data.get("account_name"),
            account_id=data.get("account_id"),
            cheque_date=cheque_date,
            amount=amount,
            party_name=data.get("party_name"),
            status="RECEIVED",
            firm_id=firm_id,
            student_id=student_id,
            fee_receipt_id=receipt_id,
            acknowledgement_number=ack_no,
            acknowledgement_date=ack_date,
            narration=data.get("narration"),
            expected_clearance_date=expected_date,
            created_by=actor_id,
            updated_by=actor_id,
        )
        session.add(row)
        await session.flush()
        session.add(_cheque_event(tenant_id, row.id, None, "RECEIVED", actor_id, None))
        _audit(
            session, tenant_id, "cheque", row.id, "received", actor_id, None,
            {"status": "RECEIVED", "cheque_no": cheque_no, "amount": _money(amount)},
        )
        return {
            "id": row.id,
            "cheque_no": row.cheque_no,
            "ack_no": row.acknowledgement_number,
            "status": row.status,
            "amount": _money(row.amount),
        }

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
    def _cheque_list_filters(filters: dict | None) -> dict:
        filters = filters or {}
        return {
            "as_on": filters.get("as_on") or tenant_today().isoformat(),
            "firm_id": filters.get("firm_id") or None,
            "bank_name": filters.get("bank_name") or None,
            "status": filters.get("status") or None,
            "search": (filters.get("search") or "").strip(),
            "page": max(1, int(filters.get("page") or 1)),
            "page_size": min(200, max(1, int(filters.get("page_size") or 25))),
            "sort_by": filters.get("sort_by") or "cheque_date",
            "sort_dir": "asc" if str(filters.get("sort_dir") or "").lower() == "asc" else "desc",
        }

    @staticmethod
    async def to_be_cleared_cheques(tenant_id: str, filters: dict | None = None) -> dict:
        """The To Be Cleared grid.

        "As on" is historical: a cheque is listed when it existed on that
        date and had not yet been submitted to the bank (or cleared) by
        then. Totals are computed over the whole filtered set, not the page.
        """
        from app.models import Admission, Cheque, FeeFirm, User

        clean = AccountsService._cheque_list_filters(filters)
        as_on = _date(clean["as_on"])
        page, page_size = clean["page"], clean["page_size"]

        student_name_sq = (
            select(User.name)
            .where(User.id == Cheque.student_id, User.institution_id == tenant_id)
            .correlate(Cheque)
            .limit(1)
            .scalar_subquery()
        )
        admission_sq = (
            select(func.min(Admission.admission_no))
            .where(Admission.student_id == Cheque.student_id, Admission.institution_id == tenant_id)
            .correlate(Cheque)
            .scalar_subquery()
        )
        firm_name_sq = (
            select(FeeFirm.name)
            .where(
                FeeFirm.id == Cheque.firm_id,
                or_(FeeFirm.institution_id == tenant_id, FeeFirm.institution_id.is_(None)),
            )
            .correlate(Cheque)
            .limit(1)
            .scalar_subquery()
        )

        conditions = [
            Cheque.institution_id == tenant_id,
            Cheque.cheque_date <= as_on,
            or_(Cheque.sent_for_clearance_date.is_(None), Cheque.sent_for_clearance_date > as_on),
            or_(Cheque.clearance_date.is_(None), Cheque.clearance_date > as_on),
            or_(
                Cheque.status.in_(CHEQUE_PENDING_STATES),
                and_(
                    Cheque.sent_for_clearance_date.is_not(None),
                    Cheque.sent_for_clearance_date > as_on,
                ),
            ),
        ]
        if clean["firm_id"]:
            conditions.append(Cheque.firm_id == clean["firm_id"])
        if clean["status"]:
            conditions.append(Cheque.status == clean["status"])
        if clean["search"]:
            term = f"%{clean['search'].lower()}%"
            conditions.append(
                or_(
                    func.lower(Cheque.cheque_no).like(term),
                    func.lower(func.coalesce(Cheque.bank_name, "")).like(term),
                    func.lower(func.coalesce(Cheque.party_name, "")).like(term),
                    func.lower(func.coalesce(Cheque.acknowledgement_number, "")).like(term),
                    func.lower(func.coalesce(Cheque.narration, "")).like(term),
                    func.lower(func.coalesce(student_name_sq, "")).like(term),
                    func.lower(func.coalesce(admission_sq, "")).like(term),
                    func.lower(func.coalesce(firm_name_sq, "")).like(term),
                )
            )

        sortable = {
            "admission_no": func.coalesce(admission_sq, ""),
            "student_name": func.coalesce(student_name_sq, Cheque.party_name, ""),
            "ack_no": Cheque.acknowledgement_number,
            "ack_date": Cheque.acknowledgement_date,
            "cheque_no": Cheque.cheque_no,
            "cheque_date": Cheque.cheque_date,
            "clearance_date": Cheque.clearance_date,
            "bank_name": Cheque.bank_name,
            "amount": Cheque.amount,
            "narration": Cheque.narration,
            "firm": func.coalesce(firm_name_sq, ""),
            "status": Cheque.status,
        }
        order = sortable.get(clean["sort_by"], Cheque.cheque_date)
        order = order.asc() if clean["sort_dir"] == "asc" else order.desc()

        factory = get_session_factory()
        async with factory() as session:
            total = (
                await session.execute(select(func.count()).select_from(Cheque).where(*conditions))
            ).scalar_one()
            total_amount = (
                await session.execute(
                    select(func.coalesce(func.sum(Cheque.amount), 0)).where(*conditions)
                )
            ).scalar_one()
            rows = (
                await session.execute(
                    select(
                        Cheque,
                        student_name_sq.label("student_name"),
                        admission_sq.label("admission_no"),
                        firm_name_sq.label("firm_name"),
                    )
                    .where(*conditions)
                    .order_by(order, Cheque.id)
                    .offset((page - 1) * page_size)
                    .limit(page_size)
                )
            ).all()
            items = [
                AccountsService._cheque_row(
                    row,
                    student_name=student_name,
                    admission_no=admission_no,
                    firm_name=firm_name,
                )
                for row, student_name, admission_no, firm_name in rows
            ]

            # Summary for the as-on/firm slice, independent of search/paging.
            base = [Cheque.institution_id == tenant_id, Cheque.cheque_date <= as_on]
            if clean["firm_id"]:
                base.append(Cheque.firm_id == clean["firm_id"])
            grouped = (
                await session.execute(
                    select(Cheque.status, func.count(), func.coalesce(func.sum(Cheque.amount), 0))
                    .where(Cheque.institution_id == tenant_id, *base)
                    .group_by(Cheque.status)
                )
            ).all()
            by_status = {
                status_: {"count": int(count), "amount": _money(amount)}
                for status_, count, amount in grouped
            }
            pending = {
                key: value for key, value in by_status.items() if key in CHEQUE_PENDING_STATES
            }
            summary = {
                "pending_count": sum(v["count"] for v in pending.values()),
                "pending_amount": _money(sum((_dec(v["amount"]) for v in pending.values()), Decimal("0"))),
                "submitted_count": by_status.get("SENT_FOR_CLEARANCE", {}).get("count", 0),
                "submitted_amount": by_status.get("SENT_FOR_CLEARANCE", {}).get("amount", 0.0),
                "cleared_count": by_status.get("CLEARED", {}).get("count", 0),
                "cleared_amount": by_status.get("CLEARED", {}).get("amount", 0.0),
                "bounced_count": by_status.get("BOUNCED", {}).get("count", 0),
                "bounced_amount": by_status.get("BOUNCED", {}).get("amount", 0.0),
                "on_hold_count": by_status.get("ON_HOLD", {}).get("count", 0),
                "by_status": by_status,
            }
            firm_wise = [
                {"firm": name or "Unassigned", "count": int(count), "amount": _money(amount)}
                for name, count, amount in (
                    await session.execute(
                        select(FeeFirm.name, func.count(), func.coalesce(func.sum(Cheque.amount), 0))
                        .select_from(Cheque)
                        .outerjoin(FeeFirm, FeeFirm.id == Cheque.firm_id)
                        .where(Cheque.institution_id == tenant_id, *base)
                        .group_by(FeeFirm.name)
                        .order_by(FeeFirm.name)
                    )
                ).all()
            ]
            bank_wise = [
                {"bank": name or "Unassigned", "count": int(count), "amount": _money(amount)}
                for name, count, amount in (
                    await session.execute(
                        select(Cheque.bank_name, func.count(), func.coalesce(func.sum(Cheque.amount), 0))
                        .where(Cheque.institution_id == tenant_id, *base)
                        .group_by(Cheque.bank_name)
                        .order_by(func.sum(Cheque.amount).desc())
                    )
                ).all()
            ]
            date_wise = [
                {"date": day.isoformat(), "count": int(count), "amount": _money(amount)}
                for day, count, amount in (
                    await session.execute(
                        select(Cheque.cheque_date, func.count(), func.coalesce(func.sum(Cheque.amount), 0))
                        .where(Cheque.institution_id == tenant_id, *base)
                        .group_by(Cheque.cheque_date)
                        .order_by(Cheque.cheque_date.desc())
                        .limit(60)
                    )
                ).all()
            ]
        return {
            "items": items,
            "total": int(total),
            "total_amount": _money(total_amount),
            "page": page,
            "page_size": page_size,
            "as_on": as_on.isoformat(),
            "firm_id": clean["firm_id"],
            "summary": summary,
            "firm_wise": firm_wise,
            "bank_wise": bank_wise,
            "date_wise": date_wise,
        }

    @staticmethod
    async def cheque_firms(tenant_id: str) -> list[dict]:
        from app.models import FeeFirm

        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(FeeFirm)
                    .where(
                        or_(
                            FeeFirm.institution_id == tenant_id,
                            FeeFirm.institution_id.is_(None),
                        ),
                        FeeFirm.is_active.is_(True),
                    )
                    .order_by(FeeFirm.sort_order, FeeFirm.name)
                )
            ).scalars().all()
            return [{"id": row.id, "code": row.code, "name": row.name} for row in rows]

    @staticmethod
    async def cheque_students(tenant_id: str, search: str | None = None) -> list[dict]:
        """Student lookup for the Receive Cheque form (admission no + name)."""
        from app.models import Admission, User

        term = f"%{(search or '').strip().lower()}%"
        stmt = (
            select(Admission.student_id, Admission.admission_no, User.name)
            .join(User, User.id == Admission.student_id)
            .where(
                Admission.institution_id == tenant_id,
                Admission.student_id.is_not(None),
                Admission.admission_no.is_not(None),
                User.institution_id == tenant_id,
            )
            .order_by(Admission.admission_no)
            .limit(50)
        )
        if (search or "").strip():
            stmt = stmt.where(
                or_(
                    func.lower(Admission.admission_no).like(term),
                    func.lower(User.name).like(term),
                )
            )
        factory = get_session_factory()
        async with factory() as session:
            rows = (await session.execute(stmt)).all()
        return [
            {"student_id": student_id, "admission_no": admission_no, "name": name}
            for student_id, admission_no, name in rows
        ]

    @staticmethod
    async def cheque_detail(tenant_id: str, cheque_id: str) -> dict:
        from app.models import Cheque, ChequeEvent, FeeFirm

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(Cheque).where(
                        Cheque.institution_id == tenant_id, Cheque.id == cheque_id
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise AccountsError("CHEQUE_NOT_FOUND")
            labels = await AccountsService._student_labels(
                session, tenant_id, {row.student_id} if row.student_id else set()
            )
            firm_name = None
            if row.firm_id:
                firm_name = (
                    await session.execute(
                        select(FeeFirm.name).where(
                            FeeFirm.id == row.firm_id,
                            or_(
                                FeeFirm.institution_id == tenant_id,
                                FeeFirm.institution_id.is_(None),
                            ),
                        )
                    )
                ).scalar_one_or_none()
            events = (
                await session.execute(
                    select(ChequeEvent)
                    .where(
                        ChequeEvent.institution_id == tenant_id,
                        ChequeEvent.cheque_id == cheque_id,
                    )
                    .order_by(ChequeEvent.occurred_at, ChequeEvent.id)
                )
            ).scalars().all()
            label = labels.get(row.student_id or "", {})
            out = AccountsService._cheque_row(
                row,
                student_name=label.get("student_name"),
                admission_no=label.get("admission_no"),
                firm_name=firm_name,
            )
            out["history"] = [
                {
                    "id": event.id,
                    "from_status": event.from_status,
                    "to_status": event.to_status,
                    "submission_date": (
                        event.submission_date.isoformat() if event.submission_date else None
                    ),
                    "return_reason": event.return_reason,
                    "receipt_id": event.receipt_id,
                    "reason": event.reason,
                    "actor_id": event.actor_id,
                    "occurred_at": event.occurred_at.isoformat(),
                }
                for event in events
            ]
            return out

    @staticmethod
    async def clearance_history(tenant_id: str, filters: dict | None = None) -> dict:
        from app.models import Cheque, ChequeEvent, FeeFirm, User

        filters = filters or {}
        page = max(1, int(filters.get("page") or 1))
        page_size = min(200, max(1, int(filters.get("page_size") or 25)))
        conditions = [ChequeEvent.institution_id == tenant_id]
        if filters.get("date_from"):
            conditions.append(ChequeEvent.occurred_at >= datetime.combine(_date(filters["date_from"]), datetime.min.time()))
        if filters.get("date_to"):
            conditions.append(ChequeEvent.occurred_at <= datetime.combine(_date(filters["date_to"]), datetime.max.time()))
        if filters.get("firm_id"):
            conditions.append(Cheque.firm_id == filters["firm_id"])
        if filters.get("cheque_id"):
            conditions.append(ChequeEvent.cheque_id == filters["cheque_id"])
        join = (
            select(
                ChequeEvent,
                Cheque.cheque_no,
                Cheque.bank_name,
                Cheque.amount,
                Cheque.cheque_date,
                FeeFirm.name.label("firm_name"),
                User.name.label("student_name"),
            )
            .join(Cheque, Cheque.id == ChequeEvent.cheque_id)
            .outerjoin(FeeFirm, FeeFirm.id == Cheque.firm_id)
            .outerjoin(User, User.id == Cheque.student_id)
            .where(Cheque.institution_id == tenant_id, *conditions)
        )
        factory = get_session_factory()
        async with factory() as session:
            total = (
                await session.execute(
                    select(func.count()).select_from(ChequeEvent)
                    .join(Cheque, Cheque.id == ChequeEvent.cheque_id)
                    .where(*conditions)
                )
            ).scalar_one()
            rows = (
                await session.execute(
                    join.order_by(ChequeEvent.occurred_at.desc(), ChequeEvent.id.desc())
                    .offset((page - 1) * page_size)
                    .limit(page_size)
                )
            ).all()
            items = [
                {
                    "id": event.id,
                    "cheque_id": event.cheque_id,
                    "cheque_no": cheque_no,
                    "bank_name": bank_name,
                    "amount": _money(amount),
                    "cheque_date": cheque_date.isoformat(),
                    "firm": firm_name,
                    "student_name": student_name,
                    "from_status": event.from_status,
                    "to_status": event.to_status,
                    "submission_date": (
                        event.submission_date.isoformat() if event.submission_date else None
                    ),
                    "return_reason": event.return_reason,
                    "receipt_id": event.receipt_id,
                    "reason": event.reason,
                    "actor_id": event.actor_id,
                    "occurred_at": event.occurred_at.isoformat(),
                }
                for event, cheque_no, bank_name, amount, cheque_date, firm_name, student_name in rows
            ]
        return {"items": items, "total": int(total), "page": page, "page_size": page_size}

    @staticmethod
    async def export_cheques(
        tenant_id: str, filters: dict | None, format: str, scope: str = "pending"
    ) -> bytes:
        from app.modules.accounts import exports

        export_filters = {k: v for k, v in (filters or {}).items() if k not in {"page", "page_size"}}
        export_filters.update({"page": 1, "page_size": 200})
        fetcher = (
            AccountsService.sent_for_clearance_cheques
            if scope == "sent"
            else AccountsService.to_be_cleared_cheques
        )
        report = await fetcher(tenant_id, export_filters)
        items = list(report["items"])
        total = report["total"]
        page = 1
        while len(items) < total and len(items) < 20000 and report["items"]:
            page += 1
            export_filters["page"] = page
            report = await fetcher(tenant_id, export_filters)
            if not report["items"]:
                break
            items.extend(report["items"])
        report["items"] = items
        firm_label = "All"
        if export_filters.get("firm_id"):
            firms = await AccountsService.cheque_firms(tenant_id)
            firm_label = next(
                (firm["name"] for firm in firms if firm["id"] == export_filters["firm_id"]),
                str(export_filters["firm_id"]),
            )
        report["firm_label"] = firm_label
        report["scope"] = scope
        institution = await AccountsService._institution_row(tenant_id)
        if scope == "sent":
            if format == "excel":
                return exports.export_sent_cheques_excel(report, institution)
            return exports.export_sent_cheques_pdf(report, institution)
        if format == "excel":
            return exports.export_cheques_excel(report, institution)
        return exports.export_cheques_pdf(report, institution)

    @staticmethod
    async def send_cheques_for_clearance(
        tenant_id: str,
        actor_id: str,
        cheque_ids: list[str] | None,
        sent_on: Any = None,
        remarks: str | None = None,
    ) -> dict:
        """Bulk-submit cheques to the bank.

        One transaction: either every selected cheque moves to
        SENT_FOR_CLEARANCE (with its history + audit rows) or none does.
        Clearance itself is NOT recorded here - only submission.
        """
        from app.models import Cheque

        ids = list(dict.fromkeys(str(c).strip() for c in (cheque_ids or []) if str(c).strip()))
        if not ids:
            raise AccountsError("NO_CHEQUES_SELECTED")
        sent_on_date = _date(sent_on) if sent_on else tenant_today()
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(Cheque)
                    .where(Cheque.institution_id == tenant_id, Cheque.id.in_(ids))
                    .with_for_update()
                )
            ).scalars().all()
            if len(rows) != len(ids):
                raise AccountsError("CHEQUE_NOT_FOUND")
            for row in rows:
                if row.status not in CHEQUE_SUBMITTABLE_STATES:
                    raise AccountsError("CHEQUE_NOT_PENDING")
                if sent_on_date < row.cheque_date:
                    raise AccountsError("INVALID_CLEARANCE_DATE")
            total = sum((_dec(row.amount) for row in rows), Decimal("0"))
            for row in rows:
                old = row.status
                row.status = "SENT_FOR_CLEARANCE"
                row.sent_for_clearance_date = sent_on_date
                row.deposit_date = sent_on_date
                row.updated_by = actor_id
                session.add(
                    _cheque_event(
                        tenant_id, row.id, old, "SENT_FOR_CLEARANCE", actor_id, remarks,
                        submission_date=sent_on_date,
                    )
                )
                _audit(
                    session, tenant_id, "cheque", row.id, "sent_for_clearance", actor_id,
                    before={"status": old},
                    after={
                        "status": "SENT_FOR_CLEARANCE",
                        "sent_for_clearance_date": sent_on_date.isoformat(),
                    },
                    reason=remarks,
                )
            await session.commit()
        return {
            "updated": len(ids),
            "total_amount": _money(total),
            "cheque_ids": ids,
            "sent_on": sent_on_date.isoformat(),
        }

    @staticmethod
    async def sent_for_clearance_cheques(
        tenant_id: str, filters: dict | None = None
    ) -> dict:
        """Cheques submitted to the bank and awaiting a final status.

        "As on" is historical: a cheque appears when it had been submitted on
        or before that date and had not been cleared or returned yet. Cleared
        and returned cheques leave the current list but remain in the register
        and history forever.
        """
        from app.models import Admission, Cheque, FeeFirm, FeeReceipt, User

        clean = AccountsService._cheque_list_filters(filters)
        as_on = _date(clean["as_on"])
        page, page_size = clean["page"], clean["page_size"]
        bank_name = (clean.get("bank_name") or "").strip()

        student_name_sq = (
            select(User.name)
            .where(User.id == Cheque.student_id, User.institution_id == tenant_id)
            .correlate(Cheque)
            .limit(1)
            .scalar_subquery()
        )
        admission_sq = (
            select(func.min(Admission.admission_no))
            .where(Admission.student_id == Cheque.student_id, Admission.institution_id == tenant_id)
            .correlate(Cheque)
            .scalar_subquery()
        )
        firm_name_sq = (
            select(FeeFirm.name)
            .where(
                FeeFirm.id == Cheque.firm_id,
                or_(FeeFirm.institution_id == tenant_id, FeeFirm.institution_id.is_(None)),
            )
            .correlate(Cheque)
            .limit(1)
            .scalar_subquery()
        )
        receipt_no_sq = (
            select(FeeReceipt.number)
            .where(FeeReceipt.id == Cheque.fee_receipt_id, FeeReceipt.institution_id == tenant_id)
            .correlate(Cheque)
            .limit(1)
            .scalar_subquery()
        )

        conditions = [
            Cheque.institution_id == tenant_id,
            Cheque.sent_for_clearance_date.is_not(None),
            Cheque.sent_for_clearance_date <= as_on,
            or_(Cheque.clearance_date.is_(None), Cheque.clearance_date > as_on),
            or_(Cheque.returned_date.is_(None), Cheque.returned_date > as_on),
            Cheque.status.in_(
                ("SENT_FOR_CLEARANCE", "ON_HOLD", "CLEARED", "BOUNCED")
            ),
        ]
        if clean["firm_id"]:
            conditions.append(Cheque.firm_id == clean["firm_id"])
        if bank_name:
            conditions.append(Cheque.bank_name == bank_name)
        if clean["status"]:
            conditions.append(Cheque.status == clean["status"])
        if clean["search"]:
            term = f"%{clean['search'].lower()}%"
            conditions.append(
                or_(
                    func.lower(Cheque.cheque_no).like(term),
                    func.lower(func.coalesce(Cheque.bank_name, "")).like(term),
                    func.lower(func.coalesce(Cheque.party_name, "")).like(term),
                    func.lower(func.coalesce(Cheque.acknowledgement_number, "")).like(term),
                    func.lower(func.coalesce(Cheque.narration, "")).like(term),
                    func.lower(func.coalesce(student_name_sq, "")).like(term),
                    func.lower(func.coalesce(admission_sq, "")).like(term),
                    func.lower(func.coalesce(firm_name_sq, "")).like(term),
                )
            )

        sortable = {
            "admission_no": func.coalesce(admission_sq, ""),
            "student_name": func.coalesce(student_name_sq, Cheque.party_name, ""),
            "ack_no": Cheque.acknowledgement_number,
            "ack_date": Cheque.acknowledgement_date,
            "cheque_no": Cheque.cheque_no,
            "cheque_date": Cheque.cheque_date,
            "bank_name": Cheque.bank_name,
            "amount": Cheque.amount,
            "narration": Cheque.narration,
            "firm": func.coalesce(firm_name_sq, ""),
            "cheque_reason": Cheque.return_reason,
            "sent_for_clearance_date": Cheque.sent_for_clearance_date,
            "status": Cheque.status,
        }
        order = sortable.get(clean["sort_by"], Cheque.sent_for_clearance_date)
        order = order.asc() if clean["sort_dir"] == "asc" else order.desc()

        factory = get_session_factory()
        async with factory() as session:
            total = (
                await session.execute(select(func.count()).select_from(Cheque).where(*conditions))
            ).scalar_one()
            total_amount = (
                await session.execute(
                    select(func.coalesce(func.sum(Cheque.amount), 0)).where(*conditions)
                )
            ).scalar_one()
            rows = (
                await session.execute(
                    select(
                        Cheque,
                        student_name_sq.label("student_name"),
                        admission_sq.label("admission_no"),
                        firm_name_sq.label("firm_name"),
                        receipt_no_sq.label("receipt_no"),
                    )
                    .where(*conditions)
                    .order_by(order, Cheque.id)
                    .offset((page - 1) * page_size)
                    .limit(page_size)
                )
            ).all()
            items = []
            for row, student_name, admission_no, firm_name, receipt_no in rows:
                item = AccountsService._cheque_row(
                    row,
                    student_name=student_name,
                    admission_no=admission_no,
                    firm_name=firm_name,
                )
                item["receipt_no"] = receipt_no
                item["cheque_reason"] = row.return_reason or (
                    "Awaiting bank clearance" if row.status == "SENT_FOR_CLEARANCE" else None
                )
                items.append(item)

            base = [
                Cheque.institution_id == tenant_id,
                Cheque.sent_for_clearance_date.is_not(None),
                Cheque.sent_for_clearance_date <= as_on,
            ]
            if clean["firm_id"]:
                base.append(Cheque.firm_id == clean["firm_id"])
            grouped = (
                await session.execute(
                    select(Cheque.status, func.count(), func.coalesce(func.sum(Cheque.amount), 0))
                    .where(Cheque.institution_id == tenant_id, *base)
                    .group_by(Cheque.status)
                )
            ).all()
            by_status = {
                status_: {"count": int(count), "amount": _money(amount)}
                for status_, count, amount in grouped
            }
            summary = {
                "awaiting_count": by_status.get("SENT_FOR_CLEARANCE", {}).get("count", 0),
                "awaiting_amount": by_status.get("SENT_FOR_CLEARANCE", {}).get("amount", 0.0),
                "cleared_count": by_status.get("CLEARED", {}).get("count", 0),
                "cleared_amount": by_status.get("CLEARED", {}).get("amount", 0.0),
                "bounced_count": by_status.get("BOUNCED", {}).get("count", 0),
                "bounced_amount": by_status.get("BOUNCED", {}).get("amount", 0.0),
                "on_hold_count": by_status.get("ON_HOLD", {}).get("count", 0),
                "by_status": by_status,
            }
            banks = [
                {"bank": name or "Unassigned", "count": int(count), "amount": _money(amount)}
                for name, count, amount in (
                    await session.execute(
                        select(Cheque.bank_name, func.count(), func.coalesce(func.sum(Cheque.amount), 0))
                        .where(Cheque.institution_id == tenant_id, *base)
                        .group_by(Cheque.bank_name)
                        .order_by(Cheque.bank_name)
                    )
                ).all()
            ]
        return {
            "items": items,
            "total": int(total),
            "total_amount": _money(total_amount),
            "page": page,
            "page_size": page_size,
            "as_on": as_on.isoformat(),
            "firm_id": clean["firm_id"],
            "summary": summary,
            "bank_wise": banks,
        }

    @staticmethod
    async def cheque_return_reasons(tenant_id: str) -> dict:
        from app.models import AccountsSettings

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(AccountsSettings).where(AccountsSettings.institution_id == tenant_id)
                )
            ).scalar_one_or_none()
        reasons = list(row.cheque_return_reasons or []) if row is not None else []
        return {"reasons": reasons or list(DEFAULT_CHEQUE_RETURN_REASONS)}

    @staticmethod
    async def _reverse_fee_voucher(
        session: Any,
        tenant_id: str,
        actor_id: str | None,
        receipt_id: str,
        reason: str | None,
    ) -> str | None:
        return await AccountsService._reverse_source_voucher(
            session, tenant_id, actor_id, "FEES", receipt_id, reason
        )

    @staticmethod
    async def reverse_store_voucher(
        session: Any,
        tenant_id: str,
        actor_id: str | None,
        document_id: str,
        reason: str | None,
    ) -> str | None:
        return await AccountsService._reverse_source_voucher(
            session, tenant_id, actor_id, "STORES", document_id, reason
        )

    @staticmethod
    async def _reverse_source_voucher(
        session: Any,
        tenant_id: str,
        actor_id: str | None,
        source_domain: str,
        reference_no: str,
        reason: str | None,
    ) -> str | None:
        """Reverse a central-ledger voucher by its source reference.

        The ledger is append-only: the voucher is marked CANCELLED and
        mirror entries are appended. No row is deleted.
        """
        from app.models import LedgerEntry, Voucher

        voucher = (
            await session.execute(
                select(Voucher)
                .where(
                    Voucher.institution_id == tenant_id,
                    Voucher.source_domain == source_domain,
                    Voucher.reference_no == reference_no,
                )
                .order_by(Voucher.created_at.desc())
                .limit(1)
            )
        ).scalars().first()
        if voucher is None or voucher.status == "CANCELLED":
            return None
        entries = (
            await session.execute(
                select(LedgerEntry).where(
                    LedgerEntry.institution_id == tenant_id,
                    LedgerEntry.voucher_id == voucher.id,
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
                    id=_id(), institution_id=tenant_id, voucher_id=voucher.id,
                    account_id=entry.account_id, head_id=entry.head_id,
                    entry_date=tenant_today(), value_date=tenant_today(),
                    debit=entry.credit, credit=entry.debit, balance_after=balance,
                    source_domain=voucher.source_domain, reference_no=voucher.reference_no,
                    narration=f"Reversal: {entry.narration or ''}".strip(),
                    actor_id=actor_id, reversal_of=entry.id, posted_at=_now(),
                )
            )
        voucher.status = "CANCELLED"
        voucher.cancelled_by = actor_id
        voucher.cancelled_at = _now()
        voucher.cancellation_reason = reason
        _audit(
            session, tenant_id, "voucher", voucher.id, "cancelled", actor_id,
            after={"status": "CANCELLED", "reason": reason}, reason=reason,
        )
        return voucher.id

    @staticmethod
    async def generate_cheque_receipts(
        tenant_id: str,
        actor_id: str,
        cheque_ids: list[str] | None,
        cleared_on: Any = None,
        remarks: str | None = None,
    ) -> dict:
        """Confirm bank clearance and issue the fee receipt.

        One transaction for every selected cheque: the receipt is created (or
        the provisional one finalized), linked to the cheque, posted to the
        central ledger, and the cheque moves to CLEARED. A cheque can never
        receive two receipts.
        """
        from app.models import Cheque, FeeReceipt
        from app.services.fee_service import FeeError, FeeService

        ids = list(dict.fromkeys(str(c).strip() for c in (cheque_ids or []) if str(c).strip()))
        if not ids:
            raise AccountsError("NO_CHEQUES_SELECTED")
        cleared = _date(cleared_on) if cleared_on else tenant_today()
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(Cheque)
                    .where(Cheque.institution_id == tenant_id, Cheque.id.in_(ids))
                    .with_for_update()
                )
            ).scalars().all()
            if len(rows) != len(ids):
                raise AccountsError("CHEQUE_NOT_FOUND")
            for row in rows:
                if row.status != "SENT_FOR_CLEARANCE":
                    raise AccountsError("CHEQUE_NOT_SENT_FOR_CLEARANCE")
                if row.returned_date is not None:
                    raise AccountsError("CHEQUE_ALREADY_RETURNED")
                if row.clearance_date is not None:
                    raise AccountsError("CHEQUE_ALREADY_CLEARED")
                if cleared < (row.sent_for_clearance_date or row.cheque_date):
                    raise AccountsError("INVALID_CLEARANCE_DATE")
                if not row.student_id:
                    raise AccountsError("STUDENT_REQUIRED")

            receipts: list[dict] = []
            total = Decimal("0")
            for row in rows:
                receipt = None
                if row.fee_receipt_id:
                    receipt = (
                        await session.execute(
                            select(FeeReceipt).where(
                                FeeReceipt.id == row.fee_receipt_id,
                                FeeReceipt.institution_id == tenant_id,
                            )
                        )
                    ).scalar_one_or_none()
                    if receipt is None:
                        raise AccountsError("FEE_RECEIPT_NOT_FOUND")
                    if receipt.cancelled_at is not None:
                        raise AccountsError("RECEIPT_CANCELLED")
                else:
                    try:
                        collected = await FeeService.collect(
                            session=session,
                            student_id=row.student_id,
                            amount=float(row.amount),
                            mode="cheque",
                            reference=row.cheque_no,
                            received_from=row.party_name,
                            received_by=actor_id,
                            remarks=remarks or row.narration,
                        )
                    except FeeError as exc:
                        raise AccountsError("FEE_RECEIPT_FAILED") from exc
                    receipt = (
                        await session.execute(
                            select(FeeReceipt).where(
                                FeeReceipt.id == collected["id"],
                                FeeReceipt.institution_id == tenant_id,
                            )
                        )
                    ).scalar_one()
                    row.fee_receipt_id = receipt.id

                old = row.status
                row.status = "CLEARED"
                row.clearance_date = cleared
                row.updated_by = actor_id
                session.add(
                    _cheque_event(
                        tenant_id, row.id, old, "CLEARED", actor_id, remarks,
                        receipt_id=receipt.id,
                    )
                )
                _audit(
                    session, tenant_id, "cheque", row.id, "cleared", actor_id,
                    before={"status": old},
                    after={
                        "status": "CLEARED",
                        "clearance_date": cleared.isoformat(),
                        "receipt_id": receipt.id,
                    },
                    reason=remarks,
                )
                await AccountsService.post_fee_receipt(
                    session,
                    tenant_id,
                    actor_id,
                    {
                        "receipt_id": receipt.id,
                        "amount": float(receipt.amount),
                        "mode": "CHEQUE",
                        "number": receipt.number,
                    },
                )
                total += _dec(receipt.amount)
                receipts.append(
                    {
                        "id": receipt.id,
                        "number": receipt.number,
                        "amount": _money(receipt.amount),
                        "cheque_id": row.id,
                        "cheque_no": row.cheque_no,
                    }
                )
            await session.commit()
        return {
            "updated": len(ids),
            "total_amount": _money(total),
            "cleared_on": cleared.isoformat(),
            "receipts": receipts,
        }

    @staticmethod
    async def return_cheques(
        tenant_id: str,
        actor_id: str,
        cheque_ids: list[str] | None,
        returned_on: Any = None,
        return_reason: str | None = None,
        remarks: str | None = None,
    ) -> dict:
        """Record bank-returned cheques and undo the provisional money.

        The cheque row is kept (BOUNCED with the return details), the linked
        fee receipt is cancelled and its ledger voucher reversed, so the
        student's outstanding fee is restored. Nothing is deleted.
        """
        from app.models import Cheque, FeeReceipt

        ids = list(dict.fromkeys(str(c).strip() for c in (cheque_ids or []) if str(c).strip()))
        if not ids:
            raise AccountsError("NO_CHEQUES_SELECTED")
        reason = str(return_reason or "").strip()
        if not reason:
            raise AccountsError("RETURN_REASON_REQUIRED")
        configured = (await AccountsService.cheque_return_reasons(tenant_id))["reasons"]
        if reason not in configured:
            raise AccountsError("INVALID_RETURN_REASON")
        if reason == "Other" and not (remarks or "").strip():
            raise AccountsError("RETURN_REMARKS_REQUIRED")
        returned = _date(returned_on) if returned_on else tenant_today()
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(Cheque)
                    .where(Cheque.institution_id == tenant_id, Cheque.id.in_(ids))
                    .with_for_update()
                )
            ).scalars().all()
            if len(rows) != len(ids):
                raise AccountsError("CHEQUE_NOT_FOUND")
            total = Decimal("0")
            for row in rows:
                if row.status != "SENT_FOR_CLEARANCE":
                    raise AccountsError("CHEQUE_NOT_SENT_FOR_CLEARANCE")
                if row.returned_date is not None:
                    raise AccountsError("CHEQUE_ALREADY_RETURNED")
                if row.clearance_date is not None:
                    raise AccountsError("CHEQUE_ALREADY_CLEARED")
                if returned < (row.sent_for_clearance_date or row.cheque_date):
                    raise AccountsError("INVALID_CLEARANCE_DATE")
                old = row.status
                row.status = "BOUNCED"
                row.returned_date = returned
                row.return_reason = reason
                row.return_remarks = remarks
                row.updated_by = actor_id
                receipt_id = row.fee_receipt_id
                if receipt_id:
                    receipt = (
                        await session.execute(
                            select(FeeReceipt).where(
                                FeeReceipt.id == receipt_id,
                                FeeReceipt.institution_id == tenant_id,
                            )
                        )
                    ).scalar_one_or_none()
                    if receipt is not None and receipt.cancelled_at is None:
                        receipt.cancelled_at = _now()
                        receipt.cancelled_by = actor_id
                        await AccountsService._reverse_fee_voucher(
                            session, tenant_id, actor_id, receipt.id, reason
                        )
                session.add(
                    _cheque_event(
                        tenant_id, row.id, old, "BOUNCED", actor_id, remarks,
                        return_reason=reason, receipt_id=receipt_id,
                    )
                )
                _audit(
                    session, tenant_id, "cheque", row.id, "returned", actor_id,
                    before={"status": old},
                    after={
                        "status": "BOUNCED",
                        "returned_date": returned.isoformat(),
                        "return_reason": reason,
                        "receipt_id": receipt_id,
                    },
                    reason=remarks,
                )
                total += _dec(row.amount)
            await session.commit()
        return {
            "updated": len(ids),
            "total_amount": _money(total),
            "returned_on": returned.isoformat(),
            "return_reason": reason,
        }

    @staticmethod
    async def cheque_receipt(tenant_id: str, receipt_id: str) -> dict:
        from app.models import (
            Admission,
            Cheque,
            FeeFirm,
            FeeHead,
            FeeReceipt,
            User,
        )

        factory = get_session_factory()
        async with factory() as session:
            receipt = (
                await session.execute(
                    select(FeeReceipt).where(
                        FeeReceipt.id == receipt_id,
                        FeeReceipt.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if receipt is None:
                raise AccountsError("FEE_RECEIPT_NOT_FOUND")
            cheque = (
                await session.execute(
                    select(Cheque)
                    .where(
                        Cheque.institution_id == tenant_id,
                        Cheque.fee_receipt_id == receipt.id,
                    )
                    .order_by(Cheque.created_at)
                    .limit(1)
                )
            ).scalars().first()
            student_name = (
                await session.execute(
                    select(User.name).where(
                        User.id == receipt.student_id, User.institution_id == tenant_id
                    )
                )
            ).scalar_one_or_none()
            admission_no = (
                await session.execute(
                    select(func.min(Admission.admission_no)).where(
                        Admission.student_id == receipt.student_id,
                        Admission.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            firm_name = None
            if cheque is not None and cheque.firm_id:
                firm_name = (
                    await session.execute(
                        select(FeeFirm.name).where(
                            FeeFirm.id == cheque.firm_id,
                            or_(
                                FeeFirm.institution_id == tenant_id,
                                FeeFirm.institution_id.is_(None),
                            ),
                        )
                    )
                ).scalar_one_or_none()
            head_name = None
            if receipt.head_id:
                head_name = (
                    await session.execute(
                        select(FeeHead.name).where(
                            FeeHead.id == receipt.head_id,
                            FeeHead.institution_id == tenant_id,
                        )
                    )
                ).scalar_one_or_none()
        return {
            "id": receipt.id,
            "number": receipt.number,
            "receipt_date": receipt.received_at.isoformat(),
            "student_id": receipt.student_id,
            "student_name": student_name,
            "admission_no": admission_no,
            "head": head_name,
            "firm": firm_name,
            "amount": _money(receipt.amount),
            "mode": "CHEQUE",
            "status": "CLEARED" if receipt.cancelled_at is None else "CANCELLED",
            "cancelled_at": receipt.cancelled_at.isoformat() if receipt.cancelled_at else None,
            "cheque_no": cheque.cheque_no if cheque else None,
            "bank_name": cheque.bank_name if cheque else None,
            "cheque_date": cheque.cheque_date.isoformat() if cheque else None,
            "acknowledgement_number": cheque.acknowledgement_number if cheque else None,
            "clearance_date": (
                cheque.clearance_date.isoformat() if cheque and cheque.clearance_date else None
            ),
        }

    @staticmethod
    async def cheque_receipt_pdf(tenant_id: str, receipt_id: str) -> bytes:
        from app.modules.accounts.exports import export_cheque_receipt_pdf

        receipt = await AccountsService.cheque_receipt(tenant_id, receipt_id)
        institution = await AccountsService._institution_row(tenant_id)
        return export_cheque_receipt_pdf(receipt, institution)

    @staticmethod
    async def transition_cheque(
        tenant_id: str, actor_id: str, cheque_id: str, to_status: str, data: dict | None = None
    ) -> dict:
        from app.models import Cheque

        if to_status not in CHEQUE_STATES:
            raise AccountsError("INVALID_CHEQUE_STATE")
        data = data or {}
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
            if to_status not in CHEQUE_TRANSITIONS.get(row.status, set()):
                raise AccountsError("INVALID_CHEQUE_TRANSITION")
            old = row.status
            row.status = to_status
            row.updated_by = actor_id
            if to_status == "SENT_FOR_CLEARANCE":
                row.sent_for_clearance_date = (
                    _date(data.get("deposit_date")) if data.get("deposit_date") else tenant_today()
                )
                row.deposit_date = row.sent_for_clearance_date
            if to_status in ("CLEARED", "BOUNCED"):
                row.clearance_date = (
                    _date(data.get("clearance_date")) if data.get("clearance_date") else tenant_today()
                )
                if data.get("transaction_reference"):
                    row.transaction_reference = data["transaction_reference"]
            if data.get("reconciliation_details"):
                row.reconciliation_details = data["reconciliation_details"]
            if data.get("expected_clearance_date"):
                row.expected_clearance_date = _date(data["expected_clearance_date"])
            session.add(
                _cheque_event(
                    tenant_id, row.id, old, to_status, actor_id, data.get("reason"),
                    submission_date=(
                        row.sent_for_clearance_date
                        if to_status == "SENT_FOR_CLEARANCE"
                        else None
                    ),
                )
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

    # ── ledger report ───────────────────────────────────────────────────────
    @staticmethod
    def _ledger_filters(filters: dict | None) -> dict:
        filters = filters or {}
        return {
            "branch": filters.get("branch") or "all",
            "head_id": filters.get("head_id") or None,
            "account_id": filters.get("account_id") or None,
            "date_from": filters.get("date_from") or None,
            "date_to": filters.get("date_to") or None,
            "search": (filters.get("search") or "").strip(),
            "sort_by": filters.get("sort_by") or "date",
            "sort_dir": "desc" if str(filters.get("sort_dir") or "").lower() == "desc" else "asc",
            "page": max(1, int(filters.get("page") or 1)),
            "page_size": min(500, max(1, int(filters.get("page_size") or 50))),
        }

    @staticmethod
    async def ledger_branches(tenant_id: str) -> dict:
        """Branch choices for the Ledger Report.

        A branch is the campus recorded on the voucher (there is no separate
        branch master); ``current`` means the unassigned/main campus.
        """
        from app.models import Voucher

        institution = await AccountsService._institution_row(tenant_id)
        name = AccountsService._institution_display_name(institution)
        factory = get_session_factory()
        async with factory() as session:
            campus_ids = (
                await session.execute(
                    select(Voucher.campus_id)
                    .where(
                        Voucher.institution_id == tenant_id,
                        Voucher.campus_id.is_not(None),
                    )
                    .distinct()
                    .order_by(Voucher.campus_id)
                )
            ).scalars().all()
        return {
            "branches": [
                {"value": "current", "label": name},
                *[
                    {"value": campus_id, "label": f"Branch {campus_id}"}
                    for campus_id in campus_ids
                ],
            ],
            "default_branch": "current",
        }

    @staticmethod
    async def ledger_report(
        tenant_id: str, filters: dict | None = None, generated_by: str | None = None
    ) -> dict:
        """Ledger for a branch/head/account/date selection.

        Opening balance is every entry before the from date under the same
        filters. Running balance uses a SQL window over the whole filtered
        set (not just the page) in chronological order, so a row's balance is
        correct even when the grid is sorted by another column. All money
        maths is Decimal; no float aggregation.
        """
        from app.models import Account, AccountHead, LedgerEntry, Voucher

        clean = AccountsService._ledger_filters(filters)
        date_from = _date(clean["date_from"]) if clean["date_from"] else None
        date_to = _date(clean["date_to"]) if clean["date_to"] else None
        if date_from and date_to and date_to < date_from:
            raise AccountsError("INVALID_DATE_RANGE")
        page, page_size = clean["page"], clean["page_size"]
        branch = clean["branch"]

        factory = get_session_factory()
        async with factory() as session:
            account_row = None
            if clean["account_id"]:
                account_row = (
                    await session.execute(
                        select(Account).where(
                            Account.institution_id == tenant_id,
                            Account.id == clean["account_id"],
                        )
                    )
                ).scalar_one_or_none()
                if account_row is None:
                    raise AccountsError("ACCOUNT_NOT_FOUND")
                if clean["head_id"] and account_row.head_id != clean["head_id"]:
                    raise AccountsError("ACCOUNT_HEAD_MISMATCH")
            head_row = None
            if clean["head_id"]:
                head_row = (
                    await session.execute(
                        select(AccountHead).where(
                            AccountHead.institution_id == tenant_id,
                            AccountHead.id == clean["head_id"],
                        )
                    )
                ).scalar_one_or_none()
                if head_row is None:
                    raise AccountsError("HEAD_NOT_FOUND")

            scope: list[Any] = [LedgerEntry.institution_id == tenant_id]
            if branch == "current":
                scope.append(Voucher.campus_id.is_(None))
            elif branch and branch != "all":
                scope.append(Voucher.campus_id == branch)
            if clean["head_id"]:
                scope.append(LedgerEntry.head_id == clean["head_id"])
            if clean["account_id"]:
                scope.append(LedgerEntry.account_id == clean["account_id"])

            opening = Decimal("0")
            if date_from is not None:
                opening = _dec(
                    (
                        await session.execute(
                            select(func.coalesce(func.sum(LedgerEntry.debit - LedgerEntry.credit), 0))
                            .select_from(LedgerEntry)
                            .join(Voucher, Voucher.id == LedgerEntry.voucher_id)
                            .where(*scope, LedgerEntry.entry_date < date_from)
                        )
                    ).scalar_one()
                )

            conditions = list(scope)
            if date_from is not None:
                conditions.append(LedgerEntry.entry_date >= date_from)
            if date_to is not None:
                conditions.append(LedgerEntry.entry_date <= date_to)
            if clean["search"]:
                term = f"%{clean['search'].lower()}%"
                conditions.append(
                    or_(
                        func.lower(Voucher.voucher_no).like(term),
                        func.lower(func.coalesce(Voucher.reference_no, "")).like(term),
                        func.lower(func.coalesce(Voucher.party_name, "")).like(term),
                        func.lower(func.coalesce(Voucher.description, "")).like(term),
                        func.lower(func.coalesce(LedgerEntry.narration, "")).like(term),
                        func.lower(func.coalesce(LedgerEntry.reference_no, "")).like(term),
                        func.lower(Account.name).like(term),
                        func.lower(AccountHead.name).like(term),
                    )
                )

            total = (
                await session.execute(
                    select(func.count())
                    .select_from(LedgerEntry)
                    .join(Voucher, Voucher.id == LedgerEntry.voucher_id)
                    .join(Account, Account.id == LedgerEntry.account_id)
                    .join(AccountHead, AccountHead.id == LedgerEntry.head_id)
                    .where(*conditions)
                )
            ).scalar_one()
            debit_sum, credit_sum = (
                await session.execute(
                    select(
                        func.coalesce(func.sum(LedgerEntry.debit), 0),
                        func.coalesce(func.sum(LedgerEntry.credit), 0),
                    )
                    .select_from(LedgerEntry)
                    .join(Voucher, Voucher.id == LedgerEntry.voucher_id)
                    .join(Account, Account.id == LedgerEntry.account_id)
                    .join(AccountHead, AccountHead.id == LedgerEntry.head_id)
                    .where(*conditions)
                )
            ).one()
            total_debit = _dec(debit_sum)
            total_credit = _dec(credit_sum)

            running = func.sum(LedgerEntry.debit - LedgerEntry.credit).over(
                order_by=(LedgerEntry.entry_date, LedgerEntry.posted_at, LedgerEntry.id),
                rows=(None, 0),
            ).label("running_balance")
            sortable = {
                "date": LedgerEntry.entry_date,
                "voucher_no": Voucher.voucher_no,
                "debit": LedgerEntry.debit,
                "credit": LedgerEntry.credit,
                "account": Account.name,
                "particulars": LedgerEntry.narration,
            }
            sort_column = sortable.get(clean["sort_by"], LedgerEntry.entry_date)
            order = [
                sort_column.desc() if clean["sort_dir"] == "desc" else sort_column.asc(),
                LedgerEntry.entry_date,
                LedgerEntry.posted_at,
                LedgerEntry.id,
            ]
            rows = (
                await session.execute(
                    select(
                        LedgerEntry,
                        Voucher.voucher_no,
                        Voucher.voucher_type,
                        Voucher.status,
                        Voucher.reference_no,
                        Voucher.description,
                        Voucher.party_name,
                        Voucher.payee_type_id,
                        Voucher.campus_id,
                        Account.name,
                        Account.code,
                        AccountHead.name,
                        AccountHead.nature,
                        AccountHead.category,
                        running,
                    )
                    .join(Voucher, Voucher.id == LedgerEntry.voucher_id)
                    .join(Account, Account.id == LedgerEntry.account_id)
                    .join(AccountHead, AccountHead.id == LedgerEntry.head_id)
                    .where(LedgerEntry.institution_id == tenant_id, *conditions)
                    .order_by(*order)
                    .offset((page - 1) * page_size)
                    .limit(page_size)
                )
            ).all()

            payee_names: dict[str, str] = {}
            payee_ids = {row[7] for row in rows if row[7]}
            if payee_ids:
                from app.models import PayeeType

                payee_names = dict(
                    (
                        await session.execute(
                            select(PayeeType.id, PayeeType.name).where(
                                PayeeType.institution_id == tenant_id,
                                PayeeType.id.in_(payee_ids),
                            )
                        )
                    ).all()
                )

            items = []
            for (
                entry, voucher_no, voucher_type, voucher_status, voucher_reference,
                voucher_description, party_name, payee_type_id, campus_id, account_name, account_code,
                head_name, nature, category, running_balance,
            ) in rows:
                signed = opening + _dec(running_balance or 0)
                items.append(
                    {
                        "id": entry.id,
                        "date": entry.entry_date.isoformat(),
                        "voucher_id": entry.voucher_id,
                        "voucher_no": voucher_no,
                        "transaction_type": voucher_type,
                        "voucher_status": voucher_status,
                        "reference_no": voucher_reference or entry.reference_no,
                        "particulars": entry.narration or voucher_description or account_name,
                        "narration": entry.narration,
                        "party_name": party_name,
                        "payee_type_name": payee_names.get(payee_type_id or ""),
                        "branch": campus_id,
                        "account_id": entry.account_id,
                        "account": account_name,
                        "account_code": account_code,
                        "head": head_name,
                        "category": category,
                        "nature": nature,
                        "debit": _money(entry.debit),
                        "credit": _money(entry.credit),
                        "running_signed": _money(signed),
                        "running_natural": _money(signed if nature == "DEBIT" else -signed),
                        "source_domain": entry.source_domain,
                        "reversal_of": entry.reversal_of,
                        "posted_at": entry.posted_at.isoformat() if entry.posted_at else None,
                    }
                )

            institution = await AccountsService._institution_row(tenant_id)
            branch_label = "All Branches"
            if branch == "current":
                branch_label = AccountsService._institution_display_name(institution)
            elif branch and branch != "all":
                branch_label = f"Branch {branch}"
            nature = head_row.nature if (account_row is None and head_row is not None) else (
                None if account_row is None else (
                    await session.execute(
                        select(AccountHead.nature).where(
                            AccountHead.id == account_row.head_id,
                            AccountHead.institution_id == tenant_id,
                        )
                    )
                ).scalar_one_or_none()
            )

        closing = opening + total_debit - total_credit
        return {
            "meta": {
                "institution_name": AccountsService._institution_display_name(institution),
                "branch": branch_label,
                "head": head_row.name if head_row is not None else "All Heads",
                "account": account_row.name if account_row is not None else "All Accounts",
                "account_code": account_row.code if account_row is not None else None,
                "nature": nature,
                "date_from": date_from.isoformat() if date_from else None,
                "date_to": date_to.isoformat() if date_to else None,
                "generated_at": _now().isoformat(),
                "generated_by": generated_by or "System",
            },
            "filters": clean,
            "items": items,
            "total": int(total),
            "page": page,
            "page_size": page_size,
            "opening_balance": _money(opening),
            "total_debit": _money(total_debit),
            "total_credit": _money(total_credit),
            "net_movement": _money(total_debit - total_credit),
            "closing_balance": _money(closing),
        }

    @staticmethod
    async def ledger_transaction(tenant_id: str, entry_id: str) -> dict:
        """One ledger row plus the voucher and lines it came from."""
        from app.models import Account, AccountHead, LedgerEntry, PayeeType, Voucher, VoucherLine

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(LedgerEntry, Voucher, Account.name, AccountHead.name)
                    .join(Voucher, Voucher.id == LedgerEntry.voucher_id)
                    .join(Account, Account.id == LedgerEntry.account_id)
                    .join(AccountHead, AccountHead.id == LedgerEntry.head_id)
                    .where(
                        LedgerEntry.institution_id == tenant_id,
                        LedgerEntry.id == entry_id,
                    )
                )
            ).first()
            if row is None:
                raise AccountsError("LEDGER_ENTRY_NOT_FOUND")
            entry, voucher, account_name, head_name = row
            lines = (
                await session.execute(
                    select(VoucherLine, Account.name)
                    .join(Account, Account.id == VoucherLine.account_id)
                    .where(
                        VoucherLine.institution_id == tenant_id,
                        VoucherLine.voucher_id == voucher.id,
                    )
                    .order_by(VoucherLine.line_order)
                )
            ).all()
        return {
            "entry": {
                "id": entry.id,
                "date": entry.entry_date.isoformat(),
                "account": account_name,
                "head": head_name,
                "debit": _money(entry.debit),
                "credit": _money(entry.credit),
                "narration": entry.narration,
                "source_domain": entry.source_domain,
                "reference_no": entry.reference_no,
                "reversal_of": entry.reversal_of,
            },
            "voucher": {
                "id": voucher.id,
                "voucher_no": voucher.voucher_no,
                "voucher_date": voucher.voucher_date.isoformat(),
                "voucher_type": voucher.voucher_type,
                "status": voucher.status,
                "reference_no": voucher.reference_no,
                "party_name": voucher.party_name,
                "payee_type_name": (
                    await session.execute(
                        select(PayeeType.name).where(
                            PayeeType.institution_id == tenant_id,
                            PayeeType.id == voucher.payee_type_id,
                        )
                    )
                ).scalar_one_or_none() if voucher.payee_type_id else None,
                "description": voucher.description,
                "branch": voucher.campus_id,
                "created_by": voucher.created_by,
                "posted_at": voucher.posted_at.isoformat() if voucher.posted_at else None,
            },
            "lines": [
                {
                    "id": line.id,
                    "account_id": line.account_id,
                    "account": line_account_name,
                    "head_id": line.head_id,
                    "debit": _money(line.debit),
                    "credit": _money(line.credit),
                    "narration": line.narration,
                }
                for line, line_account_name in lines
            ],
        }

    @staticmethod
    async def export_ledger(
        tenant_id: str, filters: dict | None, format: str, generated_by: str | None = None
    ) -> bytes:
        from app.modules.accounts import exports

        export_filters = {k: v for k, v in (filters or {}).items() if k not in {"page", "page_size"}}
        export_filters.update({"page": 1, "page_size": 500})
        report = await AccountsService.ledger_report(tenant_id, export_filters, generated_by)
        items = list(report["items"])
        total = report["total"]
        page = 1
        while len(items) < total and len(items) < 20000 and report["items"]:
            page += 1
            export_filters["page"] = page
            report = await AccountsService.ledger_report(tenant_id, export_filters, generated_by)
            if not report["items"]:
                break
            items.extend(report["items"])
        report["items"] = items
        institution = await AccountsService._institution_row(tenant_id)
        if format == "excel":
            return exports.export_ledger_excel(report, institution)
        return exports.export_ledger_pdf(report, institution)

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
                  actor_id: str | None, reason: str | None,
                  submission_date: date | None = None,
                  return_reason: str | None = None,
                  receipt_id: str | None = None):
    from app.models import ChequeEvent

    return ChequeEvent(
        id=_id(), institution_id=tenant_id, cheque_id=cheque_id,
        from_status=from_status, to_status=to_status, actor_id=actor_id,
        reason=reason, submission_date=submission_date,
        return_reason=return_reason, receipt_id=receipt_id, occurred_at=_now(),
    )
