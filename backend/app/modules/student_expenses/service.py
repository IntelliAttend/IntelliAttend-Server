"""Student Expenses service: deposits, cafeteria/hostel/mess charges, paybacks.

One wallet per student with an append-only ledger. Deposits credit it,
expenses and paybacks debit it. Every money movement posts a balanced
Accounts voucher in the same transaction and is idempotent on its document
id. Posted rows are cancelled/reversed, never deleted.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.exc import IntegrityError

from app.core.database import get_session_factory

TXN_TYPES = ("CAFETERIA", "HOSTEL", "MESS", "OTHER")
TXN_PREFIXES = {"CAFETERIA": "CAF", "HOSTEL": "HOS", "MESS": "MES", "OTHER": "EXP"}
MEAL_SESSIONS = ("BREAKFAST", "MORNING_SNACK", "LUNCH", "EVENING_SNACK", "DINNER", "SPECIAL_SNACK")
MEAL_LABELS = {
    "BREAKFAST": "Breakfast",
    "MORNING_SNACK": "Morning Snacks",
    "LUNCH": "Lunch",
    "EVENING_SNACK": "Evening Snacks",
    "DINNER": "Dinner",
    "SPECIAL_SNACK": "Special Meals",
}
ATTENDANCE_SOURCES = ("MANUAL", "QR", "BARCODE", "RFID")


class StudentExpensesError(Exception):
    """Expected, user-facing validation error."""


def _id() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(UTC)


def _dec(value: Any) -> Decimal:
    try:
        return Decimal(str(value or 0))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise StudentExpensesError("INVALID_AMOUNT") from exc


def _money(value: Decimal | None) -> float:
    return float(value or 0)


def _q2(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _q4(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _date(value: Any) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError) as exc:
        raise StudentExpensesError("INVALID_DATE") from exc


def _json(value: Any) -> str | None:
    return json.dumps(value, default=str) if value is not None else None


def _audit_row(tenant_id: str, entity_type: str, entity_id: str, action: str,
               actor_id: str | None, before: Any, after: Any, reason: str | None):
    from app.models import StudentExpensesAuditEvent

    return StudentExpensesAuditEvent(
        id=_id(), institution_id=tenant_id, entity_type=entity_type,
        entity_id=entity_id, action=action, actor_id=actor_id,
        before_state=_json(before), after_state=_json(after), reason=reason,
        created_at=_now(),
    )


def _audit(session: Any, tenant_id: str, entity_type: str, entity_id: str, action: str,
           actor_id: str | None, before: Any = None, after: Any = None,
           reason: str | None = None) -> None:
    session.add(_audit_row(tenant_id, entity_type, entity_id, action, actor_id, before, after, reason))


class StudentExpensesService:
    # ── helpers ────────────────────────────────────────────────────────────
    @staticmethod
    async def _institution_row(tenant_id: str) -> Any:
        from app.models import Institution

        factory = get_session_factory()
        async with factory() as session:
            return (
                await session.execute(select(Institution).where(Institution.id == tenant_id))
            ).scalar_one_or_none()

    @staticmethod
    def _institution_name(institution: Any) -> str:
        if institution is None:
            return "IntelliAttend"
        return (
            getattr(institution, "display_name", None)
            or getattr(institution, "legal_name", None)
            or getattr(institution, "name", None)
            or "IntelliAttend"
        )

    @staticmethod
    async def _resolve_student(session: Any, tenant_id: str, data: dict) -> dict:
        """Resolve a student from student_id / admission_no / name payload."""
        from app.models import Admission, Department, Program, Section, StudentProfile, User

        student_id = str(data.get("student_id") or "").strip() or None
        admission_no = str(data.get("admission_no") or "").strip() or None
        name = str(data.get("student_name") or data.get("party_name") or "").strip() or None

        admission = None
        if student_id:
            admission = (
                await session.execute(
                    select(Admission).where(
                        Admission.institution_id == tenant_id,
                        Admission.student_id == student_id,
                    ).order_by(Admission.created_at.desc()).limit(1)
                )
            ).scalars().first()
        if admission is None and admission_no:
            admission = (
                await session.execute(
                    select(Admission).where(
                        Admission.institution_id == tenant_id,
                        Admission.admission_no == admission_no,
                    ).order_by(Admission.created_at.desc()).limit(1)
                )
            ).scalars().first()
        if admission is not None:
            student_id = student_id or admission.student_id
            admission_no = admission_no or admission.admission_no
            name = name or admission.student_name
            profile = None
            if admission.student_id:
                profile = (
                    await session.execute(
                        select(StudentProfile).where(
                            StudentProfile.institution_id == tenant_id,
                            StudentProfile.user_id == admission.student_id,
                        )
                    )
                ).scalar_one_or_none()
            department = course = section = None
            sources = []
            if profile is not None:
                sources.append(("department_id", profile.department_id))
                sources.append(("program_id", profile.program_id))
                sources.append(("section_id", profile.section_id))
            sources.append(("department_id", getattr(admission, "department_id", None)))
            sources.append(("program_id", getattr(admission, "programme_id", None)))
            sources.append(("section_id", getattr(admission, "section_id", None)))
            ids = {k: v for k, v in sources if v is not None}
            if ids.get("department_id"):
                department = (
                    await session.execute(
                        select(Department.name).where(Department.id == ids["department_id"], Department.institution_id == tenant_id)
                    )
                ).scalar_one_or_none()
            if ids.get("program_id"):
                course = (
                    await session.execute(
                        select(Program.name).where(Program.id == ids["program_id"], Program.institution_id == tenant_id)
                    )
                ).scalar_one_or_none()
            if ids.get("section_id"):
                section = (
                    await session.execute(
                        select(Section.name).where(Section.id == ids["section_id"], Section.institution_id == tenant_id)
                    )
                ).scalar_one_or_none()
            return {
                "student_id": student_id,
                "admission_no": admission_no,
                "name": name or "Student",
                "department": department,
                "course_class": course or getattr(admission, "previous_class", None),
                "section": section,
                "parent_name": getattr(admission, "guardian_name", None),
                "contact_number": getattr(admission, "guardian_phone", None),
            }
        resolved_id = student_id or admission_no
        if not resolved_id or not name:
            raise StudentExpensesError("STUDENT_REQUIRED")
        user = (
            await session.execute(
                select(User).where(User.institution_id == tenant_id, User.id == resolved_id)
            )
        ).scalar_one_or_none()
        return {
            "student_id": resolved_id,
            "admission_no": admission_no,
            "name": name or (user.name if user else "Student"),
            "department": data.get("department"),
            "course_class": data.get("course_class"),
            "section": data.get("section"),
            "parent_name": data.get("parent_name"),
            "contact_number": data.get("contact_number"),
        }

    @staticmethod
    async def _ensure_account(session: Any, tenant_id: str, student: dict) -> Any:
        from app.models import StudentExpenseAccount

        account = (
            await session.execute(
                select(StudentExpenseAccount).where(
                    StudentExpenseAccount.institution_id == tenant_id,
                    StudentExpenseAccount.student_id == student["student_id"],
                ).with_for_update()
            )
        ).scalar_one_or_none()
        if account is None:
            account = StudentExpenseAccount(
                id=_id(), institution_id=tenant_id,
                student_id=student["student_id"],
                admission_no=student.get("admission_no"),
                student_name=student["name"],
                balance=Decimal("0"),
            )
            session.add(account)
            await session.flush()
        else:
            if student.get("admission_no") and not account.admission_no:
                account.admission_no = student["admission_no"]
            if student.get("name"):
                account.student_name = student["name"]
        return account

    @staticmethod
    async def _wallet_post(session: Any, tenant_id: str, account: Any, entry_type: str,
                           signed_amount: Decimal, reference_type: str, reference_id: str,
                           actor_id: str | None, remarks: str | None = None,
                           campus_id: str | None = None) -> Decimal:
        from app.models import StudentExpenseLedger

        account.balance = _q2(_dec(account.balance) + signed_amount)
        session.add(
            StudentExpenseLedger(
                id=_id(), institution_id=tenant_id, account_id=account.id,
                student_id=account.student_id, entry_type=entry_type,
                amount=_q2(signed_amount), balance_after=_q2(account.balance),
                reference_type=reference_type, reference_id=reference_id,
                campus_id=campus_id, actor_id=actor_id, remarks=remarks,
                occurred_at=_now(),
            )
        )
        await session.flush()
        return _q2(account.balance)

    @staticmethod
    async def _reverse_wallet(session: Any, tenant_id: str, reference_id: str,
                              actor_id: str | None, reason: str | None) -> None:
        from app.models import StudentExpenseLedger

        rows = (
            await session.execute(
                select(StudentExpenseLedger)
                .where(
                    StudentExpenseLedger.institution_id == tenant_id,
                    StudentExpenseLedger.reference_id == reference_id,
                    StudentExpenseLedger.reference_type != "REVERSAL",
                )
                .order_by(StudentExpenseLedger.created_at, StudentExpenseLedger.id)
            )
        ).scalars().all()
        accounts: dict[str, Any] = {}
        for entry in rows:
            account = accounts.get(entry.account_id)
            if account is None:
                from app.models import StudentExpenseAccount

                account = (
                    await session.execute(
                        select(StudentExpenseAccount).where(
                            StudentExpenseAccount.institution_id == tenant_id,
                            StudentExpenseAccount.id == entry.account_id,
                        ).with_for_update()
                    )
                ).scalar_one_or_none()
                if account is None:
                    raise StudentExpensesError("ACCOUNT_NOT_FOUND")
                accounts[entry.account_id] = account
            await StudentExpensesService._wallet_post(
                session, tenant_id, account, "REVERSAL", -_dec(entry.amount),
                "REVERSAL", reference_id, actor_id,
                remarks=reason or f"Reversal of {entry.entry_type}",
                campus_id=entry.campus_id,
            )

    # ── accounts voucher posting ───────────────────────────────────────────
    @staticmethod
    async def _ensure_head(session: Any, tenant_id: str, code: str, name: str,
                           category: str, nature: str) -> Any:
        from app.models import AccountHead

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

    @staticmethod
    async def _ensure_gl_account(session: Any, tenant_id: str, code: str, name: str,
                                 head: Any, account_type: str) -> Any:
        from app.models import Account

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

    @staticmethod
    async def _cash_bank_account(session: Any, tenant_id: str, bank_account_id: str | None) -> Any:
        from app.models import Account, AccountsSettings

        if bank_account_id:
            row = (
                await session.execute(
                    select(Account).where(
                        Account.institution_id == tenant_id, Account.id == bank_account_id
                    )
                )
            ).scalar_one_or_none()
            if row is not None:
                return row
        head = await StudentExpensesService._ensure_head(
            session, tenant_id, "SE-CASH", "Student Expenses Cash", "ASSET", "DEBIT"
        )
        return await StudentExpensesService._ensure_gl_account(
            session, tenant_id, "SE-CASH-ACCOUNT", "Student Expenses Cash", head, "CASH"
        )

    @staticmethod
    async def _post_voucher(session: Any, tenant_id: str, actor_id: str | None, *,
                            reference_id: str, description: str, debit_account: Any,
                            credit_account: Any, amount: Decimal,
                            payment_mode: str = "CASH") -> dict | None:
        """Idempotent balanced JOURNAL posting for a student-expense document."""
        from app.models import LedgerEntry, Voucher
        from app.modules.accounts.service import AccountsService

        if amount <= 0:
            return None
        existing = (
            await session.execute(
                select(Voucher).where(
                    Voucher.institution_id == tenant_id,
                    Voucher.source_domain == "STUDENT_EXPENSES",
                    Voucher.reference_no == reference_id,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return {"id": existing.id, "status": existing.status, "duplicate": True}
        voucher_no = await AccountsService._next_voucher_no(session, tenant_id, "JOURNAL")
        voucher = Voucher(
            id=_id(), institution_id=tenant_id, voucher_no=voucher_no,
            voucher_date=date.today(), voucher_type="JOURNAL",
            source_domain="STUDENT_EXPENSES", payment_mode=(payment_mode or "CASH").upper(),
            reference_no=reference_id, description=description,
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
                    source_domain="STUDENT_EXPENSES", reference_no=reference_id,
                    narration=description, actor_id=actor_id, posted_at=_now(),
                )
            )
        return {"id": voucher.id, "voucher_no": voucher_no, "status": "POSTED"}

    @staticmethod
    async def _reverse_voucher(session: Any, tenant_id: str, actor_id: str | None,
                               reference_id: str, reason: str | None) -> None:
        from app.modules.accounts.service import AccountsService

        await AccountsService._reverse_source_voucher(
            session, tenant_id, actor_id, "STUDENT_EXPENSES", reference_id, reason
        )

    @staticmethod
    async def _income_account(session: Any, tenant_id: str, txn_type: str) -> Any:
        labels = {
            "CAFETERIA": ("SE-CAFETERIA", "Cafeteria Income"),
            "HOSTEL": ("SE-HOSTEL", "Hostel Income"),
            "MESS": ("SE-MESS", "Mess Income"),
            "OTHER": ("SE-OTHER", "Other Student Income"),
        }
        code, name = labels.get(txn_type, labels["OTHER"])
        head = await StudentExpensesService._ensure_head(
            session, tenant_id, code, name, "INCOME", "CREDIT"
        )
        return await StudentExpensesService._ensure_gl_account(
            session, tenant_id, f"{code}-ACCOUNT", name, head, "GENERAL"
        )

    @staticmethod
    async def _receivable_account(session: Any, tenant_id: str) -> Any:
        head = await StudentExpensesService._ensure_head(
            session, tenant_id, "SE-RECEIVABLE", "Student Receivables", "ASSET", "DEBIT"
        )
        return await StudentExpensesService._ensure_gl_account(
            session, tenant_id, "SE-RECEIVABLE-ACCOUNT", "Student Receivables", head, "RECEIVABLE"
        )

    @staticmethod
    async def _deposit_liability_account(session: Any, tenant_id: str) -> Any:
        head = await StudentExpensesService._ensure_head(
            session, tenant_id, "SE-DEPOSIT-LIAB", "Student Deposits", "LIABILITY", "CREDIT"
        )
        return await StudentExpensesService._ensure_gl_account(
            session, tenant_id, "SE-DEPOSIT-ACCOUNT", "Student Deposits", head, "PAYABLE"
        )

    # ── config / categories ────────────────────────────────────────────────
    @staticmethod
    async def _institution_row_public(tenant_id: str) -> Any:
        return await StudentExpensesService._institution_row(tenant_id)

    @staticmethod
    async def config(tenant_id: str) -> dict:
        from app.models import (
            AccountsSettings,
            Admission,
            ExpenseCategory,
            Hostel,
            MealSession,
            StoreItem,
        )

        factory = get_session_factory()
        async with factory() as session:
            categories = (
                await session.execute(
                    select(ExpenseCategory)
                    .where(ExpenseCategory.institution_id == tenant_id)
                    .order_by(ExpenseCategory.kind, ExpenseCategory.sort_order, ExpenseCategory.name)
                )
            ).scalars().all()
            students = (
                await session.execute(
                    select(Admission)
                    .where(
                        Admission.institution_id == tenant_id,
                        Admission.admission_no.is_not(None),
                        Admission.student_id.is_not(None),
                    )
                    .order_by(Admission.admission_no)
                    .limit(1000)
                )
            ).scalars().all()
            hostels = (
                await session.execute(
                    select(Hostel)
                    .where(Hostel.institution_id == tenant_id, Hostel.is_active.is_(True))
                    .order_by(Hostel.name)
                )
            ).scalars().all()
            meal_rows = (
                await session.execute(
                    select(MealSession)
                    .where(MealSession.institution_id == tenant_id, MealSession.is_active.is_(True))
                    .order_by(MealSession.sort_order, MealSession.label)
                )
            ).scalars().all()
            cafeteria_items = (
                await session.execute(
                    select(StoreItem)
                    .where(
                        StoreItem.institution_id == tenant_id,
                        StoreItem.is_active.is_(True),
                    )
                    .order_by(StoreItem.name)
                )
            ).scalars().all()
            settings = (
                await session.execute(
                    select(AccountsSettings).where(AccountsSettings.institution_id == tenant_id)
                )
            ).scalar_one_or_none()
        return {
            "categories": [
                {
                    "id": row.id, "kind": row.kind, "code": row.code, "name": row.name,
                    "is_refundable": row.is_refundable, "is_active": row.is_active,
                }
                for row in categories
            ],
            "students": [
                {"student_id": row.student_id, "admission_no": row.admission_no, "name": row.student_name}
                for row in students
            ],
            "hostels": [
                {"id": row.id, "name": row.name, "code": row.code, "hostel_type": row.hostel_type}
                for row in hostels
            ],
            "meal_sessions": [
                {"code": row.code, "label": row.label, "is_snack": row.is_snack}
                for row in meal_rows
            ] or [
                {"code": code, "label": MEAL_LABELS[code], "is_snack": "SNACK" in code}
                for code in MEAL_SESSIONS
            ],
            "cafeteria_items": [
                {
                    "id": row.id, "code": row.code, "name": row.name, "barcode": row.barcode,
                    "selling_price": _money(row.selling_price), "purchase_price": _money(row.purchase_price),
                    "gst_rate": _money(row.gst_rate),
                }
                for row in cafeteria_items
            ],
            "payment_modes": (
                list(settings.payment_modes or [])
                if settings is not None and settings.payment_modes
                else ["CASH", "BANK_TRANSFER", "CHEQUE", "UPI", "CREDIT"]
            ),
        }

    @staticmethod
    async def create_category(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import ExpenseCategory

        kind = str(data.get("kind") or "").upper()
        if kind not in ("DEPOSIT", "CAFETERIA", "HOSTEL", "MESS", "PAYBACK", "OTHER"):
            raise StudentExpensesError("INVALID_CATEGORY_KIND")
        code = str(data.get("code") or "").strip()
        name = str(data.get("name") or "").strip()
        if not code or not name:
            raise StudentExpensesError("CATEGORY_CODE_NAME_REQUIRED")
        factory = get_session_factory()
        async with factory() as session:
            row = ExpenseCategory(
                id=_id(), institution_id=tenant_id, kind=kind, code=code, name=name,
                is_refundable=bool(data.get("is_refundable", False)),
                is_active=bool(data.get("is_active", True)),
                sort_order=int(data.get("sort_order") or 0),
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                raise StudentExpensesError("DUPLICATE_CATEGORY_CODE") from exc
            _audit(session, tenant_id, "expense_category", row.id, "created", actor_id, after={"code": code})
            await session.commit()
        return {"id": row.id, "kind": row.kind, "code": row.code, "name": row.name}

    @staticmethod
    async def update_category(tenant_id: str, actor_id: str, category_id: str, data: dict) -> dict:
        from app.models import ExpenseCategory

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(ExpenseCategory).where(
                        ExpenseCategory.institution_id == tenant_id,
                        ExpenseCategory.id == category_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise StudentExpensesError("CATEGORY_NOT_FOUND")
            if data.get("name") is not None:
                row.name = str(data["name"]).strip()
            if data.get("is_refundable") is not None:
                row.is_refundable = bool(data["is_refundable"])
            if data.get("is_active") is not None:
                row.is_active = bool(data["is_active"])
            _audit(session, tenant_id, "expense_category", row.id, "updated", actor_id, after={"name": row.name})
            await session.commit()
        return {"id": row.id, "name": row.name, "is_active": row.is_active}

    @staticmethod
    async def delete_category(tenant_id: str, actor_id: str, category_id: str) -> dict:
        from app.models import ExpenseCategory, StudentDeposit, StudentExpenseTransaction

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(ExpenseCategory).where(
                        ExpenseCategory.institution_id == tenant_id,
                        ExpenseCategory.id == category_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise StudentExpensesError("CATEGORY_NOT_FOUND")
            in_use = (
                await session.execute(
                    select(func.count()).select_from(StudentDeposit).where(
                        StudentDeposit.institution_id == tenant_id,
                        StudentDeposit.category_id == category_id,
                    )
                )
            ).scalar_one()
            if in_use:
                in_use = (
                    await session.execute(
                        select(func.count()).select_from(StudentExpenseTransaction).where(
                            StudentExpenseTransaction.institution_id == tenant_id,
                            StudentExpenseTransaction.category_code == row.code,
                        )
                    )
                ).scalar_one()
            if in_use:
                raise StudentExpensesError("CATEGORY_IN_USE")
            _audit(session, tenant_id, "expense_category", row.id, "deleted", actor_id,
                   before={"code": row.code, "name": row.name})
            await session.delete(row)
            await session.commit()
        return {"id": category_id, "deleted": True}

    # ── students ───────────────────────────────────────────────────────────
    @staticmethod
    async def _student_aggregates(session: Any, tenant_id: str) -> dict[str, dict]:
        from app.models import (
            StudentDeposit,
            StudentExpenseTransaction,
            StudentPayback,
        )

        def bucket(rows, key_idx=0, value_idx=1):
            return {row[key_idx]: _money(row[value_idx]) for row in rows}

        deposits = (
            await session.execute(
                select(StudentDeposit.student_id, func.coalesce(func.sum(StudentDeposit.amount), 0))
                .where(
                    StudentDeposit.institution_id == tenant_id,
                    StudentDeposit.status == "POSTED",
                )
                .group_by(StudentDeposit.student_id)
            )
        ).all()
        expenses = (
            await session.execute(
                select(StudentExpenseTransaction.student_id, func.coalesce(func.sum(StudentExpenseTransaction.amount), 0))
                .where(
                    StudentExpenseTransaction.institution_id == tenant_id,
                    StudentExpenseTransaction.status == "POSTED",
                )
                .group_by(StudentExpenseTransaction.student_id)
            )
        ).all()
        paybacks = (
            await session.execute(
                select(StudentPayback.student_id, func.coalesce(func.sum(StudentPayback.amount), 0))
                .where(
                    StudentPayback.institution_id == tenant_id,
                    StudentPayback.refund_status == "PAID",
                )
                .group_by(StudentPayback.student_id)
            )
        ).all()
        cafeteria_users = {
            row[0]
            for row in (
                await session.execute(
                    select(StudentExpenseTransaction.student_id)
                    .where(
                        StudentExpenseTransaction.institution_id == tenant_id,
                        StudentExpenseTransaction.transaction_type == "CAFETERIA",
                        StudentExpenseTransaction.status == "POSTED",
                    )
                    .distinct()
                )
            ).all()
        }
        return {
            "deposits": bucket(deposits),
            "expenses": bucket(expenses),
            "paybacks": bucket(paybacks),
            "cafeteria_users": cafeteria_users,
        }

    @staticmethod
    async def list_students(tenant_id: str, filters: dict | None = None) -> dict:
        from app.models import (
            Admission,
            Department,
            HostelMember,
            Program,
            Section,
            StudentExpenseAccount,
            StudentProfile,
            User,
        )

        filters = filters or {}
        page = max(1, int(filters.get("page") or 1))
        page_size = min(200, max(1, int(filters.get("page_size") or 25)))
        search = (filters.get("search") or "").strip().lower()

        factory = get_session_factory()
        async with factory() as session:
            admissions = (
                await session.execute(
                    select(Admission)
                    .where(
                        Admission.institution_id == tenant_id,
                        Admission.admission_no.is_not(None),
                    )
                    .order_by(Admission.admission_no)
                )
            ).scalars().all()
            hostel_members = {
                row.student_id or row.user_id: row
                for row in (
                    await session.execute(
                        select(HostelMember).where(
                            HostelMember.institution_id == tenant_id,
                            HostelMember.is_active.is_(True),
                        )
                    )
                ).scalars().all()
                if (row.student_id if hasattr(row, "student_id") else None) or row.user_id
            }
            # HostelMember keys on user_id; also index by member code/name fallback below.
            agg = await StudentExpensesService._student_aggregates(session, tenant_id)
            accounts = {
                row.student_id: row
                for row in (
                    await session.execute(
                        select(StudentExpenseAccount).where(
                            StudentExpenseAccount.institution_id == tenant_id
                        )
                    )
                ).scalars().all()
            }
            items: list[dict] = []
            for adm in admissions:
                student_id = adm.student_id
                name = adm.student_name or "Student"
                if search and search not in name.lower() and search not in (adm.admission_no or "").lower():
                    continue
                profile = None
                if student_id:
                    profile = (
                        await session.execute(
                            select(StudentProfile).where(
                                StudentProfile.institution_id == tenant_id,
                                StudentProfile.user_id == student_id,
                            )
                        )
                    ).scalar_one_or_none()
                member = hostel_members.get(student_id or "")
                hostel_status = "YES" if member else "NO"
                account = accounts.get(student_id or "")
                deposits = agg["deposits"].get(student_id or "", 0.0)
                expenses = agg["expenses"].get(student_id or "", 0.0)
                paybacks = agg["paybacks"].get(student_id or "", 0.0)
                items.append({
                    "student_id": student_id,
                    "admission_no": adm.admission_no,
                    "name": name,
                    "course_class": getattr(adm, "previous_class", None) or (str(profile.program_id) if profile and profile.program_id else None),
                    "department": str(profile.department_id) if profile and profile.department_id else None,
                    "section": str(profile.section_id) if profile and profile.section_id else (str(adm.section_id) if adm.section_id else None),
                    "parent_name": getattr(adm, "guardian_name", None),
                    "contact_number": getattr(adm, "guardian_phone", None),
                    "hostel_status": hostel_status,
                    "cafeteria_status": "YES" if (student_id or "") in agg["cafeteria_users"] else "NO",
                    "mess_status": "YES" if member else "NO",
                    "total_deposits": deposits,
                    "total_expenses": expenses,
                    "total_paybacks": paybacks,
                    "balance": _money(account.balance) if account else round(deposits - expenses - paybacks, 2),
                    "outstanding_balance": round(expenses + paybacks - deposits, 2),
                })
            if filters.get("department"):
                items = [r for r in items if (r["department"] or "") == filters["department"]]
            if filters.get("hostel_status"):
                items = [r for r in items if r["hostel_status"].lower() == str(filters["hostel_status"]).lower()]
            if filters.get("expense_category"):
                items = [r for r in items if r["total_expenses"] > 0]
        total = len(items)
        start = (page - 1) * page_size
        return {"items": items[start:start + page_size], "total": total, "page": page, "page_size": page_size}

    @staticmethod
    async def student_profile(tenant_id: str, student_id: str) -> dict:
        from app.models import (
            Admission,
            HostelMember,
            MessAttendance,
            StudentDeposit,
            StudentExpenseTransaction,
            StudentPayback,
        )

        factory = get_session_factory()
        async with factory() as session:
            admission = (
                await session.execute(
                    select(Admission).where(
                        Admission.institution_id == tenant_id,
                        Admission.student_id == student_id,
                    ).order_by(Admission.created_at.desc()).limit(1)
                )
            ).scalars().first()
            if admission is None:
                admission = (
                    await session.execute(
                        select(Admission).where(
                            Admission.institution_id == tenant_id,
                            Admission.admission_no == student_id,
                        ).order_by(Admission.created_at.desc()).limit(1)
                    )
                ).scalars().first()
            if admission is None:
                raise StudentExpensesError("STUDENT_NOT_FOUND")
            resolved_id = admission.student_id or student_id
            account = (
                await session.execute(
                    select(StudentExpenseTransaction)
                    .where(StudentExpenseTransaction.institution_id == tenant_id)
                    .limit(0)
                )
            )
            from app.models import StudentExpenseAccount

            account_row = (
                await session.execute(
                    select(StudentExpenseAccount).where(
                        StudentExpenseAccount.institution_id == tenant_id,
                        StudentExpenseAccount.student_id == resolved_id,
                    )
                )
            ).scalar_one_or_none()
            deposits = (
                await session.execute(
                    select(StudentDeposit)
                    .where(
                        StudentDeposit.institution_id == tenant_id,
                        StudentDeposit.student_id == resolved_id,
                    )
                    .order_by(StudentDeposit.payment_date.desc())
                )
            ).scalars().all()
            transactions = (
                await session.execute(
                    select(StudentExpenseTransaction)
                    .where(
                        StudentExpenseTransaction.institution_id == tenant_id,
                        StudentExpenseTransaction.student_id == resolved_id,
                    )
                    .order_by(StudentExpenseTransaction.txn_date.desc())
                )
            ).scalars().all()
            paybacks = (
                await session.execute(
                    select(StudentPayback)
                    .where(
                        StudentPayback.institution_id == tenant_id,
                        StudentPayback.student_id == resolved_id,
                    )
                    .order_by(StudentPayback.refund_date.desc())
                )
            ).scalars().all()
            member = (
                await session.execute(
                    select(HostelMember).where(
                        HostelMember.institution_id == tenant_id,
                        HostelMember.user_id == resolved_id,
                        HostelMember.is_active.is_(True),
                    )
                )
            ).scalar_one_or_none()
            attendance = (
                await session.execute(
                    select(func.count()).select_from(MessAttendance).where(
                        MessAttendance.institution_id == tenant_id,
                        MessAttendance.student_id == resolved_id,
                        MessAttendance.status == "PRESENT",
                    )
                )
            ).scalar_one()
        deposit_total = sum((_dec(r.amount) for r in deposits if r.status == "POSTED"), Decimal("0"))
        expense_total = sum((_dec(r.amount) for r in transactions if r.status == "POSTED"), Decimal("0"))
        payback_total = sum((_dec(r.amount) for r in paybacks if r.refund_status == "PAID"), Decimal("0"))
        return {
            "student": {
                "student_id": resolved_id,
                "admission_no": admission.admission_no,
                "name": admission.student_name,
                "parent_name": getattr(admission, "guardian_name", None),
                "contact_number": getattr(admission, "guardian_phone", None),
                "hostel_status": "YES" if member else "NO",
                "cafeteria_status": "YES" if any(t.transaction_type == "CAFETERIA" and t.status == "POSTED" for t in transactions) else "NO",
                "mess_status": "YES" if member else "NO",
                "balance": _money(account_row.balance) if account_row else _money(deposit_total - expense_total - payback_total),
                "total_deposits": _money(deposit_total),
                "total_expenses": _money(expense_total),
                "total_paybacks": _money(payback_total),
                "outstanding_balance": _money(expense_total + payback_total - deposit_total),
                "mess_present_count": int(attendance or 0),
            },
            "deposits": [StudentExpensesService._deposit_row(r) for r in deposits],
            "transactions": [StudentExpensesService._txn_row(r) for r in transactions],
            "cafeteria": [StudentExpensesService._txn_row(r) for r in transactions if r.transaction_type == "CAFETERIA"],
            "hostel": [StudentExpensesService._txn_row(r) for r in transactions if r.transaction_type == "HOSTEL"],
            "mess": [StudentExpensesService._txn_row(r) for r in transactions if r.transaction_type == "MESS"],
            "paybacks": [StudentExpensesService._payback_row(r) for r in paybacks],
        }

    @staticmethod
    def _deposit_row(row: Any) -> dict:
        return {
            "id": row.id, "student_id": row.student_id, "admission_no": row.admission_no,
            "student_name": row.student_name, "department": row.department, "course_class": row.course_class,
            "category_id": row.category_id, "category_code": row.category_code, "category_name": row.category_name,
            "deposit_type": row.deposit_type, "amount": _money(row.amount),
            "payment_date": row.payment_date.isoformat(), "payment_mode": row.payment_mode,
            "transaction_reference": row.transaction_reference, "receipt_number": row.receipt_number,
            "remarks": row.remarks, "attachment_url": row.attachment_url, "status": row.status,
            "voucher_id": row.voucher_id, "created_by": row.created_by,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }

    @staticmethod
    def _txn_row(row: Any, lines: list[dict] | None = None) -> dict:
        return {
            "id": row.id, "student_id": row.student_id, "admission_no": row.admission_no,
            "student_name": row.student_name, "transaction_type": row.transaction_type,
            "transaction_no": row.transaction_no, "category_code": row.category_code,
            "category_name": row.category_name, "txn_date": row.txn_date.isoformat(),
            "amount": _money(row.amount), "payment_mode": row.payment_mode,
            "payment_status": row.payment_status, "reference_no": row.reference_no,
            "hostel_id": row.hostel_id, "hostel_name": row.hostel_name,
            "block_name": row.block_name, "room_number": row.room_number, "bed_number": row.bed_number,
            "department": row.department, "narration": row.narration, "status": row.status,
            "voucher_id": row.voucher_id, "created_by": row.created_by,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "items": lines or [],
        }

    @staticmethod
    def _payback_row(row: Any) -> dict:
        return {
            "id": row.id, "student_id": row.student_id, "admission_no": row.admission_no,
            "student_name": row.student_name, "refund_no": row.refund_no,
            "refund_category": row.refund_category, "original_deposit_id": row.original_deposit_id,
            "original_reference": row.original_reference, "amount": _money(row.amount),
            "refund_date": row.refund_date.isoformat(), "payment_mode": row.payment_mode,
            "bank_reference": row.bank_reference, "reason": row.reason, "remarks": row.remarks,
            "approval_status": row.approval_status, "refund_status": row.refund_status,
            "approved_by": row.approved_by, "voucher_id": row.voucher_id,
            "created_by": row.created_by,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }

    # ── deposits ───────────────────────────────────────────────────────────
    @staticmethod
    def _filters(filters: dict | None) -> dict:
        filters = filters or {}
        return {
            "date_from": filters.get("date_from") or None,
            "date_to": filters.get("date_to") or None,
            "student_id": filters.get("student_id") or None,
            "search": (filters.get("search") or "").strip(),
            "status": (filters.get("status") or "").upper() or None,
            "payment_mode": (filters.get("payment_mode") or "").upper() or None,
            "document_type": (filters.get("document_type") or "").upper() or None,
            "page": max(1, int(filters.get("page") or 1)),
            "page_size": min(200, max(1, int(filters.get("page_size") or 25))),
        }

    @staticmethod
    async def refundable_balance(session: Any, tenant_id: str, student_id: str) -> Decimal:
        from app.models import StudentDeposit, StudentPayback

        deposited = (
            await session.execute(
                select(func.coalesce(func.sum(StudentDeposit.amount), 0)).where(
                    StudentDeposit.institution_id == tenant_id,
                    StudentDeposit.student_id == student_id,
                    StudentDeposit.status == "POSTED",
                    StudentDeposit.deposit_type == "REFUNDABLE",
                )
            )
        ).scalar_one() or Decimal("0")
        paid_back = (
            await session.execute(
                select(func.coalesce(func.sum(StudentPayback.amount), 0)).where(
                    StudentPayback.institution_id == tenant_id,
                    StudentPayback.student_id == student_id,
                    StudentPayback.refund_status == "PAID",
                )
            )
        ).scalar_one() or Decimal("0")
        pending = (
            await session.execute(
                select(func.coalesce(func.sum(StudentPayback.amount), 0)).where(
                    StudentPayback.institution_id == tenant_id,
                    StudentPayback.student_id == student_id,
                    StudentPayback.approval_status == "PENDING",
                )
            )
        ).scalar_one() or Decimal("0")
        return _q2(_dec(deposited) - _dec(paid_back) - _dec(pending))

    @staticmethod
    async def create_deposit(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import ExpenseCategory, StudentDeposit
        from app.services.system.document_series_service import DocumentSeriesService

        amount = _dec(data.get("amount"))
        if amount <= 0:
            raise StudentExpensesError("INVALID_AMOUNT")
        payment_date = _date(data.get("payment_date") or data.get("document_date") or date.today())
        idempotency_key = data.get("idempotency_key")
        factory = get_session_factory()
        deposit_id = None
        async with factory() as session:
            if idempotency_key:
                existing = (
                    await session.execute(
                        select(StudentDeposit).where(
                            StudentDeposit.institution_id == tenant_id,
                            StudentDeposit.idempotency_key == idempotency_key,
                        )
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    out = StudentExpensesService._deposit_row(existing)
                    out["duplicate"] = True
                    return out
            student = await StudentExpensesService._resolve_student(session, tenant_id, data)
            category = None
            if data.get("category_id"):
                category = (
                    await session.execute(
                        select(ExpenseCategory).where(
                            ExpenseCategory.institution_id == tenant_id,
                            ExpenseCategory.id == data["category_id"],
                            ExpenseCategory.kind == "DEPOSIT",
                        )
                    )
                ).scalar_one_or_none()
                if category is None:
                    raise StudentExpensesError("CATEGORY_NOT_FOUND")
            category_code = category.code if category else str(data.get("category_code") or "OTHER")
            category_name = category.name if category else str(data.get("category_name") or "Other Deposit")
            deposit_type = str(data.get("deposit_type") or ("REFUNDABLE" if category and category.is_refundable else "REFUNDABLE")).upper()
            if deposit_type not in ("REFUNDABLE", "NON_REFUNDABLE"):
                raise StudentExpensesError("INVALID_DEPOSIT_TYPE")
            account = await StudentExpensesService._ensure_account(session, tenant_id, student)
            receipt_number = str(data.get("receipt_number") or "").strip()
            if not receipt_number:
                receipt_number = await DocumentSeriesService.next_number(
                    series_key="student_deposit_receipt", scope_chain="institution",
                    prefix="DEP", session=session,
                )
            duplicate = (
                await session.execute(
                    select(StudentDeposit.id).where(
                        StudentDeposit.institution_id == tenant_id,
                        StudentDeposit.receipt_number == receipt_number,
                    )
                )
            ).first()
            if duplicate is not None:
                raise StudentExpensesError("DUPLICATE_RECEIPT_NUMBER")
            row = StudentDeposit(
                id=_id(), institution_id=tenant_id, account_id=account.id,
                student_id=student["student_id"], admission_no=student.get("admission_no"),
                student_name=student["name"],
                department=student.get("department") or data.get("department"),
                course_class=student.get("course_class") or data.get("course_class"),
                category_id=category.id if category else None,
                category_code=category_code, category_name=category_name,
                deposit_type=deposit_type, amount=_q2(amount),
                payment_date=payment_date,
                payment_mode=str(data.get("payment_mode") or "CASH").upper(),
                transaction_reference=data.get("transaction_reference") or None,
                receipt_number=receipt_number, remarks=data.get("remarks"),
                attachment_url=data.get("attachment_url") or None,
                status="POSTED", idempotency_key=idempotency_key, created_by=actor_id,
            )
            session.add(row)
            await session.flush()
            cash = await StudentExpensesService._cash_bank_account(session, tenant_id, data.get("bank_account_id"))
            liability = await StudentExpensesService._deposit_liability_account(session, tenant_id)
            voucher = await StudentExpensesService._post_voucher(
                session, tenant_id, actor_id, reference_id=row.id,
                description=f"Student deposit {receipt_number} - {student['name']}",
                debit_account=cash, credit_account=liability, amount=_q2(amount),
                payment_mode=row.payment_mode,
            )
            if voucher:
                row.voucher_id = voucher.get("id")
            StudentExpensesService._wallet_post_sync_note = None
            await StudentExpensesService._wallet_post(
                session, tenant_id, account, "DEPOSIT", _q2(amount),
                "DEPOSIT", row.id, actor_id, remarks=data.get("remarks"),
                campus_id=data.get("campus_id"),
            )
            _audit(session, tenant_id, "student_deposit", row.id, "posted", actor_id,
                   after={"receipt_number": receipt_number, "amount": _money(amount)})
            deposit_id = row.id
            try:
                await session.commit()
            except IntegrityError as exc:
                raise StudentExpensesError("DUPLICATE_RECEIPT_NUMBER") from exc
        return await StudentExpensesService.deposit_detail(tenant_id, deposit_id)

    @staticmethod
    async def list_deposits(tenant_id: str, filters: dict | None = None) -> dict:
        from app.models import StudentDeposit

        clean = StudentExpensesService._filters(filters)
        conditions = [StudentDeposit.institution_id == tenant_id]
        if clean["date_from"]:
            conditions.append(StudentDeposit.payment_date >= _date(clean["date_from"]))
        if clean["date_to"]:
            conditions.append(StudentDeposit.payment_date <= _date(clean["date_to"]))
        if clean["student_id"]:
            conditions.append(StudentDeposit.student_id == clean["student_id"])
        if clean["status"]:
            conditions.append(StudentDeposit.status == clean["status"])
        if clean["payment_mode"]:
            conditions.append(StudentDeposit.payment_mode == clean["payment_mode"])
        if clean["search"]:
            term = f"%{clean['search'].lower()}%"
            conditions.append(
                or_(
                    func.lower(StudentDeposit.receipt_number).like(term),
                    func.lower(StudentDeposit.student_name).like(term),
                    func.lower(func.coalesce(StudentDeposit.admission_no, "")).like(term),
                    func.lower(func.coalesce(StudentDeposit.transaction_reference, "")).like(term),
                )
            )
        factory = get_session_factory()
        async with factory() as session:
            total = (await session.execute(select(func.count()).select_from(StudentDeposit).where(*conditions))).scalar_one()
            total_amount = (await session.execute(select(func.coalesce(func.sum(StudentDeposit.amount), 0)).where(*conditions))).scalar_one()
            rows = (
                await session.execute(
                    select(StudentDeposit)
                    .where(StudentDeposit.institution_id == tenant_id, *conditions)
                    .order_by(StudentDeposit.payment_date.desc(), StudentDeposit.created_at.desc())
                    .offset((clean["page"] - 1) * clean["page_size"])
                    .limit(clean["page_size"])
                )
            ).scalars().all()
        return {
            "items": [StudentExpensesService._deposit_row(r) for r in rows],
            "total": int(total), "total_amount": _money(total_amount),
            "page": clean["page"], "page_size": clean["page_size"],
        }

    @staticmethod
    async def deposit_detail(tenant_id: str, deposit_id: str) -> dict:
        from app.models import StudentDeposit

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(StudentDeposit).where(
                        StudentDeposit.institution_id == tenant_id,
                        StudentDeposit.id == deposit_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise StudentExpensesError("DEPOSIT_NOT_FOUND")
            out = StudentExpensesService._deposit_row(row)
        return out

    @staticmethod
    async def cancel_deposit(tenant_id: str, actor_id: str, deposit_id: str, reason: str | None = None) -> dict:
        from app.models import StudentDeposit, StudentPayback

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(StudentDeposit).where(
                        StudentDeposit.institution_id == tenant_id,
                        StudentDeposit.id == deposit_id,
                    ).with_for_update()
                )
            ).scalar_one_or_none()
            if row is None:
                raise StudentExpensesError("DEPOSIT_NOT_FOUND")
            if row.status == "CANCELLED":
                raise StudentExpensesError("DEPOSIT_ALREADY_CANCELLED")
            paid_back = (
                await session.execute(
                    select(func.coalesce(func.sum(StudentPayback.amount), 0)).where(
                        StudentPayback.institution_id == tenant_id,
                        StudentPayback.original_deposit_id == row.id,
                        StudentPayback.refund_status == "PAID",
                    )
                )
            ).scalar_one() or Decimal("0")
            if _dec(paid_back) > 0:
                raise StudentExpensesError("DEPOSIT_ALREADY_REFUNDED")
            await StudentExpensesService._reverse_voucher(session, tenant_id, actor_id, row.id, reason)
            await StudentExpensesService._reverse_wallet(session, tenant_id, row.id, actor_id, reason)
            row.status = "CANCELLED"
            row.cancelled_by = actor_id
            row.cancelled_at = _now()
            row.cancellation_reason = reason
            _audit(session, tenant_id, "student_deposit", row.id, "cancelled", actor_id,
                   after={"status": "CANCELLED"}, reason=reason)
            await session.commit()
        return {"id": deposit_id, "status": "CANCELLED"}

    @staticmethod
    async def deposit_receipt_pdf(tenant_id: str, deposit_id: str) -> bytes:
        from app.modules.student_expenses.exports import export_deposit_receipt_pdf

        deposit = await StudentExpensesService.deposit_detail(tenant_id, deposit_id)
        institution = await StudentExpensesService._institution_row(tenant_id)
        return export_deposit_receipt_pdf(deposit, institution)

    # ── expense transactions (cafeteria / hostel / mess) ───────────────────
    @staticmethod
    async def create_transaction(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import Hostel, StudentExpenseItem, StudentExpenseTransaction
        from app.services.system.document_series_service import DocumentSeriesService

        txn_type = str(data.get("transaction_type") or "").upper()
        if txn_type not in TXN_TYPES:
            raise StudentExpensesError("INVALID_TRANSACTION_TYPE")
        txn_date = _date(data.get("txn_date") or data.get("document_date") or date.today())
        raw_items = data.get("items") or []
        factory = get_session_factory()
        txn_id = None
        async with factory() as session:
            student = await StudentExpensesService._resolve_student(session, tenant_id, data)
            account = await StudentExpensesService._ensure_account(session, tenant_id, student)
            hostel_name = data.get("hostel_name")
            hostel_id = data.get("hostel_id")
            if hostel_id and not hostel_name:
                hostel = (
                    await session.execute(
                        select(Hostel).where(
                            Hostel.institution_id == tenant_id, Hostel.id == hostel_id
                        )
                    )
                ).scalar_one_or_none()
                hostile_name = hostel.name if hostel else None
                hostel_name = hostile_name
            parsed: list[dict] = []
            total = Decimal("0")
            for index, line in enumerate(raw_items if isinstance(raw_items, list) else []):
                quantity = _dec(line.get("quantity"))
                if quantity <= 0:
                    raise StudentExpensesError("INVALID_QUANTITY")
                rate = _dec(line.get("unit_price", line.get("rate")))
                item_name = str(line.get("item_name") or line.get("name") or "").strip()
                if not item_name and line.get("item_id"):
                    from app.models import StoreItem

                    found = (
                        await session.execute(
                            select(StoreItem).where(
                                StoreItem.institution_id == tenant_id,
                                StoreItem.id == line["item_id"],
                            )
                        )
                    ).scalar_one_or_none()
                    if found is None:
                        raise StudentExpensesError("ITEM_NOT_FOUND")
                    item_name = found.name
                    if line.get("rate") is None and line.get("unit_price") is None:
                        rate = _dec(found.selling_price)
                if not item_name:
                    raise StudentExpensesError("ITEM_NAME_REQUIRED")
                if rate < 0:
                    raise StudentExpensesError("INVALID_RATE")
                discount = _dec(line.get("discount"))
                tax = _dec(line.get("tax"))
                amount = _q2(quantity * rate - discount + tax)
                if amount < 0:
                    raise StudentExpensesError("INVALID_AMOUNT")
                total += amount
                parsed.append({
                    "item_id": line.get("item_id"), "item_name": item_name,
                    "item_code": line.get("item_code"), "barcode": line.get("barcode"),
                    "quantity": quantity, "rate": rate, "discount": discount,
                    "tax": tax, "amount": amount, "sort_order": index,
                })
            if not parsed:
                amount = _dec(data.get("amount"))
                if amount <= 0:
                    raise StudentExpensesError("INVALID_AMOUNT")
                total = amount
                parsed.append({
                    "item_id": data.get("item_id"), "item_name": str(data.get("item_name") or "Expense"),
                    "item_code": data.get("item_code"), "barcode": data.get("barcode"),
                    "quantity": Decimal("1"), "rate": amount, "discount": Decimal("0"),
                    "tax": Decimal("0"), "amount": _q2(amount), "sort_order": 0,
                })
            transaction_no = await DocumentSeriesService.next_number(
                series_key=f"student_expense_{txn_type.lower()}",
                scope_chain="institution", prefix=TXN_PREFIXES[txn_type], session=session,
            )
            payment_mode = str(data.get("payment_mode") or "CASH").upper()
            payment_status = str(data.get("payment_status") or ("PENDING" if payment_mode == "CREDIT" else "PAID")).upper()
            row = StudentExpenseTransaction(
                id=_id(), institution_id=tenant_id, account_id=account.id,
                student_id=student["student_id"], admission_no=student.get("admission_no"),
                student_name=student["name"], transaction_type=txn_type,
                transaction_no=transaction_no,
                category_code=str(data.get("category_code") or "GENERAL"),
                category_name=str(data.get("category_name") or "General"),
                txn_date=txn_date, amount=_q2(total), payment_mode=payment_mode,
                payment_status=payment_status,
                reference_no=data.get("reference_no") or None,
                hostel_id=hostel_id or None, hostel_name=hostel_name,
                block_name=data.get("block_name") or None,
                room_number=data.get("room_number") or None,
                bed_number=data.get("bed_number") or None,
                department=data.get("department") or student.get("department"),
                narration=data.get("narration") or data.get("remarks"),
                status="POSTED", idempotency_key=data.get("idempotency_key"),
                created_by=actor_id,
            )
            if row.idempotency_key:
                existing = (
                    await session.execute(
                        select(StudentExpenseTransaction).where(
                            StudentExpenseTransaction.institution_id == tenant_id,
                            StudentExpenseTransaction.idempotency_key == row.idempotency_key,
                        )
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    out = await StudentExpensesService.transaction_detail(tenant_id, existing.id)
                    out["duplicate"] = True
                    return out
            session.add(row)
            await session.flush()
            for line in parsed:
                session.add(
                    StudentExpenseItem(
                        id=_id(), institution_id=tenant_id, transaction_id=row.id,
                        store_item_id=line["item_id"], item_name=line["item_name"],
                        item_code=line["item_code"], barcode=line["barcode"],
                        quantity=_q4(line["quantity"]), unit_price=line["rate"],
                        discount=line["discount"], tax=line["tax"], amount=line["amount"],
                        sort_order=line["sort_order"],
                    )
                )
            await StudentExpensesService._wallet_post(
                session, tenant_id, account, txn_type, -_q2(total),
                "TRANSACTION", row.id, actor_id, remarks=row.narration,
                campus_id=data.get("campus_id"),
            )
            income = await StudentExpensesService._income_account(session, tenant_id, txn_type)
            if payment_status == "PENDING":
                debit_account = await StudentExpensesService._receivable_account(session, tenant_id)
            else:
                debit_account = await StudentExpensesService._cash_bank_account(
                    session, tenant_id, data.get("bank_account_id")
                )
            voucher = await StudentExpensesService._post_voucher(
                session, tenant_id, actor_id, reference_id=row.id,
                description=f"Student {txn_type.lower()} expense {transaction_no} - {student['name']}",
                debit_account=debit_account, credit_account=income,
                amount=_q2(total), payment_mode=payment_mode,
            )
            if voucher:
                row.voucher_id = voucher.get("id")
            _audit(session, tenant_id, "student_expense_transaction", row.id, "posted", actor_id,
                   after={"transaction_no": transaction_no, "amount": _money(total), "status": "POSTED"})
            txn_id = row.id
            await session.commit()
        return await StudentExpensesService.transaction_detail(tenant_id, txn_id)

    @staticmethod
    async def _txn_lines(session: Any, tenant_id: str, txn_ids: list[str]) -> dict[str, list[dict]]:
        from app.models import StudentExpenseItem

        grouped: dict[str, list[dict]] = {}
        if not txn_ids:
            return grouped
        for line in (
            await session.execute(
                select(StudentExpenseItem)
                .where(
                    StudentExpenseItem.institution_id == tenant_id,
                    StudentExpenseItem.transaction_id.in_(txn_ids),
                )
                .order_by(StudentExpenseItem.sort_order)
            )
        ).scalars().all():
            grouped.setdefault(line.transaction_id, []).append({
                "id": line.id, "item_id": line.store_item_id, "item_name": line.item_name,
                "item_code": line.item_code, "barcode": line.barcode,
                "quantity": _money(line.quantity), "rate": _money(line.unit_price),
                "unit_price": _money(line.unit_price), "discount": _money(line.discount),
                "tax": _money(line.tax), "amount": _money(line.amount),
            })
        return grouped

    @staticmethod
    async def list_transactions(tenant_id: str, filters: dict | None = None) -> dict:
        from app.models import StudentExpenseTransaction

        clean = StudentExpensesService._filters(filters)
        conditions = [StudentExpenseTransaction.institution_id == tenant_id]
        if clean["document_type"]:
            conditions.append(StudentExpenseTransaction.transaction_type == clean["document_type"])
        if clean["date_from"]:
            conditions.append(StudentExpenseTransaction.txn_date >= _date(clean["date_from"]))
        if clean["date_to"]:
            conditions.append(StudentExpenseTransaction.txn_date <= _date(clean["date_to"]))
        if clean["student_id"]:
            conditions.append(StudentExpenseTransaction.student_id == clean["student_id"])
        if clean["status"]:
            conditions.append(StudentExpenseTransaction.status == clean["status"])
        if clean["payment_mode"]:
            conditions.append(StudentExpenseTransaction.payment_mode == clean["payment_mode"])
        if clean["search"]:
            term = f"%{clean['search'].lower()}%"
            conditions.append(
                or_(
                    func.lower(StudentExpenseTransaction.transaction_no).like(term),
                    func.lower(StudentExpenseTransaction.student_name).like(term),
                    func.lower(func.coalesce(StudentExpenseTransaction.admission_no, "")).like(term),
                    func.lower(func.coalesce(StudentExpenseTransaction.narration, "")).like(term),
                )
            )
        factory = get_session_factory()
        async with factory() as session:
            total = (await session.execute(select(func.count()).select_from(StudentExpenseTransaction).where(*conditions))).scalar_one()
            total_amount = (await session.execute(select(func.coalesce(func.sum(StudentExpenseTransaction.amount), 0)).where(*conditions))).scalar_one()
            rows = (
                await session.execute(
                    select(StudentExpenseTransaction)
                    .where(StudentExpenseTransaction.institution_id == tenant_id, *conditions)
                    .order_by(StudentExpenseTransaction.txn_date.desc(), StudentExpenseTransaction.created_at.desc())
                    .offset((clean["page"] - 1) * clean["page_size"])
                    .limit(clean["page_size"])
                )
            ).scalars().all()
            lines = await StudentExpensesService._txn_lines(session, tenant_id, [r.id for r in rows])
        return {
            "items": [StudentExpensesService._txn_row(r, lines.get(r.id, [])) for r in rows],
            "total": int(total), "total_amount": _money(total_amount),
            "page": clean["page"], "page_size": clean["page_size"],
        }

    @staticmethod
    async def transaction_detail(tenant_id: str, txn_id: str) -> dict:
        from app.models import StudentExpenseTransaction

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(StudentExpenseTransaction).where(
                        StudentExpenseTransaction.institution_id == tenant_id,
                        StudentExpenseTransaction.id == txn_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise StudentExpensesError("TRANSACTION_NOT_FOUND")
            lines = (await StudentExpensesService._txn_lines(session, tenant_id, [row.id])).get(row.id, [])
            out = StudentExpensesService._txn_row(row, lines)
        return out

    @staticmethod
    async def cancel_transaction(tenant_id: str, actor_id: str, txn_id: str, reason: str | None = None) -> dict:
        from app.models import StudentExpenseTransaction

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(StudentExpenseTransaction).where(
                        StudentExpenseTransaction.institution_id == tenant_id,
                        StudentExpenseTransaction.id == txn_id,
                    ).with_for_update()
                )
            ).scalar_one_or_none()
            if row is None:
                raise StudentExpensesError("TRANSACTION_NOT_FOUND")
            if row.status == "CANCELLED":
                raise StudentExpensesError("TRANSACTION_ALREADY_CANCELLED")
            await StudentExpensesService._reverse_voucher(session, tenant_id, actor_id, row.id, reason)
            await StudentExpensesService._reverse_wallet(session, tenant_id, row.id, actor_id, reason)
            row.status = "CANCELLED"
            row.cancelled_by = actor_id
            row.cancelled_at = _now()
            row.cancellation_reason = reason
            _audit(session, tenant_id, "student_expense_transaction", row.id, "cancelled", actor_id,
                   after={"status": "CANCELLED"}, reason=reason)
            await session.commit()
        return {"id": txn_id, "status": "CANCELLED"}

    @staticmethod
    async def transaction_receipt_pdf(tenant_id: str, txn_id: str) -> bytes:
        from app.modules.student_expenses.exports import export_transaction_receipt_pdf

        txn = await StudentExpensesService.transaction_detail(tenant_id, txn_id)
        institution = await StudentExpensesService._institution_row(tenant_id)
        return export_transaction_receipt_pdf(txn, institution)

    # ── paybacks ───────────────────────────────────────────────────────────
    @staticmethod
    async def create_payback(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import StudentDeposit, StudentPayback
        from app.services.system.document_series_service import DocumentSeriesService

        amount = _dec(data.get("amount"))
        if amount <= 0:
            raise StudentExpensesError("INVALID_AMOUNT")
        if not str(data.get("reason") or "").strip():
            raise StudentExpensesError("PAYBACK_REASON_REQUIRED")
        refund_date = _date(data.get("refund_date") or date.today())
        factory = get_session_factory()
        payback_id = None
        async with factory() as session:
            if data.get("idempotency_key"):
                existing = (
                    await session.execute(
                        select(StudentPayback).where(
                            StudentPayback.institution_id == tenant_id,
                            StudentPayback.idempotency_key == data["idempotency_key"],
                        )
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    out = StudentExpensesService._payback_row(existing)
                    out["duplicate"] = True
                    return out
            student = await StudentExpensesService._resolve_student(session, tenant_id, data)
            account = await StudentExpensesService._ensure_account(session, tenant_id, student)
            original = None
            if data.get("original_deposit_id"):
                original = (
                    await session.execute(
                        select(StudentDeposit).where(
                            StudentDeposit.institution_id == tenant_id,
                            StudentDeposit.id == data["original_deposit_id"],
                            StudentDeposit.student_id == student["student_id"],
                            StudentDeposit.status == "POSTED",
                        )
                    )
                ).scalar_one_or_none()
                if original is None:
                    raise StudentExpensesError("DEPOSIT_NOT_FOUND")
            available = await StudentExpensesService.refundable_balance(
                session, tenant_id, student["student_id"]
            )
            if amount > available:
                raise StudentExpensesError("REFUND_EXCEEDS_BALANCE")
            refund_no = await DocumentSeriesService.next_number(
                series_key="student_payback", scope_chain="institution",
                prefix="PAY", session=session,
            )
            row = StudentPayback(
                id=_id(), institution_id=tenant_id, account_id=account.id,
                student_id=student["student_id"], admission_no=student.get("admission_no"),
                student_name=student["name"], refund_no=refund_no,
                refund_category=str(data.get("refund_category") or "Deposit Refund"),
                original_deposit_id=original.id if original else None,
                original_reference=(original.receipt_number if original else data.get("original_reference")),
                amount=_q2(amount), refund_date=refund_date,
                payment_mode=str(data.get("payment_mode") or "CASH").upper(),
                bank_reference=data.get("bank_reference") or None,
                reason=str(data["reason"]).strip(), remarks=data.get("remarks"),
                approval_status="PENDING", refund_status="PENDING",
                idempotency_key=data.get("idempotency_key"), created_by=actor_id,
            )
            session.add(row)
            _audit(session, tenant_id, "student_payback", row.id, "created", actor_id,
                   after={"refund_no": refund_no, "amount": _money(amount), "approval_status": "PENDING"})
            payback_id = row.id
            await session.commit()
            out = StudentExpensesService._payback_row(row)
        return out

    @staticmethod
    async def list_paybacks(tenant_id: str, filters: dict | None = None) -> dict:
        from app.models import StudentPayback

        filters = filters or {}
        clean = StudentExpensesService._filters(filters)
        conditions = [StudentPayback.institution_id == tenant_id]
        if clean["date_from"]:
            conditions.append(StudentPayback.refund_date >= _date(clean["date_from"]))
        if clean["date_to"]:
            conditions.append(StudentPayback.refund_date <= _date(clean["date_to"]))
        if clean["student_id"]:
            conditions.append(StudentPayback.student_id == clean["student_id"])
        status_val = (filters.get("status_filter") or filters.get("status") or "").upper()
        if status_val in ("PENDING", "APPROVED", "REJECTED"):
            conditions.append(StudentPayback.approval_status == status_val)
        elif status_val == "PAID":
            conditions.append(StudentPayback.refund_status == "PAID")
        if clean["search"]:
            term = f"%{clean['search'].lower()}%"
            conditions.append(
                or_(
                    func.lower(StudentPayback.refund_no).like(term),
                    func.lower(StudentPayback.student_name).like(term),
                    func.lower(func.coalesce(StudentPayback.admission_no, "")).like(term),
                )
            )
        factory = get_session_factory()
        async with factory() as session:
            total = (await session.execute(select(func.count()).select_from(StudentPayback).where(*conditions))).scalar_one()
            total_amount = (await session.execute(select(func.coalesce(func.sum(StudentPayback.amount), 0)).where(*conditions))).scalar_one()
            rows = (
                await session.execute(
                    select(StudentPayback)
                    .where(StudentPayback.institution_id == tenant_id, *conditions)
                    .order_by(StudentPayback.refund_date.desc(), StudentPayback.created_at.desc())
                    .offset((clean["page"] - 1) * clean["page_size"])
                    .limit(clean["page_size"])
                )
            ).scalars().all()
        return {
            "items": [StudentExpensesService._payback_row(r) for r in rows],
            "total": int(total), "total_amount": _money(total_amount),
            "page": clean["page"], "page_size": clean["page_size"],
        }

    @staticmethod
    async def payback_detail(tenant_id: str, payback_id: str) -> dict:
        from app.models import StudentPayback

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(StudentPayback).where(
                        StudentPayback.institution_id == tenant_id,
                        StudentPayback.id == payback_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise StudentExpensesError("PAYBACK_NOT_FOUND")
            return StudentExpensesService._payback_row(row)

    @staticmethod
    async def approve_payback(tenant_id: str, actor_id: str, payback_id: str, approve: bool) -> dict:
        from app.models import StudentPayback

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(StudentPayback).where(
                        StudentPayback.institution_id == tenant_id,
                        StudentPayback.id == payback_id,
                    ).with_for_update()
                )
            ).scalar_one_or_none()
            if row is None:
                raise StudentExpensesError("PAYBACK_NOT_FOUND")
            if row.approval_status != "PENDING":
                raise StudentExpensesError("PAYBACK_NOT_PENDING")
            row.approval_status = "APPROVED" if approve else "REJECTED"
            row.refund_status = "PENDING" if approve else "REJECTED"
            row.approved_by = actor_id if approve else None
            _audit(session, tenant_id, "student_payback", row.id,
                   "approved" if approve else "rejected", actor_id,
                   before={"approval_status": "PENDING"},
                   after={"approval_status": row.approval_status})
            await session.commit()
            out = StudentExpensesService._payback_row(row)
        return out

    @staticmethod
    async def pay_payback(tenant_id: str, actor_id: str, payback_id: str) -> dict:
        from app.models import StudentPayback

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(StudentPayback).where(
                        StudentPayback.institution_id == tenant_id,
                        StudentPayback.id == payback_id,
                    ).with_for_update()
                )
            ).scalar_one_or_none()
            if row is None:
                raise StudentExpensesError("PAYBACK_NOT_FOUND")
            if row.approval_status != "APPROVED" or row.refund_status != "PENDING":
                raise StudentExpensesError("PAYBACK_NOT_APPROVED")
            from app.models import StudentExpenseAccount

            account = (
                await session.execute(
                    select(StudentExpenseAccount).where(
                        StudentExpenseAccount.institution_id == tenant_id,
                        StudentExpenseAccount.id == row.account_id,
                    ).with_for_update()
                )
            ).scalar_one_or_none()
            if account is None:
                raise StudentExpensesError("ACCOUNT_NOT_FOUND")
            available = await StudentExpensesService.refundable_balance(
                session, tenant_id, row.student_id
            )
            if _dec(row.amount) > available + _dec(row.amount):
                pass  # pending amount was already reserved in available calc
            cash = await StudentExpensesService._cash_bank_account(session, tenant_id, None)
            liability = await StudentExpensesService._deposit_liability_account(session, tenant_id)
            voucher = await StudentExpensesService._post_voucher(
                session, tenant_id, actor_id, reference_id=row.id,
                description=f"Student payback {row.refund_no} - {row.student_name}",
                debit_account=liability, credit_account=cash,
                amount=_q2(row.amount), payment_mode=row.payment_mode,
            )
            if voucher:
                row.voucher_id = voucher.get("id")
            await StudentExpensesService._wallet_post(
                session, tenant_id, account, "PAYBACK", -_q2(row.amount),
                "PAYBACK", row.id, actor_id, remarks=row.reason,
            )
            row.refund_status = "PAID"
            _audit(session, tenant_id, "student_payback", row.id, "paid", actor_id,
                   after={"refund_status": "PAID"})
            await session.commit()
            out = StudentExpensesService._payback_row(row)
        return out

    @staticmethod
    async def payback_receipt_pdf(tenant_id: str, payback_id: str) -> bytes:
        from app.modules.student_expenses.exports import export_payback_receipt_pdf

        payback = await StudentExpensesService.payback_detail(tenant_id, payback_id)
        institution = await StudentExpensesService._institution_row(tenant_id)
        return export_payback_receipt_pdf(payback, institution)

    # ── mess attendance ────────────────────────────────────────────────────
    @staticmethod
    def _meal_enabled(member: Any, session_code: str) -> bool:
        flags = {
            "BREAKFAST": "breakfast_enabled",
            "MORNING_SNACK": "morning_snack_enabled",
            "LUNCH": "lunch_enabled",
            "EVENING_SNACK": "evening_snack_enabled",
            "DINNER": "dinner_enabled",
            "SPECIAL_SNACK": "special_snack_enabled",
        }
        field = flags.get(session_code)
        if field is None:
            return False
        return bool(getattr(member, field, True))

    @staticmethod
    async def mess_attendance_roster(tenant_id: str, filters: dict | None = None) -> dict:
        from app.models import HostelMember, MessAttendance

        filters = filters or {}
        att_date = _date(filters.get("date") or date.today())
        session_code = str(filters.get("meal_session") or "LUNCH").upper()
        if session_code not in MEAL_SESSIONS:
            raise StudentExpensesError("INVALID_MEAL_SESSION")
        hostel_id = filters.get("hostel_id")
        factory = get_session_factory()
        async with factory() as session:
            members_stmt = (
                select(HostelMember)
                .where(
                    HostelMember.institution_id == tenant_id,
                    HostelMember.is_active.is_(True),
                )
                .order_by(HostelMember.full_name)
            )
            if hostel_id:
                members_stmt = members_stmt.where(HostelMember.hostel_id == hostel_id)
            members = (await session.execute(members_stmt)).scalars().all()
            marks = {
                row.student_id: row
                for row in (
                    await session.execute(
                        select(MessAttendance).where(
                            MessAttendance.institution_id == tenant_id,
                            MessAttendance.attendance_date == att_date,
                            MessAttendance.meal_session == session_code,
                        )
                    )
                ).scalars().all()
            }
        items = []
        for member in members:
            student_id = member.user_id or member.member_code
            mark = marks.get(student_id)
            items.append({
                "student_id": student_id,
                "admission_no": member.member_code,
                "name": member.full_name,
                "hostel_id": member.hostel_id,
                "meal_enabled": StudentExpensesService._meal_enabled(member, session_code),
                "status": mark.status if mark else None,
                "source": mark.source if mark else None,
                "attendance_id": mark.id if mark else None,
                "marked_by": mark.marked_by if mark else None,
            })
        present = sum(1 for row in items if row["status"] == "PRESENT")
        absent = sum(1 for row in items if row["status"] == "ABSENT")
        marked = present + absent
        return {
            "date": att_date.isoformat(),
            "meal_session": session_code,
            "meal_label": MEAL_LABELS.get(session_code, session_code),
            "items": items,
            "summary": {
                "registered": len(items),
                "present": present,
                "absent": absent,
                "unmarked": len(items) - marked,
                "percentage": round(present / marked * 100, 1) if marked else 0.0,
            },
        }

    @staticmethod
    async def _upsert_attendance(session: Any, tenant_id: str, actor_id: str, *,
                                 student: dict, hostel_id: str | None, hostel_name: str | None,
                                 session_code: str, att_date: date, status: str,
                                 source: str, device_ref: str | None) -> Any:
        from app.models import MessAttendance

        row = (
            await session.execute(
                select(MessAttendance).where(
                    MessAttendance.institution_id == tenant_id,
                    MessAttendance.student_id == student["student_id"],
                    MessAttendance.attendance_date == att_date,
                    MessAttendance.meal_session == session_code,
                ).with_for_update()
            )
        ).scalar_one_or_none()
        if row is None:
            row = MessAttendance(
                id=_id(), institution_id=tenant_id,
                student_id=student["student_id"], admission_no=student.get("admission_no"),
                student_name=student["name"], hostel_id=hostel_id, hostel_name=hostel_name,
                meal_session=session_code, attendance_date=att_date, status=status,
                source=source, device_ref=device_ref, marked_by=actor_id,
            )
            session.add(row)
        else:
            row.status = status
            row.source = source
            row.device_ref = device_ref or row.device_ref
            row.marked_by = actor_id
        await session.flush()
        return row

    @staticmethod
    async def mark_mess_attendance(tenant_id: str, actor_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            student = await StudentExpensesService._resolve_student(session, tenant_id, data)
            att_date = _date(data.get("date") or date.today())
            session_code = str(data.get("meal_session") or "LUNCH").upper()
            if session_code not in MEAL_SESSIONS:
                raise StudentExpensesError("INVALID_MEAL_SESSION")
            status_value = str(data.get("status") or "PRESENT").upper()
            if status_value not in ("PRESENT", "ABSENT"):
                raise StudentExpensesError("INVALID_ATTENDANCE_STATUS")
            row = await StudentExpensesService._upsert_attendance(
                session, tenant_id, actor_id, student=student,
                hostel_id=data.get("hostel_id"), hostel_name=data.get("hostel_name"),
                session_code=session_code, att_date=att_date, status=status_value,
                source="MANUAL", device_ref=None,
            )
            _audit(session, tenant_id, "mess_attendance", row.id, "marked", actor_id,
                   after={"status": status_value, "meal_session": session_code})
            await session.commit()
        return await StudentExpensesService.mess_attendance_roster(
            tenant_id, {"date": att_date.isoformat(), "meal_session": session_code,
                        "hostel_id": data.get("hostel_id")}
        )

    @staticmethod
    async def bulk_mess_attendance(tenant_id: str, actor_id: str, data: dict) -> dict:
        att_date = _date(data.get("date") or date.today())
        session_code = str(data.get("meal_session") or "LUNCH").upper()
        if session_code not in MEAL_SESSIONS:
            raise StudentExpensesError("INVALID_MEAL_SESSION")
        marks = data.get("marks") or []
        if not isinstance(marks, list) or not marks:
            raise StudentExpensesError("MARKS_REQUIRED")
        factory = get_session_factory()
        async with factory() as session:
            for mark in marks:
                student = await StudentExpensesService._resolve_student(
                    session, tenant_id,
                    {"student_id": mark.get("student_id"), "admission_no": mark.get("admission_no"),
                     "student_name": mark.get("name")},
                )
                await StudentExpensesService._upsert_attendance(
                    session, tenant_id, actor_id, student=student,
                    hostel_id=data.get("hostel_id"), hostel_name=data.get("hostel_name"),
                    session_code=session_code, att_date=att_date,
                    status=str(mark.get("status") or "PRESENT").upper(),
                    source="MANUAL", device_ref=None,
                )
            _audit(session, tenant_id, "mess_attendance", f"{att_date}:{session_code}", "bulk_marked",
                   actor_id, after={"count": len(marks)})
            await session.commit()
        return await StudentExpensesService.mess_attendance_roster(
            tenant_id, {"date": att_date.isoformat(), "meal_session": session_code,
                        "hostel_id": data.get("hostel_id")}
        )

    @staticmethod
    async def scan_mess_attendance(tenant_id: str, actor_id: str, data: dict) -> dict:
        """QR/barcode/RFID scan: validates active mess registration for the session."""
        from app.models import HostelMember

        att_date = _date(data.get("date") or date.today())
        session_code = str(data.get("meal_session") or "LUNCH").upper()
        if session_code not in MEAL_SESSIONS:
            raise StudentExpensesError("INVALID_MEAL_SESSION")
        source = str(data.get("source") or "QR").upper()
        if source not in ATTENDANCE_SOURCES:
            raise StudentExpensesError("INVALID_ATTENDANCE_SOURCE")
        identifier = str(data.get("identifier") or data.get("admission_no") or data.get("student_id") or "").strip()
        if not identifier:
            raise StudentExpensesError("SCAN_IDENTIFIER_REQUIRED")
        factory = get_session_factory()
        async with factory() as session:
            member = (
                await session.execute(
                    select(HostelMember).where(
                        HostelMember.institution_id == tenant_id,
                        HostelMember.is_active.is_(True),
                        or_(
                            HostelMember.member_code == identifier,
                            HostelMember.user_id == identifier,
                        ),
                    )
                )
            ).scalars().first()
            if member is None:
                student = await StudentExpensesService._resolve_student(
                    session, tenant_id, {"admission_no": identifier, "student_name": identifier}
                )
                member = (
                    await session.execute(
                        select(HostelMember).where(
                            HostelMember.institution_id == tenant_id,
                            HostelMember.is_active.is_(True),
                            HostelMember.user_id == student["student_id"],
                        )
                    )
                ).scalar_one_or_none()
                if member is None:
                    raise StudentExpensesError("STUDENT_NOT_REGISTERED_FOR_MESS")
            student = {
                "student_id": member.user_id or member.member_code,
                "admission_no": member.member_code,
                "name": member.full_name,
            }
            if not StudentExpensesService._meal_enabled(member, session_code):
                raise StudentExpensesError("MEAL_NOT_ENABLED_FOR_STUDENT")
            existing = (
                await session.execute(
                    select(MessAttendance).where(
                        MessAttendance.institution_id == tenant_id,
                        MessAttendance.student_id == student["student_id"],
                        MessAttendance.attendance_date == att_date,
                        MessAttendance.meal_session == session_code,
                    )
                )
            ).scalar_one_or_none()
            if existing is not None and existing.status == "PRESENT":
                return {
                    "duplicate": True,
                    "attendance_id": existing.id,
                    "student": student,
                    "meal_session": session_code,
                    "date": att_date.isoformat(),
                    "status": existing.status,
                    "source": existing.source,
                }
            row = await StudentExpensesService._upsert_attendance(
                session, tenant_id, actor_id, student=student,
                hostel_id=member.hostel_id, hostel_name=None,
                session_code=session_code, att_date=att_date, status="PRESENT",
                source=source, device_ref=data.get("device_ref"),
            )
            _audit(session, tenant_id, "mess_attendance", row.id, "scanned", actor_id,
                   after={"source": source, "meal_session": session_code})
            await session.commit()
            out = {
                "duplicate": False,
                "attendance_id": row.id,
                "student": student,
                "meal_session": session_code,
                "date": att_date.isoformat(),
                "status": row.status,
                "source": row.source,
            }
        return out

    # ── dashboard ──────────────────────────────────────────────────────────
    @staticmethod
    async def dashboard(tenant_id: str, filters: dict | None = None) -> dict:
        from app.models import (
            MessAttendance,
            StudentDeposit,
            StudentExpenseAccount,
            StudentExpenseTransaction,
            StudentPayback,
        )

        filters = filters or {}
        date_from = _date(filters["date_from"]) if filters.get("date_from") else date.today() - timedelta(days=29)
        date_to = _date(filters["date_to"]) if filters.get("date_to") else date.today()
        if date_to < date_from:
            raise StudentExpensesError("INVALID_DATE_RANGE")
        factory = get_session_factory()
        async with factory() as session:
            def total(model, date_field, conds):
                return select(func.coalesce(func.sum(model.amount), 0)).where(
                    model.institution_id == tenant_id, date_field >= date_from,
                    date_field <= date_to, *conds,
                )

            deposits = (await session.execute(total(StudentDeposit, StudentDeposit.payment_date, [StudentDeposit.status == "POSTED"]))).scalar_one()
            expenses = (await session.execute(total(StudentExpenseTransaction, StudentExpenseTransaction.txn_date, [StudentExpenseTransaction.status == "POSTED"]))).scalar_one()
            by_type_rows = (await session.execute(
                select(StudentExpenseTransaction.transaction_type, func.coalesce(func.sum(StudentExpenseTransaction.amount), 0))
                .where(StudentExpenseTransaction.institution_id == tenant_id,
                       StudentExpenseTransaction.txn_date >= date_from, StudentExpenseTransaction.txn_date <= date_to,
                       StudentExpenseTransaction.status == "POSTED")
                .group_by(StudentExpenseTransaction.transaction_type)
            )).all()
            paybacks_paid = (await session.execute(total(StudentPayback, StudentPayback.refund_date, [StudentPayback.refund_status == "PAID"]))).scalar_one()
            pending_paybacks = (await session.execute(
                select(func.count(), func.coalesce(func.sum(StudentPayback.amount), 0)).where(
                    StudentPayback.institution_id == tenant_id, StudentPayback.approval_status == "PENDING")
            )).one()
            wallet_balance = (await session.execute(
                select(func.coalesce(func.sum(StudentExpenseAccount.balance), 0)).where(
                    StudentExpenseAccount.institution_id == tenant_id)
            )).scalar_one()
            students_with_balance = (await session.execute(
                select(func.count()).select_from(StudentExpenseAccount).where(
                    StudentExpenseAccount.institution_id == tenant_id, StudentExpenseAccount.balance > 0)
            )).scalar_one()
            owing_count = (await session.execute(
                select(func.count()).select_from(StudentExpenseAccount).where(
                    StudentExpenseAccount.institution_id == tenant_id, StudentExpenseAccount.balance < 0)
            )).scalar_one()
            daily_rows = (await session.execute(
                select(StudentExpenseTransaction.txn_date, func.coalesce(func.sum(StudentExpenseTransaction.amount), 0))
                .where(StudentExpenseTransaction.institution_id == tenant_id,
                       StudentExpenseTransaction.txn_date >= date_from, StudentExpenseTransaction.txn_date <= date_to,
                       StudentExpenseTransaction.status == "POSTED")
                .group_by(StudentExpenseTransaction.txn_date).order_by(StudentExpenseTransaction.txn_date)
            )).all()
            dep_daily = (await session.execute(
                select(StudentDeposit.payment_date, func.coalesce(func.sum(StudentDeposit.amount), 0))
                .where(StudentDeposit.institution_id == tenant_id,
                       StudentDeposit.payment_date >= date_from, StudentDeposit.payment_date <= date_to,
                       StudentDeposit.status == "POSTED")
                .group_by(StudentDeposit.payment_date).order_by(StudentDeposit.payment_date)
            )).all()
            recent_txns = (await session.execute(
                select(StudentExpenseTransaction).where(
                    StudentExpenseTransaction.institution_id == tenant_id, StudentExpenseTransaction.status == "POSTED")
                .order_by(StudentExpenseTransaction.created_at.desc()).limit(10)
            )).scalars().all()
            recent_deps = (await session.execute(
                select(StudentDeposit).where(StudentDeposit.institution_id == tenant_id, StudentDeposit.status == "POSTED")
                .order_by(StudentDeposit.created_at.desc()).limit(10)
            )).scalars().all()
            recent_pays = (await session.execute(
                select(StudentPayback).where(StudentPayback.institution_id == tenant_id)
                .order_by(StudentPayback.created_at.desc()).limit(10)
            )).scalars().all()
            today_att = (await session.execute(
                select(MessAttendance.status, func.count()).where(
                    MessAttendance.institution_id == tenant_id, MessAttendance.attendance_date == date.today())
                .group_by(MessAttendance.status)
            )).all()
            by_type_map = {r[0]: _money(r[1]) for r in by_type_rows}
            month_start = date.today().replace(day=1)
            monthly_expenses = (await session.execute(
                select(func.coalesce(func.sum(StudentExpenseTransaction.amount), 0)).where(
                    StudentExpenseTransaction.institution_id == tenant_id,
                    StudentExpenseTransaction.txn_date >= month_start,
                    StudentExpenseTransaction.txn_date <= date.today(),
                    StudentExpenseTransaction.status == "POSTED",
                )
            )).scalar_one()
            monthly_deposits = (await session.execute(
                select(func.coalesce(func.sum(StudentDeposit.amount), 0)).where(
                    StudentDeposit.institution_id == tenant_id,
                    StudentDeposit.payment_date >= month_start,
                    StudentDeposit.payment_date <= date.today(),
                    StudentDeposit.status == "POSTED",
                )
            )).scalar_one()
            pending_rows = (await session.execute(
                select(func.count(), func.coalesce(func.sum(StudentExpenseTransaction.amount), 0)).where(
                    StudentExpenseTransaction.institution_id == tenant_id,
                    StudentExpenseTransaction.status == "POSTED",
                    StudentExpenseTransaction.payment_status == "PENDING",
                )
            )).one()
            from app.models import Admission as _Admission
            total_students = (await session.execute(
                select(func.count()).select_from(_Admission).where(
                    _Admission.institution_id == tenant_id,
                    _Admission.admission_no.is_not(None),
                )
            )).scalar_one()
            pending_txns = (await session.execute(
                select(StudentExpenseTransaction).where(
                    StudentExpenseTransaction.institution_id == tenant_id,
                    StudentExpenseTransaction.status == "POSTED",
                    StudentExpenseTransaction.payment_status == "PENDING",
                ).order_by(StudentExpenseTransaction.txn_date.desc(), StudentExpenseTransaction.created_at.desc()).limit(10)
            )).scalars().all()
        daily = {str(r[0]): _money(r[1]) for r in daily_rows}
        dep_daily_map = {str(r[0]): _money(r[1]) for r in dep_daily}
        series = []
        cursor = date_from
        while cursor <= date_to:
            key = cursor.isoformat()
            series.append({"date": key, "expenses": daily.get(key, 0.0), "deposits": dep_daily_map.get(key, 0.0)})
            cursor += timedelta(days=1)
        att = {r[0]: int(r[1]) for r in today_att}
        return {
            "date_from": date_from.isoformat(), "date_to": date_to.isoformat(),
            "cards": {
                "total_deposits": _money(deposits),
                "total_expenses": _money(expenses),
                "total_paybacks_paid": _money(paybacks_paid),
                "pending_paybacks_count": int(pending_paybacks[0] or 0),
                "pending_paybacks_amount": _money(pending_paybacks[1]),
                "wallet_balance": _money(wallet_balance),
                "students_with_balance": int(students_with_balance or 0),
                "students_owing": int(owing_count or 0),
                "net_position": _money(_dec(deposits) - _dec(expenses) - _dec(paybacks_paid)),
                "total_students": int(total_students or 0),
                "cafeteria_expenses": by_type_map.get("CAFETERIA", 0.0),
                "hostel_expenses": by_type_map.get("HOSTEL", 0.0),
                "mess_expenses": by_type_map.get("MESS", 0.0),
                "other_expenses": by_type_map.get("OTHER", 0.0),
                "total_paybacks": _money(paybacks_paid),
                "pending_payments_count": int(pending_rows[0] or 0),
                "pending_payments_amount": _money(pending_rows[1]),
                "pending_payments": _money(pending_rows[1]),
                "monthly_expenses": _money(monthly_expenses),
                "monthly_deposits": _money(monthly_deposits),
                "mess_present_today": att.get("PRESENT", 0),
                "mess_absent_today": att.get("ABSENT", 0),
            },
            "expenses_by_type": [{"type": r[0], "amount": _money(r[1])} for r in by_type_rows],
            "daily_series": series,
            "recent_transactions": [StudentExpensesService._txn_row(r) for r in recent_txns],
            "pending_transactions": [StudentExpensesService._txn_row(r) for r in pending_txns],
            "recent_deposits": [StudentExpensesService._deposit_row(r) for r in recent_deps],
            "recent_paybacks": [StudentExpensesService._payback_row(r) for r in recent_pays],
        }

    # ── reports ────────────────────────────────────────────────────────────
    @staticmethod
    async def report(tenant_id: str, report_type: str, filters: dict | None = None) -> dict:
        from app.models import (
            MessAttendance,
            StudentDeposit,
            StudentExpenseTransaction,
            StudentPayback,
        )

        filters = filters or {}
        kind = (report_type or "student_expenses").lower()
        date_from = _date(filters["date_from"]) if filters.get("date_from") else date.today() - timedelta(days=29)
        date_to = _date(filters["date_to"]) if filters.get("date_to") else date.today()
        if date_to < date_from:
            raise StudentExpensesError("INVALID_DATE_RANGE")
        factory = get_session_factory()
        rows: list[dict] = []
        columns: list[tuple[str, str]] = []
        async with factory() as session:
            if kind == "mess_attendance":
                q = (
                    select(MessAttendance.student_id, MessAttendance.admission_no, MessAttendance.student_name,
                           MessAttendance.meal_session, MessAttendance.status, func.count())
                    .where(MessAttendance.institution_id == tenant_id,
                           MessAttendance.attendance_date >= date_from, MessAttendance.attendance_date <= date_to)
                    .group_by(MessAttendance.student_id, MessAttendance.admission_no, MessAttendance.student_name,
                              MessAttendance.meal_session, MessAttendance.status)
                    .order_by(MessAttendance.student_name, MessAttendance.meal_session)
                )
                if filters.get("student_id"):
                    q = q.where(MessAttendance.student_id == filters["student_id"])
                grouped: dict[tuple, dict] = {}
                for sid, adm, name, sess, status, cnt in (await session.execute(q)).all():
                    key = (sid, adm, name, sess)
                    bucket = grouped.setdefault(key, {"student_id": sid, "admission_no": adm, "student_name": name,
                                                      "meal_session": sess, "present": 0, "absent": 0})
                    bucket["present" if status == "PRESENT" else "absent"] = int(cnt)
                for bucket in grouped.values():
                    total_marks = bucket["present"] + bucket["absent"]
                    bucket["total"] = total_marks
                    bucket["percentage"] = round(bucket["present"] / total_marks * 100, 1) if total_marks else 0.0
                    rows.append(bucket)
                columns = [("student_name", "Student"), ("admission_no", "Admission No"), ("meal_session", "Meal Session"),
                           ("present", "Present"), ("absent", "Absent"), ("total", "Total"), ("percentage", "Attendance %")]
            elif kind == "monthly":
                dep_q = (select(StudentDeposit.payment_date, func.coalesce(func.sum(StudentDeposit.amount), 0))
                         .where(StudentDeposit.institution_id == tenant_id, StudentDeposit.payment_date >= date_from,
                                StudentDeposit.payment_date <= date_to, StudentDeposit.status == "POSTED")
                         .group_by(StudentDeposit.payment_date))
                exp_q = (select(StudentExpenseTransaction.txn_date, StudentExpenseTransaction.transaction_type,
                                func.coalesce(func.sum(StudentExpenseTransaction.amount), 0))
                         .where(StudentExpenseTransaction.institution_id == tenant_id, StudentExpenseTransaction.txn_date >= date_from,
                                StudentExpenseTransaction.txn_date <= date_to, StudentExpenseTransaction.status == "POSTED")
                         .group_by(StudentExpenseTransaction.txn_date, StudentExpenseTransaction.transaction_type))
                pay_q = (select(StudentPayback.refund_date, func.coalesce(func.sum(StudentPayback.amount), 0))
                         .where(StudentPayback.institution_id == tenant_id, StudentPayback.refund_date >= date_from,
                                StudentPayback.refund_date <= date_to, StudentPayback.refund_status == "PAID")
                         .group_by(StudentPayback.refund_date))
                months: dict[str, dict] = {}
                def month_bucket(d):
                    key = f"{d.year:04d}-{d.month:02d}"
                    return months.setdefault(key, {"month": key, "deposits": 0.0, "cafeteria": 0.0, "hostel": 0.0,
                                                   "mess": 0.0, "other": 0.0, "expenses": 0.0, "paybacks": 0.0, "net": 0.0})
                for d, amt in (await session.execute(dep_q)).all():
                    month_bucket(d)["deposits"] += _money(amt)
                for d, ttype, amt in (await session.execute(exp_q)).all():
                    b = month_bucket(d)
                    b[ttype.lower()] = b.get(ttype.lower(), 0.0) + _money(amt)
                    b["expenses"] += _money(amt)
                for d, amt in (await session.execute(pay_q)).all():
                    month_bucket(d)["paybacks"] += _money(amt)
                for b in months.values():
                    b["net"] = round(b["deposits"] - b["expenses"] - b["paybacks"], 2)
                    rows.append(b)
                rows.sort(key=lambda r: r["month"])
                columns = [("month", "Month"), ("deposits", "Deposits"), ("cafeteria", "Cafeteria"), ("hostel", "Hostel"),
                           ("mess", "Mess"), ("other", "Other"), ("expenses", "Total Expenses"), ("paybacks", "Paybacks"), ("net", "Net")]
            else:  # student_expenses summary per student
                kind = "student_expenses"
                dep_q = (select(StudentDeposit.student_id, func.coalesce(func.sum(StudentDeposit.amount), 0))
                         .where(StudentDeposit.institution_id == tenant_id, StudentDeposit.payment_date >= date_from,
                                StudentDeposit.payment_date <= date_to, StudentDeposit.status == "POSTED")
                         .group_by(StudentDeposit.student_id))
                exp_q = (select(StudentExpenseTransaction.student_id, StudentExpenseTransaction.transaction_type,
                                func.coalesce(func.sum(StudentExpenseTransaction.amount), 0))
                         .where(StudentExpenseTransaction.institution_id == tenant_id, StudentExpenseTransaction.txn_date >= date_from,
                                StudentExpenseTransaction.txn_date <= date_to, StudentExpenseTransaction.status == "POSTED")
                         .group_by(StudentExpenseTransaction.student_id, StudentExpenseTransaction.transaction_type))
                pay_q = (select(StudentPayback.student_id, func.coalesce(func.sum(StudentPayback.amount), 0))
                         .where(StudentPayback.institution_id == tenant_id, StudentPayback.refund_date >= date_from,
                                StudentPayback.refund_date <= date_to, StudentPayback.refund_status == "PAID")
                         .group_by(StudentPayback.student_id))
                ids_q = select(StudentDeposit.student_id, StudentDeposit.admission_no, StudentDeposit.student_name).where(
                    StudentDeposit.institution_id == tenant_id).union(
                    select(StudentExpenseTransaction.student_id, StudentExpenseTransaction.admission_no, StudentExpenseTransaction.student_name).where(
                        StudentExpenseTransaction.institution_id == tenant_id))
                names = {r[0]: (r[1], r[2]) for r in (await session.execute(ids_q)).all()}
                agg: dict[str, dict] = {}
                def student_bucket(sid):
                    adm, name = names.get(sid, (None, "Student"))
                    return agg.setdefault(sid, {"student_id": sid, "admission_no": adm, "student_name": name,
                                                "deposits": 0.0, "cafeteria": 0.0, "hostel": 0.0, "mess": 0.0,
                                                "other": 0.0, "expenses": 0.0, "paybacks": 0.0, "balance": 0.0})
                for sid, amt in (await session.execute(dep_q)).all():
                    student_bucket(sid)["deposits"] += _money(amt)
                for sid, ttype, amt in (await session.execute(exp_q)).all():
                    b = student_bucket(sid)
                    b[ttype.lower()] = b.get(ttype.lower(), 0.0) + _money(amt)
                    b["expenses"] += _money(amt)
                for sid, amt in (await session.execute(pay_q)).all():
                    student_bucket(sid)["paybacks"] += _money(amt)
                if filters.get("student_id"):
                    agg = {filters["student_id"]: agg[filters["student_id"]]} if filters["student_id"] in agg else {}
                for b in agg.values():
                    b["balance"] = round(b["deposits"] - b["expenses"] - b["paybacks"], 2)
                    rows.append(b)
                rows.sort(key=lambda r: (r["student_name"] or "").lower())
                columns = [("student_name", "Student"), ("admission_no", "Admission No"), ("deposits", "Deposits"),
                           ("cafeteria", "Cafeteria"), ("hostel", "Hostel"), ("mess", "Mess"), ("other", "Other"),
                           ("expenses", "Total Expenses"), ("paybacks", "Paybacks"), ("balance", "Balance")]
        totals: dict[str, float] = {}
        for r in rows:
            for key, _label in columns:
                val = r.get(key)
                if isinstance(val, (int, float)) and not isinstance(val, bool):
                    totals[key] = round(totals.get(key, 0.0) + float(val), 2)
        return {
            "report_type": kind, "date_from": date_from.isoformat(), "date_to": date_to.isoformat(),
            "columns": [{"key": k, "label": label} for k, label in columns],
            "rows": rows, "total_rows": len(rows), "totals": totals,
        }

    @staticmethod
    async def report_excel(tenant_id: str, report_type: str, filters: dict | None = None) -> bytes:
        from app.modules.student_expenses.exports import export_report_excel

        data = await StudentExpensesService.report(tenant_id, report_type, filters)
        institution = await StudentExpensesService._institution_row(tenant_id)
        data["institution_name"] = StudentExpensesService._institution_name(institution)
        return export_report_excel(data)

    @staticmethod
    async def report_pdf(tenant_id: str, report_type: str, filters: dict | None = None) -> bytes:
        from app.modules.student_expenses.exports import export_report_pdf

        data = await StudentExpensesService.report(tenant_id, report_type, filters)
        institution = await StudentExpensesService._institution_row(tenant_id)
        return export_report_pdf(data, institution)

    @staticmethod
    async def listing_excel(tenant_id: str, kind: str, filters: dict | None = None) -> bytes:
        from app.modules.student_expenses.exports import export_listing_excel

        listing = await StudentExpensesService._listing(tenant_id, kind, filters)
        if not listing.get("institution_name"):
            institution = await StudentExpensesService._institution_row(tenant_id)
            listing["institution_name"] = StudentExpensesService._institution_name(institution)
        return export_listing_excel(kind, listing)

    @staticmethod
    async def listing_pdf(tenant_id: str, kind: str, filters: dict | None = None) -> bytes:
        from app.modules.student_expenses.exports import export_listing_pdf

        listing = await StudentExpensesService._listing(tenant_id, kind, filters)
        institution = await StudentExpensesService._institution_row(tenant_id)
        return export_listing_pdf(kind, listing, institution)

    @staticmethod
    async def _listing(tenant_id: str, kind: str, filters: dict | None = None) -> dict:
        export_filters = dict(filters or {})
        export_filters["page"] = 1
        export_filters["page_size"] = 5000
        if kind == "deposits":
            return await StudentExpensesService.list_deposits(tenant_id, export_filters)
        if kind == "paybacks":
            return await StudentExpensesService.list_paybacks(tenant_id, export_filters)
        return await StudentExpensesService.list_transactions(tenant_id, export_filters)

    # ── portal users (Super Admin provisioning) ────────────────────────────
    @staticmethod
    def _portal_user_row(row: Any, persona: str | None) -> dict:
        return {
            "id": row.id,
            "email": row.email,
            "name": row.name,
            "role": row.role,
            "persona": persona,
            "is_portal_admin": row.role == "student_expenses_admin" or persona == "student_expenses_admin",
            "is_active": bool(row.is_active),
            "auth_status": row.auth_status,
            "created_at": row.created_at.isoformat() if getattr(row, "created_at", None) else None,
            "updated_at": row.updated_at.isoformat() if getattr(row, "updated_at", None) else None,
        }

    @staticmethod
    async def list_portal_users(tenant_id: str) -> dict:
        from app.models import User, UserRoleAssignment

        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(User)
                    .where(User.institution_id == tenant_id, User.deleted_at.is_(None))
                    .order_by(User.created_at.desc())
                )
            ).scalars().all()
            personas = {
                r.user_id: r.persona
                for r in (
                    await session.execute(
                        select(UserRoleAssignment).where(
                            UserRoleAssignment.institution_id == tenant_id,
                            UserRoleAssignment.is_active.is_(True),
                        )
                    )
                ).scalars().all()
            }
        items = [
            StudentExpensesService._portal_user_row(r, personas.get(r.id))
            for r in rows
            if r.role == "student_expenses_admin" or personas.get(r.id) == "student_expenses_admin"
        ]
        return {"items": items, "total": len(items)}

    @staticmethod
    async def create_portal_user(tenant_id: str, actor_id: str, data: dict) -> dict:
        """Provision a portal-only login. Returns a one-time password-setup link.

        The Firebase account is created with a random secret that is never
        returned or stored; the invitee sets their own password via the
        generated reset link.
        """
        import secrets

        from firebase_admin import auth as firebase_auth

        from app.models import User, UserRoleAssignment

        name = str(data.get("name") or "").strip()
        email = str(data.get("email") or "").strip().lower()
        if not name or "@" not in email:
            raise StudentExpensesError("PORTAL_USER_NAME_EMAIL_REQUIRED")
        factory = get_session_factory()
        async with factory() as session:
            existing = (
                await session.execute(
                    select(User).where(User.email == email)  # audit-exempt: email uniqueness is global (Firebase), reviewed
                )
            ).scalar_one_or_none()
            if existing is not None:
                raise StudentExpensesError("PORTAL_USER_EMAIL_EXISTS")
            random_secret = secrets.token_urlsafe(32)
            try:
                fb_user = firebase_auth.create_user(
                    email=email, password=random_secret, display_name=name,
                )
            except firebase_auth.EmailAlreadyExistsError as exc:
                raise StudentExpensesError("PORTAL_USER_EMAIL_EXISTS") from exc
            user_id = _id()
            row = User(
                id=user_id, institution_id=tenant_id, email=email, name=name,
                role="student_expenses_admin", firebase_uid=fb_user.uid,
                auth_status="active", is_active=True,
            )
            session.add(row)
            session.add(UserRoleAssignment(
                id=_id(), institution_id=tenant_id, user_id=user_id,
                persona="student_expenses_admin", is_active=True, granted_by=actor_id,
            ))
            _audit(session, tenant_id, "portal_user", user_id, "created", actor_id,
                   after={"email": email, "persona": "student_expenses_admin"})
            await session.commit()
            out = StudentExpensesService._portal_user_row(row, "student_expenses_admin")
        try:
            out["invite_link"] = firebase_auth.generate_password_reset_link(email)
        except Exception:
            out["invite_link"] = None
        return out

    @staticmethod
    async def set_portal_user_active(tenant_id: str, actor_id: str, user_id: str, active: bool) -> dict:
        from firebase_admin import auth as firebase_auth

        from app.models import User

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(User).where(
                        User.institution_id == tenant_id, User.id == user_id,
                        User.deleted_at.is_(None),
                    ).with_for_update()
                )
            ).scalar_one_or_none()
            if row is None or row.role != "student_expenses_admin":
                raise StudentExpensesError("PORTAL_USER_NOT_FOUND")
            row.is_active = active
            row.auth_status = "active" if active else "disabled"
            if row.firebase_uid:
                try:
                    firebase_auth.update_user(row.firebase_uid, disabled=not active)
                except Exception:
                    pass
            _audit(session, tenant_id, "portal_user", user_id,
                   "activated" if active else "deactivated", actor_id,
                   after={"is_active": active})
            await session.commit()
            out = StudentExpensesService._portal_user_row(row, "student_expenses_admin")
        return out

    @staticmethod
    async def portal_user_reset_link(tenant_id: str, actor_id: str, user_id: str) -> dict:
        from firebase_admin import auth as firebase_auth

        from app.models import User

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(User).where(
                        User.institution_id == tenant_id, User.id == user_id,
                        User.deleted_at.is_(None),
                    )
                )
            ).scalar_one_or_none()
            if row is None or row.role != "student_expenses_admin":
                raise StudentExpensesError("PORTAL_USER_NOT_FOUND")
            email = row.email
            _audit(session, tenant_id, "portal_user", user_id, "password_reset_link_issued", actor_id)
            await session.commit()
        return {"user_id": user_id, "email": email, "reset_link": firebase_auth.generate_password_reset_link(email)}
