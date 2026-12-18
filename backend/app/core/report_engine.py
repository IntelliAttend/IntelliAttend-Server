"""ReportEngine - a report is data, not a page.

Four things make this work:

  1. an **entity registry** maps a stable code to a model, so a report
     definition names ``fee_receipt`` and never a table;
  2. **column definitions** say what a column is - a field, or a formula
     over the row - and are scoped like everything else, so a campus can
     reorder or hide columns;
  3. **saved views** let one person keep their own column selection for a
     report without changing the report;
  4. **renderers** turn the resolved result into JSON, CSV, XLSX or HTML.

The formula evaluator
---------------------
Computed columns are expressions over the row. They are parsed with
``ast`` and walked against a whitelist: arithmetic, comparison, and a small
set of functions. No attribute access, no calls to anything not on the list,
no name resolution beyond the row's own fields and the whitelisted
functions. A formula is data a school typed, so it is treated as untrusted
input.
"""

from __future__ import annotations

import ast
import csv
import io
import logging
import operator
from datetime import date, datetime
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session_factory
from app.core.tenancy.repository import scope_select, stamp_instance
from app.models.report import (
    ReportColumnDef,
    ReportDefinition,
    ReportSavedView,
    ReportTemplate,
)

logger = logging.getLogger(__name__)


class ReportError(Exception):
    """Base class for report failures."""


class ReportNotFoundError(ReportError):
    """No definition, column set or view matched."""


class FormulaError(ReportError):
    """A column formula could not be parsed or evaluated."""


class UnknownEntityError(ReportError):
    """The definition names an entity the registry does not know."""


# ── entity registry ────────────────────────────────────────────────────
def _entity_registry() -> dict[str, Any]:
    """Stable codes to models. A report names a code, never a table."""
    from app.models.admission import Admission
    from app.models.attendance_session import AttendanceRecord, AttendanceSession
    from app.models.department import Course, Department, Program, Room, Section
    from app.models.discipline import DisciplineRecord
    from app.models.enrollment import Enrollment
    from app.models.exam import ExamMark, ExamRegistration
    from app.models.exit import ExitRequest
    from app.models.faculty_profile import FacultyProfile
    from app.models.fee import FeeAgreement, FeeReceipt, FeeRefund
    from app.models.leave_request import LeaveRequest
    from app.models.messaging import SmsMessage
    from app.models.notification import StoredNotification
    from app.models.progression import AlumniRecord, StudentPromotion, StudentTransfer
    from app.models.student_profile import StudentProfile
    from app.models.transport import BusDevice, BusTrip
    from app.models.user import User
    from app.models.withdrawal import StudentWithdrawal

    return {
        "student": StudentProfile,
        "user": User,
        "admission": Admission,
        "fee_agreement": FeeAgreement,
        "fee_receipt": FeeReceipt,
        "fee_refund": FeeRefund,
        "attendance_session": AttendanceSession,
        "attendance_record": AttendanceRecord,
        "exam_registration": ExamRegistration,
        "exam_mark": ExamMark,
        "exit_request": ExitRequest,
        "student_promotion": StudentPromotion,
        "student_transfer": StudentTransfer,
        "alumni": AlumniRecord,
        "discipline_record": DisciplineRecord,
        "student_withdrawal": StudentWithdrawal,
        "sms_message": SmsMessage,
        "leave_request": LeaveRequest,
        "notification": StoredNotification,
        "faculty": FacultyProfile,
        "enrollment": Enrollment,
        "section": Section,
        "programme": Program,
        "department": Department,
        "course": Course,
        "room": Room,
        "bus_device": BusDevice,
        "bus_trip": BusTrip,
    }


def entity_for(code: str) -> Any:
    try:
        return _entity_registry()[code]
    except KeyError as exc:
        raise UnknownEntityError(f"Unknown report entity {code!r}") from exc


# ── the formula evaluator ──────────────────────────────────────────────
_BINARY_OPS: dict[type, Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.FloorDiv: operator.floordiv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
}

_COMPARE_OPS: dict[type, Callable[[Any, Any], Any]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}


def _safe_div(a: Any, b: Any) -> Any:
    try:
        if b == 0:
            return 0
        return operator.truediv(a, b)
    except (TypeError, ZeroDivisionError):
        return 0


def _coerce_number(value: Any) -> Any:
    if value is None:
        return 0
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, (datetime, date)):
        return value
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0


def _fn_round(value: Any, digits: Any = 0) -> Any:
    try:
        return round(float(value or 0), int(digits or 0))
    except (TypeError, ValueError):
        return 0


def _fn_abs(value: Any) -> Any:
    try:
        return abs(float(value or 0))
    except (TypeError, ValueError):
        return 0


def _fn_coalesce(*args: Any) -> Any:
    for arg in args:
        if arg is not None and arg != "":
            return arg
    return args[-1] if args else None


def _fn_if(condition: Any, when_true: Any, when_false: Any = None) -> Any:
    return when_true if condition else when_false


def _fn_upper(value: Any) -> Any:
    return str(value or "").upper()


def _fn_lower(value: Any) -> Any:
    return str(value or "").lower()


def _fn_contains(haystack: Any, needle: Any) -> Any:
    try:
        return needle in haystack
    except TypeError:
        return False


def _fn_len(value: Any) -> Any:
    try:
        return len(value)
    except TypeError:
        return 0


def _fn_concat(*args: Any) -> Any:
    return "".join(str(a) for a in args if a is not None)


# The only functions a formula may call.
FORMULA_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "ROUND": _fn_round,
    "ABS": _fn_abs,
    "COALESCE": _fn_coalesce,
    "IF": _fn_if,
    "UPPER": _fn_upper,
    "LOWER": _fn_lower,
    "CONTAINS": _fn_contains,
    "LEN": _fn_len,
    "CONCAT": _fn_concat,
}


def evaluate_formula(formula: str, row: dict[str, Any]) -> Any:
    """Evaluate a column formula against one row.

    The formula is parsed, then walked against a whitelist. Anything not on
    the list is a FormulaError rather than a surprise.
    """
    if not formula or not formula.strip():
        return None
    try:
        tree = ast.parse(formula.strip(), mode="eval")
    except SyntaxError as exc:
        raise FormulaError(f"Cannot parse formula {formula!r}: {exc}") from exc

    def walk(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            if node.id in row:
                return row[node.id]
            if node.id in FORMULA_FUNCTIONS:
                return FORMULA_FUNCTIONS[node.id]
            return 0
        if isinstance(node, ast.BinOp):
            op = _BINARY_OPS.get(type(node.op))
            if op is None:
                raise FormulaError(f"Operator not allowed: {type(node.op).__name__}")
            left = walk(node.left)
            right = walk(node.right)
            if op is operator.truediv:
                return _safe_div(_coerce_number(left), _coerce_number(right))
            if op in (operator.add, operator.sub, operator.mul):
                if isinstance(left, str) or isinstance(right, str):
                    if op is operator.add:
                        return f"{left}{right}"
                    raise FormulaError("Cannot subtract from a string")
                return op(_coerce_number(left), _coerce_number(right))
            return op(left, right)
        if isinstance(node, ast.UnaryOp):
            operand = walk(node.operand)
            if isinstance(node.op, ast.USub):
                return -_coerce_number(operand)
            if isinstance(node.op, ast.UAdd):
                return _coerce_number(operand)
            if isinstance(node.op, ast.Not):
                return not operand
            raise FormulaError(f"Unary operator not allowed: {type(node.op).__name__}")
        if isinstance(node, ast.Compare):
            left = walk(node.left)
            for op_node, comparator in zip(node.ops, node.comparators):
                op = _COMPARE_OPS.get(type(op_node))
                if op is None:
                    raise FormulaError("Comparison not allowed")
                right = walk(comparator)
                if not op(left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.BoolOp):
            values = [walk(v) for v in node.values]
            if isinstance(node.op, ast.And):
                return all(values)
            return any(values)
        if isinstance(node, ast.IfExp):
            return walk(node.body) if walk(node.test) else walk(node.orelse)
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name):
                raise FormulaError("Only plain function calls are allowed")
            fn = FORMULA_FUNCTIONS.get(node.func.id)
            if fn is None:
                raise FormulaError(f"Function not allowed: {node.func.id}")
            args = [walk(a) for a in node.args]
            kwargs = {kw.arg: walk(kw.value) for kw in node.keywords if kw.arg}
            try:
                return fn(*args, **kwargs)
            except FormulaError:
                raise
            except Exception as exc:
                raise FormulaError(f"{node.func.id} failed: {exc}") from exc
        if isinstance(node, (ast.List, ast.Tuple)):
            return [walk(e) for e in node.elts]
        if isinstance(node, ast.Subscript):
            # only "field[0]" style on a list we already produced
            value = walk(node.value)
            index = walk(node.slice)
            try:
                return value[index]
            except (TypeError, IndexError, KeyError):
                return None
        raise FormulaError(
            f"Expression element not allowed: {type(node).__name__}"
        )

    try:
        return walk(tree)
    except FormulaError:
        raise
    except Exception as exc:
        raise FormulaError(f"Formula {formula!r} failed: {exc}") from exc


# ── the engine ────────────────────────────────────────────────────────
class ReportEngine:
    """Definitions, columns, views, and the run."""

    # ── definitions ──────────────────────────────────────────────
    @staticmethod
    async def define_report(
        *,
        code: str,
        name: str,
        entity: str,
        columns: list[dict[str, Any]],
        description: str | None = None,
        module_code: str = "admin_console",
        scope_type: str = "institution",
        scope_id: str | None = None,
        default_columns: list[str] | None = None,
        default_filters: dict[str, Any] | None = None,
        created_by: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Register a report and its columns. Idempotent on ``code``."""
        if session is not None:
            return await ReportEngine._define_report_in(
                session,
                code=code,
                name=name,
                entity=entity,
                columns=columns,
                description=description,
                module_code=module_code,
                scope_type=scope_type,
                scope_id=scope_id,
                default_columns=default_columns,
                default_filters=default_filters,
                created_by=created_by,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ReportEngine._define_report_in(
                own,
                code=code,
                name=name,
                entity=entity,
                columns=columns,
                description=description,
                module_code=module_code,
                scope_type=scope_type,
                scope_id=scope_id,
                default_columns=default_columns,
                default_filters=default_filters,
                created_by=created_by,
            )
            await own.commit()
            return out

    @staticmethod
    async def _define_report_in(
        session: AsyncSession,
        *,
        code: str,
        name: str,
        entity: str,
        columns: list[dict[str, Any]],
        description: str | None,
        module_code: str,
        scope_type: str,
        scope_id: str | None,
        default_columns: list[str] | None,
        default_filters: dict[str, Any],
        created_by: str | None,
    ) -> dict[str, Any]:
        # Fail early on an unknown entity and on a bad formula.
        entity_for(entity)
        for column in columns:
            formula = column.get("formula")
            if formula:
                evaluate_formula(formula, {"probe": 1})

        definition = (
            await session.execute(
                scope_select(
                    select(ReportDefinition).where(ReportDefinition.code == code),
                    ReportDefinition,
                )
            )
        ).scalar_one_or_none()
        if definition is None:
            definition = ReportDefinition(
                code=code,
                name=name,
                description=description,
                module_code=module_code,
                entity=entity,
                scope_type=scope_type,
                scope_id=scope_id,
                default_columns=default_columns or [],
                default_filters=default_filters or {},
                is_active=True,
                created_by=created_by,
            )
            stamp_instance(definition)
            session.add(definition)
        else:
            definition.name = name
            definition.description = description
            definition.module_code = module_code
            definition.entity = entity
            definition.scope_type = scope_type
            definition.scope_id = scope_id
            if default_columns:
                definition.default_columns = default_columns
            if default_filters:
                definition.default_filters = default_filters
            definition.is_active = True
        await session.flush()

        for order, column in enumerate(columns):
            key = str(column.get("column_key") or column.get("key"))
            existing = (
                await session.execute(
                    scope_select(
                        select(ReportColumnDef).where(
                            ReportColumnDef.report_code == code,
                            ReportColumnDef.column_key == key,
                        ),
                        ReportColumnDef,
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                existing = ReportColumnDef(report_code=code, column_key=key)
                stamp_instance(existing)
                session.add(existing)
            existing.label = str(column.get("label") or key)
            existing.source_field = column.get("source_field") or column.get("field")
            existing.formula = column.get("formula")
            existing.data_type = str(column.get("data_type") or "string")
            existing.group_name = column.get("group_name")
            existing.width = int(column.get("width") or 120)
            existing.sort_order = int(column.get("order", order))
            existing.is_total = bool(column.get("is_total", False))
            existing.is_visible = bool(column.get("is_visible", True))
        await session.flush()

        return {"code": definition.code, "name": definition.name, "columns": len(columns)}

    # ── columns ──────────────────────────────────────────────────
    @staticmethod
    async def columns_for(
        session: AsyncSession,
        report_code: str,
        *,
        visible_only: bool = True,
    ) -> list[ReportColumnDef]:
        stmt = scope_select(
            select(ReportColumnDef).where(ReportColumnDef.report_code == report_code),
            ReportColumnDef,
        )
        rows = list((await session.execute(stmt.order_by(ReportColumnDef.sort_order))).scalars().all())
        if visible_only:
            rows = [r for r in rows if r.is_visible]
        return rows

    @staticmethod
    async def resolve_columns(
        session: AsyncSession,
        report_code: str,
        *,
        user_id: str | None = None,
        scope_chain: list[tuple[str, str | None]] | None = None,
    ) -> list[ReportColumnDef]:
        """The columns to show, honouring a saved view when one applies.

        A saved view is chosen by report, user, and scope - most specific
        scope first. It only reorders and hides; it cannot introduce a
        column the report does not have.
        """
        columns = await ReportEngine.columns_for(session, report_code, visible_only=False)
        by_key = {c.column_key: c for c in columns}

        view = await ReportEngine._saved_view_for(
            session, report_code, user_id=user_id, scope_chain=scope_chain
        )
        if view is None or not view.visible_columns:
            return [c for c in columns if c.is_visible]

        ordered: list[ReportColumnDef] = []
        for key in view.visible_columns:
            column = by_key.get(key)
            if column is not None and column.is_visible:
                ordered.append(column)
        for column in columns:
            if column.is_visible and column not in ordered:
                ordered.append(column)
        return ordered

    @staticmethod
    async def _saved_view_for(
        session: AsyncSession,
        report_code: str,
        *,
        user_id: str | None,
        scope_chain: list[tuple[str, str | None]] | None,
    ) -> ReportSavedView | None:
        stmt = scope_select(
            select(ReportSavedView).where(ReportSavedView.report_code == report_code),
            ReportSavedView,
        )
        views = list((await session.execute(stmt)).scalars().all())
        if not views:
            return None

        def score(view: ReportSavedView) -> tuple[int, int]:
            user_match = 0 if (view.user_id and view.user_id == user_id) else 1
            scope_rank = len(scope_chain or [])
            for index, (scope_type, scope_id) in enumerate(scope_chain or []):
                if view.scope_type == scope_type and view.scope_id == scope_id:
                    scope_rank = index
                    break
            return (user_match, scope_rank)

        candidates = [
            v
            for v in views
            if user_id is None or v.user_id is None or v.user_id == user_id
        ]
        if not candidates:
            return None
        return sorted(candidates, key=score)[0]

    # ── saved views ──────────────────────────────────────────────
    @staticmethod
    async def save_view(
        *,
        report_code: str,
        name: str,
        visible_columns: list[str],
        user_id: str | None = None,
        scope_type: str = "institution",
        scope_id: str | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        if session is not None:
            return await ReportEngine._save_view_in(
                session,
                report_code=report_code,
                name=name,
                visible_columns=visible_columns,
                user_id=user_id,
                scope_type=scope_type,
                scope_id=scope_id,
            )
        factory = get_session_factory()
        async with factory() as own:
            out = await ReportEngine._save_view_in(
                own,
                report_code=report_code,
                name=name,
                visible_columns=visible_columns,
                user_id=user_id,
                scope_type=scope_type,
                scope_id=scope_id,
            )
            await own.commit()
            return out

    @staticmethod
    async def _save_view_in(
        session: AsyncSession,
        *,
        report_code: str,
        name: str,
        visible_columns: list[str],
        user_id: str | None,
        scope_type: str,
        scope_id: str | None,
    ) -> dict[str, Any]:
        stmt = scope_select(
            select(ReportSavedView).where(
                ReportSavedView.report_code == report_code,
                ReportSavedView.user_id == user_id,
                ReportSavedView.scope_type == scope_type,
                ReportSavedView.scope_id == scope_id,
                ReportSavedView.name == name,
            ),
            ReportSavedView,
        )
        view = (await session.execute(stmt)).scalar_one_or_none()
        if view is None:
            view = ReportSavedView(
                report_code=report_code,
                name=name,
                user_id=user_id,
                scope_type=scope_type,
                scope_id=scope_id,
                visible_columns=list(visible_columns),
            )
            stamp_instance(view)
            session.add(view)
        else:
            view.visible_columns = list(visible_columns)
        await session.flush()
        return {"id": view.id, "report_code": report_code, "name": name}

    # ── running ──────────────────────────────────────────────────
    @staticmethod
    async def run(
        report_code: str,
        *,
        params: dict[str, Any] | None = None,
        user_id: str | None = None,
        scope_chain: list[tuple[str, str | None]] | None = None,
        limit: int = 1000,
        session: AsyncSession | None = None,
    ) -> dict[str, Any]:
        """Produce the report: resolved columns, rows, and totals."""
        if session is not None:
            return await ReportEngine._run_in(
                session,
                report_code,
                params=params,
                user_id=user_id,
                scope_chain=scope_chain,
                limit=limit,
            )
        factory = get_session_factory()
        async with factory() as own:
            return await ReportEngine._run_in(
                own,
                report_code,
                params=params,
                user_id=user_id,
                scope_chain=scope_chain,
                limit=limit,
            )

    @staticmethod
    async def _run_in(
        session: AsyncSession,
        report_code: str,
        *,
        params: dict[str, Any] | None,
        user_id: str | None,
        scope_chain: list[tuple[str, str | None]] | None,
        limit: int,
    ) -> dict[str, Any]:
        definition = (
            await session.execute(
                scope_select(
                    select(ReportDefinition).where(
                        ReportDefinition.code == report_code,
                        ReportDefinition.is_active.is_(True),
                    ),
                    ReportDefinition,
                )
            )
        ).scalar_one_or_none()
        if definition is None:
            raise ReportNotFoundError(f"No report {report_code!r}")

        model = entity_for(definition.entity)
        columns = await ReportEngine.resolve_columns(
            session, report_code, user_id=user_id, scope_chain=scope_chain
        )

        stmt = scope_select(select(model), model)
        filters = dict(definition.default_filters or {})
        filters.update(params or {})
        stmt = _apply_filters(stmt, model, filters)

        raw_rows = list((await session.execute(stmt.limit(limit))).scalars().all())

        rows: list[dict[str, Any]] = []
        for raw in raw_rows:
            row = _row_values(raw)
            computed: dict[str, Any] = {}
            for column in columns:
                if column.formula:
                    try:
                        computed[column.column_key] = evaluate_formula(
                            column.formula, {**row, **computed}
                        )
                    except FormulaError as exc:
                        logger.warning(
                            "formula failed for %s.%s: %s",
                            report_code,
                            column.column_key,
                            exc,
                        )
                        computed[column.column_key] = None
                else:
                    computed[column.column_key] = row.get(column.source_field or column.column_key)
            rows.append(computed)

        totals = _totals(rows, columns)
        return {
            "report_code": report_code,
            "name": definition.name,
            "entity": definition.entity,
            "columns": [
                {
                    "key": c.column_key,
                    "label": c.label,
                    "data_type": c.data_type,
                    "group": c.group_name,
                    "width": c.width,
                    "is_total": c.is_total,
                    "formula": c.formula,
                }
                for c in columns
            ],
            "rows": rows,
            "totals": totals,
            "row_count": len(rows),
        }

    # ── rendering ───────────────────────────────────────────────
    @staticmethod
    async def render(
        report_code: str,
        *,
        fmt: str = "json",
        params: dict[str, Any] | None = None,
        user_id: str | None = None,
        scope_chain: list[tuple[str, str | None]] | None = None,
        session: AsyncSession | None = None,
    ) -> tuple[bytes, str]:
        """Render the report. Returns (bytes, content type)."""
        if session is not None:
            result = await ReportEngine._run_in(
                session,
                report_code,
                params=params,
                user_id=user_id,
                scope_chain=scope_chain,
                limit=10000,
            )
        else:
            factory = get_session_factory()
            async with factory() as own:
                result = await ReportEngine._run_in(
                    own,
                    report_code,
                    params=params,
                    user_id=user_id,
                    scope_chain=scope_chain,
                    limit=10000,
                )

        renderer = (fmt or "json").lower()
        if renderer == "csv":
            return _render_csv(result), "text/csv; charset=utf-8"
        if renderer == "xlsx":
            return _render_xlsx(result), (
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            )
        if renderer == "html":
            return _render_html(result).encode("utf-8"), "text/html; charset=utf-8"
        import json

        return json.dumps(result, default=str).encode("utf-8"), "application/json"


# ── helpers ───────────────────────────────────────────────────────────
def _row_values(raw: Any) -> dict[str, Any]:
    """A row as plain values, keyed by column name and attribute name."""
    out: dict[str, Any] = {}
    for column in raw.__table__.columns:
        out[column.name] = getattr(raw, column.name, None)
    mapper = getattr(raw, "__mapper__", None)
    if mapper is not None:
        for attr in mapper.attrs.keys():
            try:
                out.setdefault(attr, getattr(raw, attr, None))
            except Exception:
                continue
    return out


def _apply_filters(stmt: Any, model: Any, filters: dict[str, Any]) -> Any:
    """Apply simple filters: equality, ``__in``, ``__gte``/``__lte``/``__like``."""
    from sqlalchemy import and_

    clauses = []
    for key, value in (filters or {}).items():
        if value is None:
            continue
        if "__" in key:
            field_name, op = key.rsplit("__", 1)
        else:
            field_name, op = key, "eq"
        column = getattr(model, field_name, None)
        if column is None:
            logger.warning("unknown filter field %r on %r", field_name, model)
            continue
        if op == "in":
            if isinstance(value, (list, tuple, set)):
                clauses.append(column.in_(list(value)))
        elif op == "gte":
            clauses.append(column >= value)
        elif op == "lte":
            clauses.append(column <= value)
        elif op == "gt":
            clauses.append(column > value)
        elif op == "lt":
            clauses.append(column < value)
        elif op == "like":
            clauses.append(column.like(f"%{value}%"))
        elif op == "ilike":
            clauses.append(column.ilike(f"%{value}%"))
        elif op == "ne":
            clauses.append(column != value)
        else:
            clauses.append(column == value)
    if clauses:
        stmt = stmt.where(and_(*clauses))
    return stmt


def _totals(rows: list[dict[str, Any]], columns: list[Any]) -> dict[str, Any]:
    totals: dict[str, Any] = {}
    for column in columns:
        if not column.is_total:
            continue
        values = [row.get(column.column_key) for row in rows]
        numbers = [float(v) for v in values if isinstance(v, (int, float))]
        if numbers:
            totals[column.column_key] = round(sum(numbers), 2)
        elif column.formula:
            totals[column.column_key] = None
        else:
            totals[column.column_key] = None
    return totals


def _render_csv(result: dict[str, Any]) -> bytes:
    """Header-first CSV (importable): clear headings, RFC4180 quoting via
    csv.writer, totals row when present. UTF-8 BOM so Excel reads
    Unicode/INR values correctly; no metadata block (stays machine-usable).
    """
    columns = result["columns"]
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([c["label"] for c in columns])
    for row in result["rows"]:
        writer.writerow([row.get(c["key"]) for c in columns])
    if result["totals"]:
        writer.writerow([result["totals"].get(c["key"], "") for c in columns])
    return buffer.getvalue().encode("utf-8-sig")


def _render_xlsx(result: dict[str, Any]) -> bytes:
    try:
        from openpyxl import Workbook
    except ImportError as exc:  # pragma: no cover - openpyxl is a dependency
        raise ReportError("openpyxl is required for xlsx rendering") from exc

    from app.modules.accounts.exports import (
        _excel_footer,
        _excel_page_setup,
        _excel_total_row,
        apply_branded_excel_header,
    )

    workbook = Workbook()
    workbook.creator = "IntelliAttend"
    workbook.created = datetime.now()
    sheet = workbook.active
    sheet.title = (result.get("name") or "Report")[:31]
    columns = result["columns"]
    labels = [c["label"] for c in columns]
    widths = [int(c.get("width") or 18) for c in columns]
    rows = result.get("rows") or []
    totals = result.get("totals") or {}

    boxes: list[tuple[str, Any]] = [("RECORDS", result.get("row_count", len(rows)))]
    for c in columns:
        if len(boxes) >= 4:
            break
        value = totals.get(c["key"]) if isinstance(totals, dict) else None
        if c.get("is_total") and isinstance(value, (int, float)) and not isinstance(value, bool):
            boxes.append((str(c["label"]).upper(), f"{float(value):,.2f}"))

    first_row = apply_branded_excel_header(
        sheet,
        title=result.get("name") or "Report",
        ncols=max(1, len(columns)),
        institution_name=result.get("institution_name") or "IntelliAttend",
        summary_boxes=boxes,
        columns=labels,
        widths=widths,
    )

    from openpyxl.styles import Alignment as _Alignment
    from openpyxl.styles import Font as _Font

    row_index = first_row - 1
    for row in rows:
        row_index += 1
        for column_index, c in enumerate(columns, start=1):
            value = row.get(c["key"])
            cell = sheet.cell(row=row_index, column=column_index, value=value)
            cell.font = _Font(size=9)
            cell.alignment = _Alignment(vertical="center", wrap_text=isinstance(value, str) and len(value) > 30)
            if isinstance(value, bool):
                pass
            elif isinstance(value, float):
                cell.number_format = "#,##0.00"
                cell.alignment = _Alignment(vertical="center", horizontal="right")
            elif isinstance(value, int):
                cell.number_format = "#,##0"
                cell.alignment = _Alignment(vertical="center", horizontal="right")
            elif isinstance(value, (date, datetime)):
                cell.number_format = "dd-mm-yyyy"

    last_row = row_index
    if totals and any(v is not None for v in totals.values()):
        total_row = row_index + 1
        for column_index, c in enumerate(columns, start=1):
            value = totals.get(c["key"]) if isinstance(totals, dict) else None
            cell = sheet.cell(row=total_row, column=column_index, value=value)
            if isinstance(value, float):
                cell.number_format = "#,##0.00"
            elif isinstance(value, int) and not isinstance(value, bool):
                cell.number_format = "#,##0"
        sheet.cell(row=total_row, column=1, value="TOTAL")
        _excel_total_row(sheet, total_row, max(1, len(columns)))
        last_row = total_row

    _excel_footer(
        sheet, last_row, max(1, len(columns)),
        left_text=f"{result.get('row_count', len(rows))} record(s)",
        right_text=str(result.get("name") or "Report"),
    )
    _excel_page_setup(sheet)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _render_html(result: dict[str, Any]) -> str:
    from html import escape

    columns = result["columns"]
    parts = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        f"<title>{escape(result.get('name') or 'Report')}</title>",
        "<style>table{border-collapse:collapse}"
        "th,td{border:1px solid #ccc;padding:4px 8px;font-size:12px}"
        "th{background:#f4f4f4}</style></head><body>",
        f"<h2>{escape(result.get('name') or 'Report')}</h2>",
        "<table><thead><tr>",
    ]
    for column in columns:
        parts.append(f"<th>{escape(column['label'])}</th>")
    parts.append("</tr></thead><tbody>")
    for row in result["rows"]:
        parts.append("<tr>")
        for column in columns:
            value = row.get(column["key"])
            if isinstance(value, (datetime, date)):
                value = value.isoformat()
            parts.append(f"<td>{escape('' if value is None else str(value))}</td>")
        parts.append("</tr>")
    if result["totals"]:
        parts.append("<tr>")
        for column in columns:
            value = result["totals"].get(column["key"], "")
            parts.append(f"<td><strong>{escape(str(value))}</strong></td>")
        parts.append("</tr>")
    parts.append("</tbody></table></body></html>")
    return "".join(parts)


__all__ = [
    "FORMULA_FUNCTIONS",
    "FormulaError",
    "ReportEngine",
    "ReportError",
    "ReportNotFoundError",
    "UnknownEntityError",
    "evaluate_formula",
]
