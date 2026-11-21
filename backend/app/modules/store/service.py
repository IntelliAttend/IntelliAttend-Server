"""Tenant- and location-scoped Store inventory operations.

A store keeper's ``stock_location_id`` assignment is the write/read scope for
all stock-holding rows. Masters (items, units, suppliers, categories) are
tenant-level; the institution id always comes from the auth context, never from
a request body.

Every stock movement goes through ``_post_movement``: it locks the affected
balance row (on PostgreSQL), rejects negative stock, recomputes weighted
average cost for receipts, and appends one immutable ledger row in the same
transaction as the balance update.
"""

import uuid
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import and_, case, func, select
from sqlalchemy.exc import IntegrityError

from app.core.database import get_session_factory
from app.core.time import today, utc_now
from app.models.store import (
    Item,
    ItemCategory,
    ItemSubcategory,
    MaterialIndent,
    MaterialIndentItem,
    Purchase,
    PurchaseItem,
    PurchaseReturn,
    PurchaseReturnItem,
    Sale,
    SaleItem,
    SalesReturn,
    SalesReturnItem,
    StockAdjustment,
    StockAdjustmentItem,
    StockBalance,
    StockBatch,
    StockLocation,
    StockOpening,
    StockTransaction,
    Supplier,
    Unit,
    UnitConversion,
)

_QTY = Decimal("0.001")
_MONEY = Decimal("0.01")


def _new_id() -> str:
    return str(uuid.uuid4())


def _qty(value: Any) -> Decimal:
    return Decimal(str(value or 0)).quantize(_QTY, rounding=ROUND_HALF_UP)


def _money(value: Any) -> Decimal:
    return Decimal(str(value or 0)).quantize(_MONEY, rounding=ROUND_HALF_UP)


def _fq(value: Any) -> float:
    return float(_qty(value))


def _fm(value: Any) -> float:
    return float(_money(value))


def _doc_number(prefix: str, supplied: str | None = None) -> str:
    if supplied:
        return supplied
    return f"{prefix}-{today():%Y%m%d}-{uuid.uuid4().hex[:6].upper()}"


def _check_scope(location_scope: str | None, stock_location_id: str | None) -> None:
    if location_scope and stock_location_id != location_scope:
        raise ValueError("LOCATION_SCOPE_DENIED")


def _resolve_location(location_scope: str | None, requested: str | None) -> str:
    if requested:
        _check_scope(location_scope, requested)
        return requested
    if location_scope:
        return location_scope
    raise ValueError("STOCK_LOCATION_REQUIRED")


def _scoped_query(stmt, model: Any, tenant_id: str, location_scope: str | None, location_id: str | None = None):
    stmt = stmt.where(model.institution_id == tenant_id)
    if location_scope:
        return stmt.where(model.stock_location_id == location_scope)
    if location_id:
        return stmt.where(model.stock_location_id == location_id)
    return stmt


async def _one(session: Any, stmt, error: str) -> Any:
    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise ValueError(error)
    return row


async def _get_location(session: Any, tenant_id: str, location_id: str) -> StockLocation:
    return await _one(
        session,
        select(StockLocation).where(
            StockLocation.id == location_id,
            StockLocation.institution_id == tenant_id,
            StockLocation.is_active.is_(True),
        ),
        "LOCATION_NOT_FOUND",
    )


async def _get_scoped(
    session: Any,
    model: Any,
    tenant_id: str,
    location_scope: str | None,
    row_id: str,
    error: str,
) -> Any:
    stmt = _scoped_query(select(model), model, tenant_id, location_scope).where(model.id == row_id)
    return await _one(session, stmt, error)


def _dec(value: Any) -> dict:
    return value.isoformat() if isinstance(value, (date, datetime)) else value


def _serialize(row: Any, fields: tuple[str, ...]) -> dict:
    result: dict[str, Any] = {}
    for field in fields:
        value = getattr(row, field, None)
        if isinstance(value, Decimal):
            value = _fq(value) if field == "factor" else _fm(value)
        result[field] = _dec(value)
    return result


# ── Batch and balance helpers ────────────────────────────────────────────────


async def _ensure_batch(
    session: Any, tenant_id: str, item_id: str, batch_number: str | None = None
) -> StockBatch:
    number = (batch_number or "DEFAULT").strip() or "DEFAULT"
    row = (
        await session.execute(
            select(StockBatch).where(
                StockBatch.institution_id == tenant_id,
                StockBatch.item_id == item_id,
                StockBatch.batch_number == number,
            )
        )
    ).scalar_one_or_none()
    if row is not None:
        return row
    row = StockBatch(
        id=_new_id(),
        institution_id=tenant_id,
        item_id=item_id,
        batch_number=number,
        is_active=True,
    )
    session.add(row)
    await session.flush()
    return row


async def _get_balance(
    session: Any,
    tenant_id: str,
    location_id: str,
    item_id: str,
    batch_id: str,
    *,
    create: bool = False,
    lock: bool = False,
) -> StockBalance | None:
    stmt = select(StockBalance).where(
        StockBalance.institution_id == tenant_id,
        StockBalance.stock_location_id == location_id,
        StockBalance.item_id == item_id,
        StockBalance.batch_id == batch_id,
    )
    if lock and session.get_bind().dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    row = (await session.execute(stmt)).scalar_one_or_none()
    if row is None and create:
        row = StockBalance(
            id=_new_id(),
            institution_id=tenant_id,
            stock_location_id=location_id,
            item_id=item_id,
            batch_id=batch_id,
            quantity=Decimal("0"),
            average_cost=Decimal("0"),
        )
        session.add(row)
        await session.flush()
    return row


async def _post_movement(
    session: Any,
    *,
    tenant_id: str,
    location_id: str,
    item_id: str,
    batch_id: str,
    quantity: Any,
    transaction_type: str,
    reference_type: str,
    reference_id: str,
    actor_id: str | None = None,
    remarks: str | None = None,
    unit_cost: Any = 0,
    transaction_date: datetime | None = None,
) -> StockBalance:
    """Append one ledger row and update the locked balance in the same txn."""
    delta = _qty(quantity)
    balance = await _get_balance(
        session, tenant_id, location_id, item_id, batch_id, create=True, lock=True
    )
    assert balance is not None
    old_qty = _qty(balance.quantity)
    new_qty = old_qty + delta
    if new_qty < 0:
        raise ValueError("INSUFFICIENT_STOCK")

    if delta > 0:
        receipt_cost = _money(unit_cost)
        old_value = old_qty * _qty(balance.average_cost)
        new_value = old_value + delta * receipt_cost
        balance.average_cost = _money(new_value / new_qty) if new_qty > 0 else Decimal("0")
        ledger_cost = receipt_cost
    else:
        ledger_cost = _money(balance.average_cost)

    balance.quantity = _qty(new_qty)
    session.add(
        StockTransaction(
            id=_new_id(),
            institution_id=tenant_id,
            stock_location_id=location_id,
            item_id=item_id,
            batch_id=batch_id,
            transaction_type=transaction_type,
            reference_type=reference_type,
            reference_id=reference_id,
            quantity=delta,
            unit_cost=ledger_cost,
            balance_after=_qty(new_qty),
            transaction_date=transaction_date or utc_now(),
            actor_id=actor_id,
            remarks=remarks,
        )
    )
    return balance


async def _available_qty(session: Any, tenant_id: str, location_id: str, item_id: str) -> Decimal:
    value = (
        await session.execute(
            select(func.sum(StockBalance.quantity)).where(
                StockBalance.institution_id == tenant_id,
                StockBalance.stock_location_id == location_id,
                StockBalance.item_id == item_id,
            )
        )
    ).scalar()
    return _qty(value or 0)


# ── Masters ───────────────────────────────────────────────────────────────────

_MASTERS: dict[str, dict[str, Any]] = {
    "categories": {
        "model": ItemCategory,
        "fields": ("id", "name", "code", "description", "is_active"),
        "writable": ("name", "code", "description", "is_active"),
        "not_found": "CATEGORY_NOT_FOUND",
        "exists": "CATEGORY_CODE_EXISTS",
        "order": "name",
    },
    "subcategories": {
        "model": ItemSubcategory,
        "fields": ("id", "category_id", "name", "code", "description", "is_active"),
        "writable": ("category_id", "name", "code", "description", "is_active"),
        "not_found": "SUBCATEGORY_NOT_FOUND",
        "exists": "SUBCATEGORY_CODE_EXISTS",
        "order": "name",
    },
    "units": {
        "model": Unit,
        "fields": ("id", "name", "code", "is_active"),
        "writable": ("name", "code", "is_active"),
        "not_found": "UNIT_NOT_FOUND",
        "exists": "UNIT_CODE_EXISTS",
        "order": "name",
    },
    "conversions": {
        "model": UnitConversion,
        "fields": ("id", "from_unit_id", "to_unit_id", "factor"),
        "writable": ("from_unit_id", "to_unit_id", "factor"),
        "not_found": "CONVERSION_NOT_FOUND",
        "exists": "CONVERSION_EXISTS",
        "order": "from_unit_id",
    },
    "suppliers": {
        "model": Supplier,
        "fields": (
            "id", "name", "code", "contact_person", "phone", "email", "address", "is_active"
        ),
        "writable": ("name", "code", "contact_person", "phone", "email", "address", "is_active"),
        "not_found": "SUPPLIER_NOT_FOUND",
        "exists": "SUPPLIER_CODE_EXISTS",
        "order": "name",
    },
    "items": {
        "model": Item,
        "fields": (
            "id", "category_id", "subcategory_id", "unit_id", "name", "code", "barcode",
            "description", "purchase_price", "sale_price", "gst_pct", "minimum_qty",
            "maximum_qty", "reorder_level", "image_url", "is_active",
        ),
        "writable": (
            "category_id", "subcategory_id", "unit_id", "name", "code", "barcode",
            "description", "purchase_price", "sale_price", "gst_pct", "minimum_qty",
            "maximum_qty", "reorder_level", "image_url", "is_active",
        ),
        "not_found": "ITEM_NOT_FOUND",
        "exists": "ITEM_CODE_EXISTS",
        "order": "name",
    },
}


def _master(kind: str) -> dict[str, Any]:
    try:
        return _MASTERS[kind]
    except KeyError:
        raise ValueError("UNKNOWN_MASTER") from None


async def _validate_master_refs(session: Any, tenant_id: str, kind: str, data: dict) -> None:
    if kind == "subcategories":
        await _one(
            session,
            select(ItemCategory.id).where(
                ItemCategory.id == data["category_id"],
                ItemCategory.institution_id == tenant_id,
            ),
            "CATEGORY_NOT_FOUND",
        )
    elif kind == "conversions":
        for key in ("from_unit_id", "to_unit_id"):
            await _one(
                session,
                select(Unit.id).where(Unit.id == data[key], Unit.institution_id == tenant_id),
                "UNIT_NOT_FOUND",
            )
        if data["from_unit_id"] == data["to_unit_id"]:
            raise ValueError("CONVERSION_EXISTS")
    elif kind == "items":
        for key, model, error in (
            ("category_id", ItemCategory, "CATEGORY_NOT_FOUND"),
            ("unit_id", Unit, "UNIT_NOT_FOUND"),
        ):
            await _one(
                session,
                select(model.id).where(model.id == data[key], model.institution_id == tenant_id),
                error,
            )
        if data.get("subcategory_id"):
            await _one(
                session,
                select(ItemSubcategory.id).where(
                    ItemSubcategory.id == data["subcategory_id"],
                    ItemSubcategory.institution_id == tenant_id,
                ),
                "SUBCATEGORY_NOT_FOUND",
            )


def _coerce_master_data(kind: str, data: dict) -> dict:
    result = {key: data[key] for key in _master(kind)["writable"] if data.get(key) is not None}
    if kind == "conversions" and "factor" in result:
        result["factor"] = _qty(result["factor"])
    if kind == "items":
        for key in (
            "purchase_price", "sale_price", "gst_pct", "minimum_qty", "maximum_qty", "reorder_level"
        ):
            if key in result:
                result[key] = _qty(result[key])
    return result


def _validate_master_create(kind: str, data: dict) -> None:
    if kind == "conversions":
        if not data.get("from_unit_id") or not data.get("to_unit_id") or not data.get("factor"):
            raise ValueError("MASTER_FIELDS_REQUIRED")
        return
    if not data.get("name") or not data.get("code"):
        raise ValueError("MASTER_FIELDS_REQUIRED")
    if kind == "subcategories" and not data.get("category_id"):
        raise ValueError("MASTER_FIELDS_REQUIRED")
    if kind == "items" and (not data.get("category_id") or not data.get("unit_id")):
        raise ValueError("MASTER_FIELDS_REQUIRED")


class StoreService:
    # ── Locations ──────────────────────────────────────────────────────────

    @staticmethod
    async def list_locations(tenant_id: str, location_scope: str | None) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = select(StockLocation).where(
                StockLocation.institution_id == tenant_id,
                StockLocation.is_active.is_(True),
            )
            if location_scope:
                stmt = stmt.where(StockLocation.id == location_scope)
            rows = (await session.execute(stmt.order_by(StockLocation.name))).scalars().all()
            return [{"id": r.id, "name": r.name, "code": r.code} for r in rows]

    # ── Generic tenant-level masters ───────────────────────────────────────

    @staticmethod
    async def list_master(tenant_id: str, kind: str) -> list[dict]:
        spec = _master(kind)
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(spec["model"])
                    .where(spec["model"].institution_id == tenant_id)
                    .order_by(getattr(spec["model"], spec["order"]))
                )
            ).scalars().all()
            return [_serialize(r, spec["fields"]) for r in rows]

    @staticmethod
    async def create_master(tenant_id: str, kind: str, data: dict) -> dict:
        spec = _master(kind)
        _validate_master_create(kind, data)
        values = _coerce_master_data(kind, data)
        if kind != "conversions":
            values.setdefault("is_active", True)
        if kind == "items":
            for key in (
                "purchase_price", "sale_price", "gst_pct", "minimum_qty", "maximum_qty",
                "reorder_level",
            ):
                values.setdefault(key, Decimal("0"))
        factory = get_session_factory()
        async with factory() as session:
            await _validate_master_refs(session, tenant_id, kind, values)
            row = spec["model"](id=_new_id(), institution_id=tenant_id, **values)
            session.add(row)
            try:
                await session.flush()
                if kind == "items":
                    await _ensure_batch(session, tenant_id, row.id)
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError(spec["exists"]) from None
            return _serialize(row, spec["fields"])

    @staticmethod
    async def update_master(tenant_id: str, kind: str, row_id: str, data: dict) -> dict:
        spec = _master(kind)
        values = _coerce_master_data(kind, data)
        factory = get_session_factory()
        async with factory() as session:
            row = await _one(
                session,
                select(spec["model"]).where(
                    spec["model"].id == row_id,
                    spec["model"].institution_id == tenant_id,
                ),
                spec["not_found"],
            )
            await _validate_master_refs(session, tenant_id, kind, {**_serialize(row, spec["fields"]), **values})
            for key, value in values.items():
                setattr(row, key, value)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError(spec["exists"]) from None
            return _serialize(row, spec["fields"])

    @staticmethod
    async def delete_master(tenant_id: str, kind: str, row_id: str) -> None:
        spec = _master(kind)
        factory = get_session_factory()
        async with factory() as session:
            row = await _one(
                session,
                select(spec["model"]).where(
                    spec["model"].id == row_id,
                    spec["model"].institution_id == tenant_id,
                ),
                spec["not_found"],
            )
            try:
                await session.delete(row)
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("MASTER_IN_USE") from None

    @staticmethod
    async def convert_units(
        tenant_id: str, from_unit_id: str, to_unit_id: str, quantity: Any
    ) -> dict:
        if from_unit_id == to_unit_id:
            factor = Decimal("1")
        else:
            factory = get_session_factory()
            async with factory() as session:
                row = (
                    await session.execute(
                        select(UnitConversion).where(
                            UnitConversion.institution_id == tenant_id,
                            UnitConversion.from_unit_id == from_unit_id,
                            UnitConversion.to_unit_id == to_unit_id,
                        )
                    )
                ).scalar_one_or_none()
                if row is not None:
                    factor = _qty(row.factor)
                else:
                    inverse = (
                        await session.execute(
                            select(UnitConversion).where(
                                UnitConversion.institution_id == tenant_id,
                                UnitConversion.from_unit_id == to_unit_id,
                                UnitConversion.to_unit_id == from_unit_id,
                            )
                        )
                    ).scalar_one_or_none()
                    if inverse is None:
                        raise ValueError("CONVERSION_NOT_FOUND")
                    factor = Decimal("1") / _qty(inverse.factor)
        qty = _qty(quantity)
        return {
            "from_unit_id": from_unit_id,
            "to_unit_id": to_unit_id,
            "quantity": _fq(qty),
            "factor": _fq(factor),
            "converted_quantity": _fq(qty * factor),
        }

    # ── Batches ────────────────────────────────────────────────────────────

    @staticmethod
    async def list_batches(tenant_id: str, item_id: str | None = None) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = select(StockBatch).where(StockBatch.institution_id == tenant_id)
            if item_id:
                stmt = stmt.where(StockBatch.item_id == item_id)
            rows = (await session.execute(stmt.order_by(StockBatch.batch_number))).scalars().all()
            return [
                {
                    "id": r.id,
                    "item_id": r.item_id,
                    "batch_number": r.batch_number,
                    "manufacturing_date": _dec(r.manufacturing_date),
                    "expiry_date": _dec(r.expiry_date),
                    "is_active": r.is_active,
                }
                for r in rows
            ]

    @staticmethod
    async def create_batch(tenant_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            await _one(
                session,
                select(Item.id).where(Item.id == data["item_id"], Item.institution_id == tenant_id),
                "ITEM_NOT_FOUND",
            )
            try:
                batch = await _ensure_batch(
                    session, tenant_id, data["item_id"], data.get("batch_number")
                )
                batch.manufacturing_date = data.get("manufacturing_date")
                batch.expiry_date = data.get("expiry_date")
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("BATCH_EXISTS") from None
            return {
                "id": batch.id,
                "item_id": batch.item_id,
                "batch_number": batch.batch_number,
                "manufacturing_date": _dec(batch.manufacturing_date),
                "expiry_date": _dec(batch.expiry_date),
                "is_active": batch.is_active,
            }

    # ── Opening stock ──────────────────────────────────────────────────────

    @staticmethod
    async def create_opening(
        tenant_id: str, location_scope: str | None, actor_id: str | None, data: dict
    ) -> dict:
        location_id = _resolve_location(location_scope, data.get("stock_location_id"))
        factory = get_session_factory()
        async with factory() as session:
            await _get_location(session, tenant_id, location_id)
            await _one(
                session,
                select(Item.id).where(Item.id == data["item_id"], Item.institution_id == tenant_id),
                "ITEM_NOT_FOUND",
            )
            batch = await _ensure_batch(session, tenant_id, data["item_id"], data.get("batch_number"))
            row = StockOpening(
                id=_new_id(),
                institution_id=tenant_id,
                stock_location_id=location_id,
                item_id=data["item_id"],
                batch_id=batch.id,
                quantity=_qty(data["quantity"]),
                unit_cost=_money(data.get("unit_cost", 0)),
                opening_date=data["opening_date"],
                remarks=data.get("remarks"),
                created_by=actor_id,
            )
            session.add(row)
            balance = await _post_movement(
                session,
                tenant_id=tenant_id,
                location_id=location_id,
                item_id=data["item_id"],
                batch_id=batch.id,
                quantity=data["quantity"],
                transaction_type="OPENING",
                reference_type="STOCK_OPENING",
                reference_id=row.id,
                actor_id=actor_id,
                remarks=data.get("remarks"),
                unit_cost=data.get("unit_cost", 0),
            )
            await session.commit()
            return {
                "id": row.id,
                "stock_location_id": location_id,
                "item_id": data["item_id"],
                "batch_id": batch.id,
                "quantity": _fq(row.quantity),
                "unit_cost": _fm(row.unit_cost),
                "opening_date": _dec(row.opening_date),
                "balance_after": _fq(balance.quantity),
            }

    # ── Purchases ──────────────────────────────────────────────────────────

    @staticmethod
    def _purchase_dict(row: Purchase, items: list[PurchaseItem] | None = None) -> dict:
        result = {
            "id": row.id,
            "stock_location_id": row.stock_location_id,
            "supplier_id": row.supplier_id,
            "purchase_number": row.purchase_number,
            "purchase_date": _dec(row.purchase_date),
            "total_amount": _fm(row.total_amount),
            "status": row.status,
            "remarks": row.remarks,
        }
        if items is not None:
            result["items"] = [
                {
                    "id": item.id,
                    "item_id": item.item_id,
                    "batch_id": item.batch_id,
                    "quantity": _fq(item.quantity),
                    "unit_cost": _fm(item.unit_cost),
                    "gst_pct": _fq(item.gst_pct),
                    "line_total": _fm(item.line_total),
                }
                for item in items
            ]
        return result

    @staticmethod
    async def list_purchases(
        tenant_id: str,
        location_scope: str | None,
        stock_location_id: str | None = None,
        supplier_id: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = _scoped_query(
                select(Purchase), Purchase, tenant_id, location_scope, stock_location_id
            )
            if supplier_id:
                stmt = stmt.where(Purchase.supplier_id == supplier_id)
            if date_from:
                stmt = stmt.where(Purchase.purchase_date >= date_from)
            if date_to:
                stmt = stmt.where(Purchase.purchase_date <= date_to)
            rows = (
                await session.execute(stmt.order_by(Purchase.purchase_date.desc()))
            ).scalars().all()
            return [StoreService._purchase_dict(r) for r in rows]

    @staticmethod
    async def get_purchase(
        tenant_id: str, location_scope: str | None, purchase_id: str
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, Purchase, tenant_id, location_scope, purchase_id, "PURCHASE_NOT_FOUND"
            )
            items = (
                await session.execute(
                    select(PurchaseItem).where(PurchaseItem.purchase_id == row.id)
                )
            ).scalars().all()
            return StoreService._purchase_dict(row, list(items))

    @staticmethod
    async def create_purchase(
        tenant_id: str, location_scope: str | None, actor_id: str | None, data: dict
    ) -> dict:
        location_id = _resolve_location(location_scope, data.get("stock_location_id"))
        lines = data.get("items") or []
        if not lines:
            raise ValueError("PURCHASE_ITEMS_REQUIRED")
        factory = get_session_factory()
        async with factory() as session:
            await _get_location(session, tenant_id, location_id)
            await _one(
                session,
                select(Supplier.id).where(
                    Supplier.id == data["supplier_id"], Supplier.institution_id == tenant_id
                ),
                "SUPPLIER_NOT_FOUND",
            )
            header = Purchase(
                id=_new_id(),
                institution_id=tenant_id,
                stock_location_id=location_id,
                supplier_id=data["supplier_id"],
                purchase_number=_doc_number("PUR", data.get("purchase_number")),
                purchase_date=data["purchase_date"],
                remarks=data.get("remarks"),
                created_by=actor_id,
            )
            session.add(header)
            item_ids = [line["item_id"] for line in lines]
            valid_items = set(
                (
                    await session.execute(
                        select(Item.id).where(
                            Item.institution_id == tenant_id, Item.id.in_(item_ids)
                        )
                    )
                ).scalars().all()
            )
            if len(valid_items) != len(set(item_ids)):
                raise ValueError("ITEM_NOT_FOUND")
            purchase_items: list[PurchaseItem] = []
            for line in lines:
                qty = _qty(line["quantity"])
                cost = _money(line["unit_cost"])
                gst = _qty(line.get("gst_pct", 0))
                line_total = _money(qty * cost * (Decimal("1") + gst / Decimal("100")))
                batch = await _ensure_batch(
                    session, tenant_id, line["item_id"], line.get("batch_number")
                )
                pi = PurchaseItem(
                    id=_new_id(),
                    institution_id=tenant_id,
                    purchase_id=header.id,
                    item_id=line["item_id"],
                    batch_id=batch.id,
                    quantity=qty,
                    unit_cost=cost,
                    gst_pct=gst,
                    line_total=line_total,
                )
                session.add(pi)
                purchase_items.append(pi)
                await _post_movement(
                    session,
                    tenant_id=tenant_id,
                    location_id=location_id,
                    item_id=line["item_id"],
                    batch_id=batch.id,
                    quantity=qty,
                    transaction_type="PURCHASE",
                    reference_type="PURCHASE",
                    reference_id=header.id,
                    actor_id=actor_id,
                    remarks=data.get("remarks"),
                    unit_cost=cost,
                )
            header.total_amount = _money(sum((p.line_total for p in purchase_items), Decimal("0")))
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("PURCHASE_NUMBER_EXISTS") from None
            return StoreService._purchase_dict(header, purchase_items)

    @staticmethod
    async def create_purchase_return(
        tenant_id: str,
        location_scope: str | None,
        actor_id: str | None,
        purchase_id: str,
        data: dict,
    ) -> dict:
        lines = data.get("items") or []
        if not lines:
            raise ValueError("RETURN_ITEMS_REQUIRED")
        factory = get_session_factory()
        async with factory() as session:
            purchase = await _get_scoped(
                session, Purchase, tenant_id, location_scope, purchase_id, "PURCHASE_NOT_FOUND"
            )
            header = PurchaseReturn(
                id=_new_id(),
                institution_id=tenant_id,
                purchase_id=purchase.id,
                return_number=_doc_number("PRN", data.get("return_number")),
                return_date=data["return_date"],
                remarks=data.get("remarks"),
                created_by=actor_id,
            )
            session.add(header)
            return_items: list[PurchaseReturnItem] = []
            for line in lines:
                pi = await _one(
                    session,
                    select(PurchaseItem).where(
                        PurchaseItem.id == line["purchase_item_id"],
                        PurchaseItem.purchase_id == purchase.id,
                        PurchaseItem.institution_id == tenant_id,
                    ),
                    "PURCHASE_ITEM_NOT_FOUND",
                )
                returned = (
                    await session.execute(
                        select(func.sum(PurchaseReturnItem.quantity)).where(
                            PurchaseReturnItem.purchase_item_id == pi.id
                        )
                    )
                ).scalar() or Decimal("0")
                qty = _qty(line["quantity"])
                if qty <= 0 or qty > _qty(pi.quantity) - _qty(returned):
                    raise ValueError("RETURN_QUANTITY_EXCEEDED")
                line_total = _money(qty * _qty(pi.unit_cost))
                ri = PurchaseReturnItem(
                    id=_new_id(),
                    institution_id=tenant_id,
                    purchase_return_id=header.id,
                    purchase_item_id=pi.id,
                    quantity=qty,
                    unit_cost=_qty(pi.unit_cost),
                    line_total=line_total,
                )
                session.add(ri)
                return_items.append(ri)
                await _post_movement(
                    session,
                    tenant_id=tenant_id,
                    location_id=purchase.stock_location_id,
                    item_id=pi.item_id,
                    batch_id=pi.batch_id,
                    quantity=-qty,
                    transaction_type="PURCHASE_RETURN",
                    reference_type="PURCHASE_RETURN",
                    reference_id=header.id,
                    actor_id=actor_id,
                    remarks=data.get("remarks"),
                    unit_cost=pi.unit_cost,
                    transaction_date=None,
                )
            header.total_amount = _money(sum((r.line_total for r in return_items), Decimal("0")))
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("RETURN_NUMBER_EXISTS") from None
            return {
                "id": header.id,
                "purchase_id": purchase.id,
                "return_number": header.return_number,
                "return_date": _dec(header.return_date),
                "total_amount": _fm(header.total_amount),
                "items": [
                    {
                        "id": r.id,
                        "purchase_item_id": r.purchase_item_id,
                        "quantity": _fq(r.quantity),
                        "unit_cost": _fm(r.unit_cost),
                        "line_total": _fm(r.line_total),
                    }
                    for r in return_items
                ],
            }

    @staticmethod
    async def list_purchase_returns(
        tenant_id: str, location_scope: str | None, stock_location_id: str | None = None
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                select(PurchaseReturn, Purchase.stock_location_id)
                .join(Purchase, Purchase.id == PurchaseReturn.purchase_id)
                .where(PurchaseReturn.institution_id == tenant_id)
            )
            if location_scope:
                stmt = stmt.where(Purchase.stock_location_id == location_scope)
            elif stock_location_id:
                stmt = stmt.where(Purchase.stock_location_id == stock_location_id)
            rows = (await session.execute(stmt.order_by(PurchaseReturn.return_date.desc()))).all()
            return [
                {
                    "id": pr.id,
                    "purchase_id": pr.purchase_id,
                    "return_number": pr.return_number,
                    "return_date": _dec(pr.return_date),
                    "total_amount": _fm(pr.total_amount),
                    "stock_location_id": location_id,
                }
                for pr, location_id in rows
            ]

    # ── Sales / internal issues ────────────────────────────────────────────

    @staticmethod
    def _sale_dict(row: Sale, items: list[SaleItem] | None = None) -> dict:
        result = {
            "id": row.id,
            "stock_location_id": row.stock_location_id,
            "sale_number": row.sale_number,
            "sale_date": _dec(row.sale_date),
            "department": row.department,
            "total_amount": _fm(row.total_amount),
            "status": row.status,
            "remarks": row.remarks,
        }
        if items is not None:
            result["items"] = [
                {
                    "id": item.id,
                    "item_id": item.item_id,
                    "batch_id": item.batch_id,
                    "quantity": _fq(item.quantity),
                    "unit_price": _fm(item.unit_price),
                    "gst_pct": _fq(item.gst_pct),
                    "line_total": _fm(item.line_total),
                }
                for item in items
            ]
        return result

    @staticmethod
    async def list_sales(
        tenant_id: str,
        location_scope: str | None,
        stock_location_id: str | None = None,
        department: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = _scoped_query(select(Sale), Sale, tenant_id, location_scope, stock_location_id)
            if department:
                stmt = stmt.where(Sale.department == department)
            if date_from:
                stmt = stmt.where(Sale.sale_date >= date_from)
            if date_to:
                stmt = stmt.where(Sale.sale_date <= date_to)
            rows = (await session.execute(stmt.order_by(Sale.sale_date.desc()))).scalars().all()
            return [StoreService._sale_dict(r) for r in rows]

    @staticmethod
    async def get_sale(tenant_id: str, location_scope: str | None, sale_id: str) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(session, Sale, tenant_id, location_scope, sale_id, "SALE_NOT_FOUND")
            items = (await session.execute(select(SaleItem).where(SaleItem.sale_id == row.id))).scalars().all()
            return StoreService._sale_dict(row, list(items))

    @staticmethod
    async def create_sale(
        tenant_id: str, location_scope: str | None, actor_id: str | None, data: dict
    ) -> dict:
        location_id = _resolve_location(location_scope, data.get("stock_location_id"))
        lines = data.get("items") or []
        if not lines:
            raise ValueError("SALE_ITEMS_REQUIRED")
        factory = get_session_factory()
        async with factory() as session:
            await _get_location(session, tenant_id, location_id)
            header = Sale(
                id=_new_id(),
                institution_id=tenant_id,
                stock_location_id=location_id,
                sale_number=_doc_number("SAL", data.get("sale_number")),
                sale_date=data["sale_date"],
                department=data.get("department"),
                remarks=data.get("remarks"),
                created_by=actor_id,
            )
            session.add(header)
            item_ids = [line["item_id"] for line in lines]
            valid_items = set(
                (
                    await session.execute(
                        select(Item.id).where(Item.institution_id == tenant_id, Item.id.in_(item_ids))
                    )
                ).scalars().all()
            )
            if len(valid_items) != len(set(item_ids)):
                raise ValueError("ITEM_NOT_FOUND")
            sale_items: list[SaleItem] = []
            for line in lines:
                qty = _qty(line["quantity"])
                price = _money(line["unit_price"])
                gst = _qty(line.get("gst_pct", 0))
                line_total = _money(qty * price * (Decimal("1") + gst / Decimal("100")))
                batch = await _ensure_batch(session, tenant_id, line["item_id"], line.get("batch_number"))
                si = SaleItem(
                    id=_new_id(),
                    institution_id=tenant_id,
                    sale_id=header.id,
                    item_id=line["item_id"],
                    batch_id=batch.id,
                    quantity=qty,
                    unit_price=price,
                    gst_pct=gst,
                    line_total=line_total,
                )
                session.add(si)
                sale_items.append(si)
                await _post_movement(
                    session,
                    tenant_id=tenant_id,
                    location_id=location_id,
                    item_id=line["item_id"],
                    batch_id=batch.id,
                    quantity=-qty,
                    transaction_type="SALE",
                    reference_type="SALE",
                    reference_id=header.id,
                    actor_id=actor_id,
                    remarks=data.get("remarks"),
                )
            header.total_amount = _money(sum((s.line_total for s in sale_items), Decimal("0")))
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("SALE_NUMBER_EXISTS") from None
            return StoreService._sale_dict(header, sale_items)

    @staticmethod
    async def create_sale_return(
        tenant_id: str,
        location_scope: str | None,
        actor_id: str | None,
        sale_id: str,
        data: dict,
    ) -> dict:
        lines = data.get("items") or []
        if not lines:
            raise ValueError("RETURN_ITEMS_REQUIRED")
        factory = get_session_factory()
        async with factory() as session:
            sale = await _get_scoped(session, Sale, tenant_id, location_scope, sale_id, "SALE_NOT_FOUND")
            header = SalesReturn(
                id=_new_id(),
                institution_id=tenant_id,
                sale_id=sale.id,
                return_number=_doc_number("SRN", data.get("return_number")),
                return_date=data["return_date"],
                remarks=data.get("remarks"),
                created_by=actor_id,
            )
            session.add(header)
            return_items: list[SalesReturnItem] = []
            for line in lines:
                si = await _one(
                    session,
                    select(SaleItem).where(
                        SaleItem.id == line["sale_item_id"],
                        SaleItem.sale_id == sale.id,
                        SaleItem.institution_id == tenant_id,
                    ),
                    "SALE_ITEM_NOT_FOUND",
                )
                returned = (
                    await session.execute(
                        select(func.sum(SalesReturnItem.quantity)).where(
                            SalesReturnItem.sale_item_id == si.id
                        )
                    )
                ).scalar() or Decimal("0")
                qty = _qty(line["quantity"])
                if qty <= 0 or qty > _qty(si.quantity) - _qty(returned):
                    raise ValueError("RETURN_QUANTITY_EXCEEDED")
                line_total = _money(qty * _qty(si.unit_price))
                ri = SalesReturnItem(
                    id=_new_id(),
                    institution_id=tenant_id,
                    sales_return_id=header.id,
                    sale_item_id=si.id,
                    quantity=qty,
                    unit_price=_qty(si.unit_price),
                    line_total=line_total,
                )
                session.add(ri)
                return_items.append(ri)
                await _post_movement(
                    session,
                    tenant_id=tenant_id,
                    location_id=sale.stock_location_id,
                    item_id=si.item_id,
                    batch_id=si.batch_id,
                    quantity=qty,
                    transaction_type="SALE_RETURN",
                    reference_type="SALE_RETURN",
                    reference_id=header.id,
                    actor_id=actor_id,
                    remarks=data.get("remarks"),
                    unit_cost=si.unit_price,
                )
            header.total_amount = _money(sum((r.line_total for r in return_items), Decimal("0")))
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("RETURN_NUMBER_EXISTS") from None
            return {
                "id": header.id,
                "sale_id": sale.id,
                "return_number": header.return_number,
                "return_date": _dec(header.return_date),
                "total_amount": _fm(header.total_amount),
                "items": [
                    {
                        "id": r.id,
                        "sale_item_id": r.sale_item_id,
                        "quantity": _fq(r.quantity),
                        "unit_price": _fm(r.unit_price),
                        "line_total": _fm(r.line_total),
                    }
                    for r in return_items
                ],
            }

    @staticmethod
    async def list_sales_returns(
        tenant_id: str, location_scope: str | None, stock_location_id: str | None = None
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                select(SalesReturn, Sale.stock_location_id)
                .join(Sale, Sale.id == SalesReturn.sale_id)
                .where(SalesReturn.institution_id == tenant_id)
            )
            if location_scope:
                stmt = stmt.where(Sale.stock_location_id == location_scope)
            elif stock_location_id:
                stmt = stmt.where(Sale.stock_location_id == stock_location_id)
            rows = (await session.execute(stmt.order_by(SalesReturn.return_date.desc()))).all()
            return [
                {
                    "id": sr.id,
                    "sale_id": sr.sale_id,
                    "return_number": sr.return_number,
                    "return_date": _dec(sr.return_date),
                    "total_amount": _fm(sr.total_amount),
                    "stock_location_id": location_id,
                }
                for sr, location_id in rows
            ]

    # ── Adjustments ────────────────────────────────────────────────────────

    @staticmethod
    async def create_adjustment(
        tenant_id: str, location_scope: str | None, actor_id: str | None, data: dict
    ) -> dict:
        location_id = _resolve_location(location_scope, data.get("stock_location_id"))
        lines = data.get("items") or []
        if not lines:
            raise ValueError("ADJUSTMENT_ITEMS_REQUIRED")
        factory = get_session_factory()
        async with factory() as session:
            await _get_location(session, tenant_id, location_id)
            header = StockAdjustment(
                id=_new_id(),
                institution_id=tenant_id,
                stock_location_id=location_id,
                adjustment_number=_doc_number("ADJ", data.get("adjustment_number")),
                adjustment_date=data["adjustment_date"],
                adjustment_type=data["adjustment_type"],
                reason=data.get("reason"),
                remarks=data.get("remarks"),
                created_by=actor_id,
            )
            session.add(header)
            adjustment_items: list[StockAdjustmentItem] = []
            for line in lines:
                batch = await _ensure_batch(
                    session, tenant_id, line["item_id"], line.get("batch_number")
                )
                balance = await _get_balance(
                    session, tenant_id, location_id, line["item_id"], batch.id
                )
                system_qty = _qty(balance.quantity) if balance else Decimal("0")
                counted_qty = _qty(line["counted_qty"])
                variance = counted_qty - system_qty
                if variance == 0:
                    raise ValueError("ADJUSTMENT_NO_CHANGE")
                ai = StockAdjustmentItem(
                    id=_new_id(),
                    institution_id=tenant_id,
                    adjustment_id=header.id,
                    item_id=line["item_id"],
                    batch_id=batch.id,
                    system_qty=system_qty,
                    counted_qty=counted_qty,
                    variance=variance,
                    unit_cost=_money(line.get("unit_cost", 0)),
                    reason=line.get("reason") or data.get("reason"),
                )
                session.add(ai)
                adjustment_items.append(ai)
                await _post_movement(
                    session,
                    tenant_id=tenant_id,
                    location_id=location_id,
                    item_id=line["item_id"],
                    batch_id=batch.id,
                    quantity=variance,
                    transaction_type="ADJUSTMENT_IN" if variance > 0 else "ADJUSTMENT_OUT",
                    reference_type="STOCK_ADJUSTMENT",
                    reference_id=header.id,
                    actor_id=actor_id,
                    remarks=ai.reason,
                    unit_cost=line.get("unit_cost", 0),
                )
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("ADJUSTMENT_NUMBER_EXISTS") from None
            return {
                "id": header.id,
                "stock_location_id": location_id,
                "adjustment_number": header.adjustment_number,
                "adjustment_date": _dec(header.adjustment_date),
                "adjustment_type": header.adjustment_type,
                "reason": header.reason,
                "items": [
                    {
                        "id": ai.id,
                        "item_id": ai.item_id,
                        "batch_id": ai.batch_id,
                        "system_qty": _fq(ai.system_qty),
                        "counted_qty": _fq(ai.counted_qty),
                        "variance": _fq(ai.variance),
                        "unit_cost": _fm(ai.unit_cost),
                        "reason": ai.reason,
                    }
                    for ai in adjustment_items
                ],
            }

    @staticmethod
    async def list_adjustments(
        tenant_id: str, location_scope: str | None, stock_location_id: str | None = None
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = _scoped_query(
                select(StockAdjustment), StockAdjustment, tenant_id, location_scope, stock_location_id
            )
            rows = (
                await session.execute(stmt.order_by(StockAdjustment.adjustment_date.desc()))
            ).scalars().all()
            return [
                {
                    "id": r.id,
                    "stock_location_id": r.stock_location_id,
                    "adjustment_number": r.adjustment_number,
                    "adjustment_date": _dec(r.adjustment_date),
                    "adjustment_type": r.adjustment_type,
                    "reason": r.reason,
                }
                for r in rows
            ]

    # ── Current stock and ledger ───────────────────────────────────────────

    @staticmethod
    def _movement_subquery(tenant_id: str):
        qty = StockTransaction.quantity
        return (
            select(
                StockTransaction.stock_location_id.label("location_id"),
                StockTransaction.item_id.label("item_id"),
                StockTransaction.batch_id.label("batch_id"),
                func.sum(
                    case((StockTransaction.transaction_type == "OPENING", qty), else_=Decimal("0"))
                ).label("opening_qty"),
                func.sum(
                    case(
                        (StockTransaction.transaction_type == "PURCHASE", qty),
                        (StockTransaction.transaction_type == "PURCHASE_RETURN", qty),
                        else_=Decimal("0"),
                    )
                ).label("purchased_qty"),
                func.sum(
                    case(
                        (StockTransaction.transaction_type.in_(["SALE", "SALE_RETURN"]), -qty),
                        else_=Decimal("0"),
                    )
                ).label("sold_qty"),
                func.sum(
                    case(
                        (StockTransaction.transaction_type == "INDENT_ISSUE", -qty),
                        else_=Decimal("0"),
                    )
                ).label("indent_issued_qty"),
                func.sum(
                    case(
                        (
                            StockTransaction.transaction_type.in_(
                                ["ADJUSTMENT_IN", "ADJUSTMENT_OUT"]
                            ),
                            qty,
                        ),
                        else_=Decimal("0"),
                    )
                ).label("adjustment_qty"),
            )
            .where(StockTransaction.institution_id == tenant_id)
            .group_by(
                StockTransaction.stock_location_id,
                StockTransaction.item_id,
                StockTransaction.batch_id,
            )
            .subquery()
        )

    @staticmethod
    async def current_stock(
        tenant_id: str,
        location_scope: str | None,
        stock_location_id: str | None = None,
        item_id: str | None = None,
        category_id: str | None = None,
        batch_id: str | None = None,
        low_stock_only: bool = False,
    ) -> list[dict]:
        if stock_location_id:
            _check_scope(location_scope, stock_location_id)
        factory = get_session_factory()
        async with factory() as session:
            movement = StoreService._movement_subquery(tenant_id)
            stmt = (
                select(
                    StockBalance.id.label("balance_id"),
                    StockBalance.stock_location_id,
                    StockBalance.item_id,
                    StockBalance.batch_id,
                    StockBalance.quantity,
                    StockBalance.average_cost,
                    StockLocation.name.label("location_name"),
                    Item.name.label("item_name"),
                    Item.code.label("item_code"),
                    Item.category_id,
                    Item.minimum_qty,
                    Item.maximum_qty,
                    Item.reorder_level,
                    Item.purchase_price,
                    ItemCategory.name.label("category_name"),
                    StockBatch.batch_number,
                    movement.c.opening_qty,
                    movement.c.purchased_qty,
                    movement.c.sold_qty,
                    movement.c.indent_issued_qty,
                    movement.c.adjustment_qty,
                )
                .join(StockLocation, StockLocation.id == StockBalance.stock_location_id)
                .join(Item, Item.id == StockBalance.item_id)
                .join(StockBatch, StockBatch.id == StockBalance.batch_id)
                .outerjoin(ItemCategory, ItemCategory.id == Item.category_id)
                .outerjoin(
                    movement,
                    and_(
                        movement.c.location_id == StockBalance.stock_location_id,
                        movement.c.item_id == StockBalance.item_id,
                        movement.c.batch_id == StockBalance.batch_id,
                    ),
                )
                .where(StockBalance.institution_id == tenant_id)
            )
            if location_scope:
                stmt = stmt.where(StockBalance.stock_location_id == location_scope)
            elif stock_location_id:
                stmt = stmt.where(StockBalance.stock_location_id == stock_location_id)
            if item_id:
                stmt = stmt.where(StockBalance.item_id == item_id)
            if category_id:
                stmt = stmt.where(Item.category_id == category_id)
            if batch_id:
                stmt = stmt.where(StockBalance.batch_id == batch_id)
            rows = (
                await session.execute(
                    stmt.order_by(StockLocation.name, Item.name, StockBatch.batch_number)
                )
            ).all()

            result: list[dict] = []
            for row in rows:
                available = _qty(row.quantity)
                minimum = _qty(row.minimum_qty)
                reorder = _qty(row.reorder_level)
                maximum = _qty(row.maximum_qty)
                threshold = reorder or minimum
                if available <= 0:
                    status = "OUT"
                elif threshold and available <= threshold:
                    status = "LOW"
                elif maximum and available > maximum:
                    status = "OVER"
                else:
                    status = "OK"
                if low_stock_only and status not in ("LOW", "OUT"):
                    continue
                average_cost = _money(row.average_cost)
                result.append(
                    {
                        "balance_id": row.balance_id,
                        "stock_location_id": row.stock_location_id,
                        "location_name": row.location_name,
                        "item_id": row.item_id,
                        "item_name": row.item_name,
                        "item_code": row.item_code,
                        "category_id": row.category_id,
                        "category_name": row.category_name,
                        "batch_id": row.batch_id,
                        "batch_number": row.batch_number,
                        "opening_qty": _fq(row.opening_qty),
                        "purchased_qty": _fq(row.purchased_qty),
                        "sold_qty": _fq(row.sold_qty),
                        "indent_issued_qty": _fq(row.indent_issued_qty),
                        "adjustment_qty": _fq(row.adjustment_qty),
                        "available_qty": _fq(available),
                        "minimum_qty": _fq(minimum),
                        "reorder_level": _fq(reorder),
                        "maximum_qty": _fq(maximum),
                        "average_cost": _fm(average_cost),
                        "stock_value": _fm(available * average_cost),
                        "status": status,
                    }
                )
            return result

    @staticmethod
    async def ledger(
        tenant_id: str,
        location_scope: str | None,
        stock_location_id: str | None = None,
        item_id: str | None = None,
        batch_id: str | None = None,
        transaction_type: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        limit: int = 200,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                select(
                    StockTransaction,
                    Item.name.label("item_name"),
                    StockBatch.batch_number,
                    StockLocation.name.label("location_name"),
                )
                .join(Item, Item.id == StockTransaction.item_id)
                .join(StockBatch, StockBatch.id == StockTransaction.batch_id)
                .join(StockLocation, StockLocation.id == StockTransaction.stock_location_id)
                .where(StockTransaction.institution_id == tenant_id)
            )
            if location_scope:
                stmt = stmt.where(StockTransaction.stock_location_id == location_scope)
            elif stock_location_id:
                stmt = stmt.where(StockTransaction.stock_location_id == stock_location_id)
            if item_id:
                stmt = stmt.where(StockTransaction.item_id == item_id)
            if batch_id:
                stmt = stmt.where(StockTransaction.batch_id == batch_id)
            if transaction_type:
                stmt = stmt.where(StockTransaction.transaction_type == transaction_type)
            if date_from:
                stmt = stmt.where(func.date(StockTransaction.transaction_date) >= date_from)
            if date_to:
                stmt = stmt.where(func.date(StockTransaction.transaction_date) <= date_to)
            rows = (
                await session.execute(
                    stmt.order_by(StockTransaction.transaction_date.desc()).limit(limit)
                )
            ).all()
            return [
                {
                    "id": txn.id,
                    "stock_location_id": txn.stock_location_id,
                    "location_name": location_name,
                    "item_id": txn.item_id,
                    "item_name": item_name,
                    "batch_id": txn.batch_id,
                    "batch_number": batch_number,
                    "transaction_type": txn.transaction_type,
                    "reference_type": txn.reference_type,
                    "reference_id": txn.reference_id,
                    "quantity": _fq(txn.quantity),
                    "unit_cost": _fm(txn.unit_cost),
                    "balance_after": _fq(txn.balance_after),
                    "transaction_date": _dec(txn.transaction_date),
                    "actor_id": txn.actor_id,
                    "remarks": txn.remarks,
                }
                for txn, item_name, batch_number, location_name in rows
            ]

    # ── Material indents ───────────────────────────────────────────────────

    @staticmethod
    def _indent_dict(row: MaterialIndent, items: list[MaterialIndentItem] | None = None) -> dict:
        result = {
            "id": row.id,
            "stock_location_id": row.stock_location_id,
            "indent_number": row.indent_number,
            "department": row.department,
            "requested_by": row.requested_by,
            "required_date": _dec(row.required_date),
            "status": row.status,
            "approved_by": row.approved_by,
            "approved_at": _dec(row.approved_at),
            "remarks": row.remarks,
        }
        if items is not None:
            result["items"] = [
                {
                    "id": item.id,
                    "item_id": item.item_id,
                    "requested_qty": _fq(item.requested_qty),
                    "available_qty": _fq(item.available_qty),
                    "approved_qty": _fq(item.approved_qty),
                    "issued_qty": _fq(item.issued_qty),
                    "remarks": item.remarks,
                }
                for item in items
            ]
        return result

    @staticmethod
    async def _indent_with_items(
        session: Any, tenant_id: str, location_scope: str | None, indent_id: str
    ) -> tuple[MaterialIndent, list[MaterialIndentItem]]:
        row = await _get_scoped(
            session, MaterialIndent, tenant_id, location_scope, indent_id, "INDENT_NOT_FOUND"
        )
        items = (
            await session.execute(
                select(MaterialIndentItem).where(MaterialIndentItem.indent_id == row.id)
            )
        ).scalars().all()
        return row, list(items)

    @staticmethod
    async def list_indents(
        tenant_id: str,
        location_scope: str | None,
        stock_location_id: str | None = None,
        status: str | None = None,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = _scoped_query(
                select(MaterialIndent), MaterialIndent, tenant_id, location_scope, stock_location_id
            )
            if status:
                stmt = stmt.where(MaterialIndent.status == status)
            rows = (
                await session.execute(stmt.order_by(MaterialIndent.created_at.desc()))
            ).scalars().all()
            return [StoreService._indent_dict(r) for r in rows]

    @staticmethod
    async def get_indent(
        tenant_id: str, location_scope: str | None, indent_id: str
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row, items = await StoreService._indent_with_items(
                session, tenant_id, location_scope, indent_id
            )
            return StoreService._indent_dict(row, items)

    @staticmethod
    async def create_indent(
        tenant_id: str, location_scope: str | None, actor_id: str | None, data: dict
    ) -> dict:
        location_id = _resolve_location(location_scope, data.get("stock_location_id"))
        lines = data.get("items") or []
        if not lines:
            raise ValueError("INDENT_ITEMS_REQUIRED")
        factory = get_session_factory()
        async with factory() as session:
            await _get_location(session, tenant_id, location_id)
            header = MaterialIndent(
                id=_new_id(),
                institution_id=tenant_id,
                stock_location_id=location_id,
                indent_number=_doc_number("IND", data.get("indent_number")),
                department=data["department"],
                requested_by=actor_id,
                required_date=data.get("required_date"),
                remarks=data.get("remarks"),
                status="PENDING",
            )
            session.add(header)
            indent_items: list[MaterialIndentItem] = []
            for line in lines:
                await _one(
                    session,
                    select(Item.id).where(
                        Item.id == line["item_id"], Item.institution_id == tenant_id
                    ),
                    "ITEM_NOT_FOUND",
                )
                available = await _available_qty(session, tenant_id, location_id, line["item_id"])
                item = MaterialIndentItem(
                    id=_new_id(),
                    institution_id=tenant_id,
                    indent_id=header.id,
                    item_id=line["item_id"],
                    requested_qty=_qty(line["requested_qty"]),
                    available_qty=available,
                    remarks=line.get("remarks"),
                )
                session.add(item)
                indent_items.append(item)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("INDENT_NUMBER_EXISTS") from None
            return StoreService._indent_dict(header, indent_items)

    @staticmethod
    async def approve_indent(
        tenant_id: str,
        location_scope: str | None,
        actor_id: str | None,
        indent_id: str,
        data: dict,
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            header, items = await StoreService._indent_with_items(
                session, tenant_id, location_scope, indent_id
            )
            if header.status != "PENDING":
                raise ValueError("INDENT_NOT_PENDING")
            requested = {row["indent_item_id"]: _qty(row["approved_qty"]) for row in data.get("items") or []}
            for item in items:
                available = await _available_qty(
                    session, tenant_id, header.stock_location_id, item.item_id
                )
                approved = requested.get(item.id, min(_qty(item.requested_qty), available))
                if approved <= 0 or approved > min(_qty(item.requested_qty), available):
                    raise ValueError("APPROVED_QUANTITY_EXCEEDED")
                item.approved_qty = _qty(approved)
                item.available_qty = available
            header.status = "APPROVED"
            header.approved_by = actor_id
            header.approved_at = utc_now()
            await session.commit()
            return StoreService._indent_dict(header, items)

    @staticmethod
    async def reject_indent(
        tenant_id: str, location_scope: str | None, indent_id: str, data: dict
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            header, items = await StoreService._indent_with_items(
                session, tenant_id, location_scope, indent_id
            )
            if header.status != "PENDING":
                raise ValueError("INDENT_NOT_PENDING")
            header.status = "REJECTED"
            if data.get("remarks"):
                header.remarks = data["remarks"]
            await session.commit()
            return StoreService._indent_dict(header, items)

    @staticmethod
    async def issue_indent(
        tenant_id: str, location_scope: str | None, actor_id: str | None, indent_id: str
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            header, items = await StoreService._indent_with_items(
                session, tenant_id, location_scope, indent_id
            )
            if header.status != "APPROVED":
                raise ValueError("INDENT_NOT_APPROVED")
            for item in items:
                remaining = _qty(item.approved_qty) - _qty(item.issued_qty)
                if remaining <= 0:
                    continue
                balances = (
                    await session.execute(
                        select(StockBalance)
                        .where(
                            StockBalance.institution_id == tenant_id,
                            StockBalance.stock_location_id == header.stock_location_id,
                            StockBalance.item_id == item.item_id,
                            StockBalance.quantity > 0,
                        )
                        .order_by(StockBalance.quantity.desc())
                    )
                ).scalars().all()
                issued = Decimal("0")
                for balance in balances:
                    if remaining <= 0:
                        break
                    take = min(remaining, _qty(balance.quantity))
                    await _post_movement(
                        session,
                        tenant_id=tenant_id,
                        location_id=header.stock_location_id,
                        item_id=item.item_id,
                        batch_id=balance.batch_id,
                        quantity=-take,
                        transaction_type="INDENT_ISSUE",
                        reference_type="MATERIAL_INDENT",
                        reference_id=header.id,
                        actor_id=actor_id,
                        remarks=f"Indent {header.indent_number}",
                    )
                    issued += take
                    remaining -= take
                if remaining > 0:
                    raise ValueError("INSUFFICIENT_STOCK")
                item.issued_qty = _qty(item.issued_qty) + issued
            header.status = "ISSUED"
            await session.commit()
            return StoreService._indent_dict(header, items)

    # ── Planning, dashboard and reports ────────────────────────────────────

    @staticmethod
    async def reorder_plan(
        tenant_id: str, location_scope: str | None, stock_location_id: str | None = None
    ) -> list[dict]:
        rows = await StoreService.current_stock(
            tenant_id, location_scope, stock_location_id, low_stock_only=True
        )
        plan: list[dict] = []
        for row in rows:
            minimum = _qty(row["minimum_qty"]) or _qty(row["reorder_level"])
            current = _qty(row["available_qty"])
            suggested = max(Decimal("0"), Decimal("2") * minimum - current)
            if suggested <= 0:
                continue
            plan.append(
                {
                    "stock_location_id": row["stock_location_id"],
                    "location_name": row["location_name"],
                    "item_id": row["item_id"],
                    "item_name": row["item_name"],
                    "item_code": row["item_code"],
                    "batch_id": row["batch_id"],
                    "current_qty": _fq(current),
                    "minimum_qty": _fq(minimum),
                    "reorder_level": _fq(row["reorder_level"]),
                    "maximum_qty": _fq(row["maximum_qty"]),
                    "suggested_qty": _fq(suggested),
                    "average_cost": row["average_cost"],
                    "estimated_cost": _fm(suggested * _qty(row["average_cost"])),
                }
            )
        return plan

    @staticmethod
    async def purchase_plan(
        tenant_id: str, location_scope: str | None, stock_location_id: str | None = None
    ) -> list[dict]:
        plan = await StoreService.reorder_plan(tenant_id, location_scope, stock_location_id)
        if not plan:
            return []
        factory = get_session_factory()
        async with factory() as session:
            recent = (
                await session.execute(
                    select(PurchaseItem.item_id, Supplier.id, Supplier.name)
                    .join(Purchase, Purchase.id == PurchaseItem.purchase_id)
                    .join(Supplier, Supplier.id == Purchase.supplier_id)
                    .where(PurchaseItem.institution_id == tenant_id)
                    .order_by(Purchase.purchase_date.desc(), Purchase.created_at.desc())
                )
            ).all()
            supplier_by_item: dict[str, tuple[str, str]] = {}
            for item_id, supplier_id, supplier_name in recent:
                supplier_by_item.setdefault(item_id, (supplier_id, supplier_name))
        for row in plan:
            supplier = supplier_by_item.get(row["item_id"])
            row["supplier_id"] = supplier[0] if supplier else None
            row["supplier_name"] = supplier[1] if supplier else "Unassigned"
        return plan

    @staticmethod
    async def dashboard(
        tenant_id: str, location_scope: str | None, stock_location_id: str | None = None
    ) -> dict:
        rows = await StoreService.current_stock(tenant_id, location_scope, stock_location_id)
        factory = get_session_factory()
        async with factory() as session:
            locations = (
                await session.execute(
                    select(func.count())
                    .select_from(StockLocation)
                    .where(
                        StockLocation.institution_id == tenant_id,
                        StockLocation.is_active.is_(True),
                    )
                )
            ).scalar_one()
            purchase_total = (
                await session.execute(
                    select(func.sum(Purchase.total_amount)).where(
                        Purchase.institution_id == tenant_id,
                        Purchase.purchase_date == today(),
                        *(
                            [Purchase.stock_location_id == location_scope]
                            if location_scope
                            else ([Purchase.stock_location_id == stock_location_id] if stock_location_id else [])
                        ),
                    )
                )
            ).scalar() or Decimal("0")
            sale_total = (
                await session.execute(
                    select(func.sum(Sale.total_amount)).where(
                        Sale.institution_id == tenant_id,
                        Sale.sale_date == today(),
                        *(
                            [Sale.stock_location_id == location_scope]
                            if location_scope
                            else ([Sale.stock_location_id == stock_location_id] if stock_location_id else [])
                        ),
                    )
                )
            ).scalar() or Decimal("0")
            pending_stmt = select(func.count()).select_from(MaterialIndent).where(
                MaterialIndent.institution_id == tenant_id,
                MaterialIndent.status == "PENDING",
            )
            if location_scope:
                pending_stmt = pending_stmt.where(MaterialIndent.stock_location_id == location_scope)
            elif stock_location_id:
                pending_stmt = pending_stmt.where(MaterialIndent.stock_location_id == stock_location_id)
            pending_indents = (await session.execute(pending_stmt)).scalar_one()
        item_ids = {row["item_id"] for row in rows}
        return {
            "total_items": len(item_ids),
            "total_locations": locations,
            "stock_value": _fm(sum((_qty(r["stock_value"]) for r in rows), Decimal("0"))),
            "low_stock_items": sum(1 for r in rows if r["status"] == "LOW"),
            "out_of_stock_items": sum(1 for r in rows if r["status"] == "OUT"),
            "today_purchase": _fm(purchase_total),
            "today_sale": _fm(sale_total),
            "pending_indents": pending_indents,
        }

    @staticmethod
    async def stock_summary_report(
        tenant_id: str, location_scope: str | None, stock_location_id: str | None = None
    ) -> list[dict]:
        rows = await StoreService.current_stock(tenant_id, location_scope, stock_location_id)
        grouped: dict[tuple[str, str], dict] = {}
        for row in rows:
            key = (row["category_id"] or "", row["category_name"] or "Uncategorised")
            bucket = grouped.setdefault(
                key,
                {
                    "category_id": row["category_id"],
                    "category_name": row["category_name"] or "Uncategorised",
                    "items": 0,
                    "quantity": 0.0,
                    "value": 0.0,
                },
            )
            bucket["items"] += 1
            bucket["quantity"] = _fq(_qty(bucket["quantity"]) + _qty(row["available_qty"]))
            bucket["value"] = _fm(_money(bucket["value"]) + _money(row["stock_value"]))
        return sorted(grouped.values(), key=lambda row: row["category_name"])

    @staticmethod
    async def movement_report(
        tenant_id: str,
        location_scope: str | None,
        stock_location_id: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> list[dict]:
        rows = await StoreService.ledger(
            tenant_id,
            location_scope,
            stock_location_id,
            date_from=date_from,
            date_to=date_to,
            limit=2000,
        )
        grouped: dict[tuple[str, str], dict] = {}
        for row in rows:
            day = str(row["transaction_date"])[:10]
            key = (day, row["transaction_type"])
            bucket = grouped.setdefault(
                key,
                {
                    "date": day,
                    "transaction_type": row["transaction_type"],
                    "lines": 0,
                    "quantity": 0.0,
                    "value": 0.0,
                },
            )
            bucket["lines"] += 1
            bucket["quantity"] = _fq(_qty(bucket["quantity"]) + _qty(row["quantity"]))
            bucket["value"] = _fm(_money(bucket["value"]) + _money(row["unit_cost"]) * abs(_qty(row["quantity"])))
        return sorted(grouped.values(), key=lambda row: (row["date"], row["transaction_type"]))
