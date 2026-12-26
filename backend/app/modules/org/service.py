"""Group Executive Overview analytics — real ORM tables, read-only sessions only.

Exact formulas (all filtered by verified institution_id IN (...) and date window):
  active_students   COUNT(DISTINCT student_profiles.user_id) JOIN users
                    WHERE users.is_active AND users.deleted_at IS NULL
  active_employees  COUNT(employees.id) WHERE is_active AND deleted_at IS NULL
  active_enrollments COUNT(enrollments.id) WHERE status='active'
  sessions_held     COUNT(attendance_sessions.id) WHERE status != 'cancelled'
                    and (started_at OR created_at) in window
  attendance        attendance_records (status='present') / all attendance_records
                    for sessions in window
  gross_revenue     SUM(fee_receipts.amount) WHERE cancelled_at IS NULL
                    and received_at in window (income vouchers NOT added: they are
                    the fee-to-ledger bridge and would double-count)
  refunds_total     SUM(fee_refunds.amount) WHERE status IN ('approved','paid')
                    and COALESCE(paid_at, updated_at) in window
  direct_revenue    gross_revenue - refunds_total (net revenue)
  direct_expense    SUM(voucher_lines.debit) JOIN vouchers, accounts, account_heads
                    WHERE account_heads.category='EXPENSE', vouchers.status IN
                    ('POSTED','APPROVED'), cancelled_at IS NULL, voucher_date in window
  admissions        COUNT(admissions.id) WHERE deleted_at IS NULL,
                    state NOT IN ('cancelled','rejected'), created_at in window
"""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import case, func, select

from app.models.accounts import Account, AccountHead, Voucher, VoucherLine
from app.models.admission import Admission
from app.models.attendance_session import AttendanceRecord, AttendanceSession
from app.models.employee import Employee
from app.models.enrollment import Enrollment
from app.models.fee import FeeReceipt, FeeRefund
from app.models.student_profile import StudentProfile
from app.models.user import User

ZERO = Decimal("0")


def _window(from_date: date, to_date: date) -> tuple[datetime, datetime]:
    start = datetime.combine(from_date, time.min).replace(tzinfo=None)
    end = datetime.combine(to_date, time.max).replace(tzinfo=None)
    return start, end


def _money(value: Any) -> Decimal:
    if value is None:
        return ZERO
    return Decimal(str(value)).quantize(Decimal("0.01"))


def _out(value: Any) -> float:
    return float(_money(value))


async def _metrics(
    session: Any, ids: list[str], from_date: date, to_date: date
) -> dict[str, dict[str, Any]]:
    start, end = _window(from_date, to_date)
    out: dict[str, dict[str, Any]] = {
        i: {
            "active_students": 0,
            "active_employees": 0,
            "active_enrollments": 0,
            "sessions_held": 0,
            "attendance_records_total": 0,
            "attendance_present": 0,
            "gross_revenue": ZERO,
            "refunds_total": ZERO,
            "direct_revenue": ZERO,
            "direct_expense": ZERO,
            "admissions_total": 0,
            "admissions_enrolled": 0,
            "admissions_by_state": {},
        }
        for i in ids
    }

    for inst_id, count in (
        await session.execute(
            select(StudentProfile.institution_id, func.count(func.distinct(StudentProfile.user_id)))
            .join(User, User.id == StudentProfile.user_id)
            .where(
                StudentProfile.institution_id.in_(ids),
                User.is_active.is_(True),
                User.deleted_at.is_(None),
            )
            .group_by(StudentProfile.institution_id)
        )
    ).all():
        if inst_id in out:
            out[inst_id]["active_students"] = int(count)

    for inst_id, count in (
        await session.execute(
            select(Employee.institution_id, func.count(Employee.id))
            .where(
                Employee.institution_id.in_(ids),
                Employee.is_active.is_(True),
                Employee.deleted_at.is_(None),
            )
            .group_by(Employee.institution_id)
        )
    ).all():
        if inst_id in out:
            out[inst_id]["active_employees"] = int(count)

    for inst_id, count in (
        await session.execute(
            select(Enrollment.institution_id, func.count(Enrollment.id))
            .where(Enrollment.institution_id.in_(ids), Enrollment.status == "active")
            .group_by(Enrollment.institution_id)
        )
    ).all():
        if inst_id in out:
            out[inst_id]["active_enrollments"] = int(count)

    session_ts = case(
        (AttendanceSession.started_at.is_not(None), AttendanceSession.started_at),
        else_=AttendanceSession.created_at,
    )
    for inst_id, count in (
        await session.execute(
            select(AttendanceSession.institution_id, func.count(AttendanceSession.id))
            .where(
                AttendanceSession.institution_id.in_(ids),
                AttendanceSession.status != "cancelled",
                session_ts >= start,
                session_ts <= end,
            )
            .group_by(AttendanceSession.institution_id)
        )
    ).all():
        if inst_id in out:
            out[inst_id]["sessions_held"] = int(count)

    for inst_id, total, present in (
        await session.execute(
            select(
                AttendanceRecord.institution_id,
                func.count(AttendanceRecord.id),
                func.sum(case((AttendanceRecord.status == "present", 1), else_=0)),
            )
            .join(AttendanceSession, AttendanceSession.id == AttendanceRecord.session_id)
            .where(
                AttendanceRecord.institution_id.in_(ids),
                AttendanceSession.status != "cancelled",
                session_ts >= start,
                session_ts <= end,
            )
            .group_by(AttendanceRecord.institution_id)
        )
    ).all():
        if inst_id in out:
            out[inst_id]["attendance_records_total"] = int(total)
            out[inst_id]["attendance_present"] = int(present or 0)

    for inst_id, total in (
        await session.execute(
            select(FeeReceipt.institution_id, func.sum(FeeReceipt.amount))
            .where(
                FeeReceipt.institution_id.in_(ids),
                FeeReceipt.cancelled_at.is_(None),
                FeeReceipt.received_at >= start,
                FeeReceipt.received_at <= end,
            )
            .group_by(FeeReceipt.institution_id)
        )
    ).all():
        if inst_id in out:
            out[inst_id]["gross_revenue"] = _money(total)

    refund_ts = case(
        (FeeRefund.paid_at.is_not(None), FeeRefund.paid_at),
        else_=FeeRefund.updated_at,
    )
    for inst_id, total in (
        await session.execute(
            select(FeeRefund.institution_id, func.sum(FeeRefund.amount))
            .where(
                FeeRefund.institution_id.in_(ids),
                FeeRefund.status.in_(("approved", "paid")),
                refund_ts >= start,
                refund_ts <= end,
            )
            .group_by(FeeRefund.institution_id)
        )
    ).all():
        if inst_id in out:
            out[inst_id]["refunds_total"] = _money(total)

    for row in out.values():
        row["direct_revenue"] = row["gross_revenue"] - row["refunds_total"]

    for inst_id, total in (
        await session.execute(
            select(Voucher.institution_id, func.sum(VoucherLine.debit))
            .select_from(Voucher)
            .join(VoucherLine, VoucherLine.voucher_id == Voucher.id)
            .join(Account, Account.id == VoucherLine.account_id)
            .join(AccountHead, AccountHead.id == Account.head_id)
            .where(
                Voucher.institution_id.in_(ids),
                VoucherLine.institution_id.in_(ids),
                AccountHead.category == "EXPENSE",
                Voucher.status.in_(("POSTED", "APPROVED")),
                Voucher.cancelled_at.is_(None),
                Voucher.voucher_date >= from_date,
                Voucher.voucher_date <= to_date,
            )
            .group_by(Voucher.institution_id)
        )
    ).all():
        if inst_id in out:
            out[inst_id]["direct_expense"] = _money(total)

    for inst_id, state, count in (
        await session.execute(
            select(Admission.institution_id, Admission.state, func.count(Admission.id))
            .where(
                Admission.institution_id.in_(ids),
                Admission.deleted_at.is_(None),
                Admission.state.notin_(("cancelled", "rejected")),
                Admission.created_at >= start,
                Admission.created_at <= end,
            )
            .group_by(Admission.institution_id, Admission.state)
        )
    ).all():
        if inst_id in out:
            out[inst_id]["admissions_by_state"][state] = int(count)
            out[inst_id]["admissions_total"] += int(count)
            if state == "student":
                out[inst_id]["admissions_enrolled"] += int(count)

    return out


def _unit_row(inst: Any, m: dict[str, Any]) -> dict[str, Any]:
    total = m["attendance_records_total"]
    present = m["attendance_present"]
    return {
        "id": inst.id,
        "name": inst.name,
        "code": inst.code,
        "slug": inst.slug,
        "unit_type": getattr(inst, "unit_type", "academic"),
        "institution_type": inst.institution_type,
        **{
            **m,
            "gross_revenue": _out(m["gross_revenue"]),
            "refunds_total": _out(m["refunds_total"]),
            "direct_revenue": _out(m["direct_revenue"]),
            "direct_expense": _out(m["direct_expense"]),
        },
        "attendance_percent": round((present / total) * 100, 2) if total else None,
    }


def _totals(rows: list[dict[str, Any]]) -> dict[str, Any]:
    keys = (
        "active_students", "active_employees", "active_enrollments", "sessions_held",
        "attendance_records_total", "attendance_present", "admissions_total",
        "admissions_enrolled",
    )
    total = {k: sum(int(r[k]) for r in rows) for k in keys}
    for k in ("gross_revenue", "refunds_total", "direct_revenue", "direct_expense"):
        total[k] = float(sum((_money(r[k]) for r in rows), ZERO))
    att_total = total["attendance_records_total"]
    total["attendance_percent"] = round((total["attendance_present"] / att_total) * 100, 2) if att_total else None
    return total


async def summary(
    session: Any, org_ctx: Any, verified: list[Any], verified_ids: list[str],
    from_date: date, to_date: date,
) -> dict[str, Any]:
    metrics = await _metrics(session, verified_ids, from_date, to_date)
    units = [_unit_row(inst, metrics[inst.id]) for inst in verified]
    return {
        "organization": {
            "id": org_ctx.organization_id,
            "org_role": org_ctx.org_role,
        },
        "date_range": {"from_date": from_date.isoformat(), "to_date": to_date.isoformat()},
        "totals": _totals(units),
        "units": units,
    }


async def attendance(
    session: Any, org_ctx: Any, verified: list[Any], verified_ids: list[str],
    from_date: date, to_date: date,
) -> dict[str, Any]:
    metrics = await _metrics(session, verified_ids, from_date, to_date)
    units = [
        {
            "id": inst.id,
            "name": inst.name,
            "unit_type": getattr(inst, "unit_type", "academic"),
            "sessions_held": metrics[inst.id]["sessions_held"],
            "attendance_records_total": metrics[inst.id]["attendance_records_total"],
            "attendance_present": metrics[inst.id]["attendance_present"],
            "attendance_percent": (
                round(metrics[inst.id]["attendance_present"] / metrics[inst.id]["attendance_records_total"] * 100, 2)
                if metrics[inst.id]["attendance_records_total"] else None
            ),
        }
        for inst in verified
    ]
    trend: list[dict[str, Any]] = []
    if (to_date - from_date).days <= 31:
        start, end = _window(from_date, to_date)
        session_ts = case(
            (AttendanceSession.started_at.is_not(None), AttendanceSession.started_at),
            else_=AttendanceSession.created_at,
        )
        by_day: dict[str, dict[str, int]] = {}
        for ts, total, present in (
            await session.execute(
                select(
                    session_ts,
                    func.count(AttendanceRecord.id),
                    func.sum(case((AttendanceRecord.status == "present", 1), else_=0)),
                )
                .join(AttendanceSession, AttendanceSession.id == AttendanceRecord.session_id)
                .where(
                    AttendanceRecord.institution_id.in_(verified_ids),
                    AttendanceSession.status != "cancelled",
                    session_ts >= start,
                    session_ts <= end,
                )
                .group_by(session_ts)
            )
        ).all():
            if ts is None:
                continue
            day = ts.date().isoformat() if hasattr(ts, "date") else str(ts)[:10]
            bucket = by_day.setdefault(day, {"records_total": 0, "records_present": 0})
            bucket["records_total"] += int(total)
            bucket["records_present"] += int(present or 0)
        trend = [
            {"date": day, **by_day[day]}
            for day in sorted(by_day)
        ]
    return {
        "organization": {"id": org_ctx.organization_id},
        "date_range": {"from_date": from_date.isoformat(), "to_date": to_date.isoformat()},
        "units": units,
        "daily_trend": trend,
    }


async def admissions(
    session: Any, org_ctx: Any, verified: list[Any], verified_ids: list[str],
    from_date: date, to_date: date,
) -> dict[str, Any]:
    metrics = await _metrics(session, verified_ids, from_date, to_date)
    return {
        "organization": {"id": org_ctx.organization_id},
        "date_range": {"from_date": from_date.isoformat(), "to_date": to_date.isoformat()},
        "units": [
            {
                "id": inst.id,
                "name": inst.name,
                "unit_type": getattr(inst, "unit_type", "academic"),
                "admissions_total": metrics[inst.id]["admissions_total"],
                "admissions_enrolled": metrics[inst.id]["admissions_enrolled"],
                "by_state": metrics[inst.id]["admissions_by_state"],
            }
            for inst in verified
        ],
        "totals": {
            "admissions_total": sum(metrics[i]["admissions_total"] for i in verified_ids),
            "admissions_enrolled": sum(metrics[i]["admissions_enrolled"] for i in verified_ids),
        },
    }


async def finance(
    session: Any, org_ctx: Any, verified: list[Any], verified_ids: list[str],
    from_date: date, to_date: date,
) -> dict[str, Any]:
    from app.models.org_cost_allocation import OrgCostAllocation

    metrics = await _metrics(session, verified_ids, from_date, to_date)
    rules = (
        await session.execute(
            select(OrgCostAllocation).where(  # audit-exempt: org-scoped rules filtered by organization_id
                OrgCostAllocation.organization_id == org_ctx.organization_id,
                OrgCostAllocation.is_active.is_(True),
                OrgCostAllocation.effective_from <= to_date,
                (OrgCostAllocation.effective_to.is_(None)) | (OrgCostAllocation.effective_to >= from_date),
            )
        )
    ).scalars().all()
    rules = [r for r in rules if r.source_institution_id in verified_ids and r.target_institution_id in verified_ids]

    alloc_in = dict.fromkeys(verified_ids, ZERO)
    alloc_out = dict.fromkeys(verified_ids, ZERO)
    per_rule: list[dict[str, Any]] = []

    for rule in rules:
        source_expense = metrics[rule.source_institution_id]["direct_expense"]
        targets = [r for r in rules if r.source_institution_id == rule.source_institution_id
                   and r.cost_category == rule.cost_category]
        target_ids = list(dict.fromkeys(r.target_institution_id for r in targets))
        if rule.allocation_method == "fixed_percent":
            amount = (source_expense * _money(rule.weight_percent) / Decimal("100")).quantize(Decimal("0.01"))
        elif rule.allocation_method == "equal_split":
            amount = (source_expense / Decimal(len(target_ids))).quantize(Decimal("0.01")) if target_ids else ZERO
        elif rule.allocation_method == "headcount_proportional":
            headcounts = {t: metrics[t]["active_students"] for t in target_ids}
            denominator = sum(headcounts.values())
            amount = (
                (source_expense * Decimal(headcounts[rule.target_institution_id]) / Decimal(denominator)).quantize(Decimal("0.01"))
                if denominator > 0 else ZERO
            )
        else:
            amount = ZERO
        alloc_in[rule.target_institution_id] += amount
        alloc_out[rule.source_institution_id] += amount
        per_rule.append({
            "id": rule.id, "source_institution_id": rule.source_institution_id,
            "target_institution_id": rule.target_institution_id,
            "cost_category": rule.cost_category, "allocation_method": rule.allocation_method,
            "weight_percent": float(rule.weight_percent) if rule.weight_percent is not None else None,
            "allocated_amount": _out(amount),
        })

    units = []
    for inst in verified:
        m = metrics[inst.id]
        # Source receives back the share recovered from consumer wings; target
        # bears the share allocated into it. Internal transfers net to zero in
        # org totals, so unallocated central cost reconciles explicitly.
        net = m["direct_revenue"] - m["direct_expense"] + alloc_out[inst.id] - alloc_in[inst.id]
        units.append({
            "id": inst.id, "name": inst.name, "code": inst.code,
            "unit_type": getattr(inst, "unit_type", "academic"),
            "gross_revenue": _out(m["gross_revenue"]),
            "refunds_total": _out(m["refunds_total"]),
            "direct_revenue": _out(m["direct_revenue"]),
            "direct_expense": _out(m["direct_expense"]),
            "allocated_overhead_in": _out(alloc_in[inst.id]),
            "allocated_overhead_out": _out(alloc_out[inst.id]),
            "net_surplus": _out(net),
        })

    unallocated = {
        i: max(ZERO, _money(metrics[i]["direct_expense"] - alloc_out[i]))
        for i in verified_ids
        if any(r.source_institution_id == i for r in rules)
    }
    total_unallocated = sum(unallocated.values(), ZERO)
    total_net = sum((Decimal(str(u["net_surplus"])) for u in units), ZERO)
    org_totals = {
        "gross_revenue": float(sum((Decimal(str(u["gross_revenue"])) for u in units), ZERO)),
        "refunds_total": float(sum((Decimal(str(u["refunds_total"])) for u in units), ZERO)),
        "direct_revenue": float(sum((Decimal(str(u["direct_revenue"])) for u in units), ZERO)),
        "direct_expense": float(sum((Decimal(str(u["direct_expense"])) for u in units), ZERO)),
        "allocated_overhead_in": float(sum((Decimal(str(u["allocated_overhead_in"])) for u in units), ZERO)),
        "allocated_overhead_out": float(sum((Decimal(str(u["allocated_overhead_out"])) for u in units), ZERO)),
        "unallocated_central_expense": _out(total_unallocated),
        "net_surplus": _out(total_net),
    }
    return {
        "organization": {"id": org_ctx.organization_id},
        "date_range": {"from_date": from_date.isoformat(), "to_date": to_date.isoformat()},
        "units": units,
        "per_rule": per_rule,
        "unallocated_central_expense_by_source": {k: float(v) for k, v in unallocated.items()},
        "org_totals": org_totals,
        "formula": (
            "gross_revenue=SUM(fee_receipts.amount WHERE cancelled_at IS NULL); "
            "refunds_total=SUM(fee_refunds.amount WHERE status IN ('approved','paid') "
            "AND COALESCE(paid_at,updated_at) in window); "
            "direct_revenue=gross_revenue-refunds_total; "
            "direct_expense=SUM(voucher_lines.debit WHERE account_heads.category='EXPENSE' "
            "AND vouchers.status IN ('POSTED','APPROVED') AND cancelled_at IS NULL); "
            "unit net=direct_revenue-direct_expense+allocated_overhead_out-allocated_overhead_in; "
            "org net=SUM(unit nets)=org direct_revenue-org direct_expense; "
            "unallocated_central_expense=SUM(source_expense-allocated_overhead_out) "
            "is a reconciliation KPI, NOT subtracted from org net"
        ),
    }
