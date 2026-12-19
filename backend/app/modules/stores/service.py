"""Stores service: masters, documents, stock engine, dashboard and reports.

A store document is one row in ``store_documents`` with typed lines. Its stock
effect is derived from ``document_type`` and status:

  DRAFT    saved only, no stock or ledger effect
  PENDING  outward / returns awaiting approval, inward awaiting QC receipt
  POSTED   stock (and, for money documents, the accounts voucher) posted

Every posting runs in one transaction: document + lines + stock ledger +
balances (+ accounts voucher) + audit. Balances are materialised, the ledger
is append-only, and a document is cancelled - never deleted.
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
from app.core.time import today as tenant_today

DOCUMENT_TYPES = (
    "PURCHASE",
    "PURCHASE_RETURN",
    "SALE",
    "SALE_RETURN",
    "OUTWARD",
    "INWARD",
    "ADJUSTMENT",
)
DOCUMENT_LABELS = {
    "PURCHASE": "Purchase",
    "PURCHASE_RETURN": "Purchase Return",
    "SALE": "Sale",
    "SALE_RETURN": "Sale Return",
    "OUTWARD": "Outward",
    "INWARD": "Inward",
    "ADJUSTMENT": "Stock Adjustment",
}
DOCUMENT_PREFIXES = {
    "PURCHASE": "PUR",
    "PURCHASE_RETURN": "PRT",
    "SALE": "SAL",
    "SALE_RETURN": "SRT",
    "OUTWARD": "OUT",
    "INWARD": "INW",
    "ADJUSTMENT": "ADJ",
}
INBOUND_TYPES = ("PURCHASE", "SALE_RETURN")
OUTBOUND_TYPES = ("SALE", "OUTWARD", "PURCHASE_RETURN")
#: Types created PENDING and posted only on approval.
PENDING_TYPES = ("OUTWARD", "PURCHASE_RETURN", "SALE_RETURN")
RETURN_ORIGINALS = {"PURCHASE_RETURN": "PURCHASE", "SALE_RETURN": "SALE"}
PARTY_TYPES = {
    "PURCHASE": "SUPPLIER",
    "PURCHASE_RETURN": "SUPPLIER",
    "SALE": "STUDENT",
    "SALE_RETURN": "STUDENT",
}
ADJUSTMENT_TYPES = ("INCREASE", "DECREASE", "DAMAGED", "EXPIRED", "LOST", "CORRECTION")
SORTABLE_COLUMNS = {
    "document_no": "document_no",
    "document_date": "document_date",
    "document_type": "document_type",
    "amount": "total_amount",
    "status": "status",
}


class StoresError(Exception):
    """Expected, user-facing stores validation error."""


def _id() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(UTC)


def _dec(value: Any) -> Decimal:
    try:
        return Decimal(str(value or 0))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise StoresError("INVALID_AMOUNT") from exc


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
        raise StoresError("INVALID_DATE") from exc


def _json(value: Any) -> str | None:
    return json.dumps(value, default=str) if value is not None else None


def _audit_row(tenant_id: str, entity_type: str, entity_id: str, action: str,
               actor_id: str | None, before: Any, after: Any, reason: str | None):
    from app.models import StoresAuditEvent

    return StoresAuditEvent(
        id=_id(), institution_id=tenant_id, entity_type=entity_type,
        entity_id=entity_id, action=action, actor_id=actor_id,
        before_state=_json(before), after_state=_json(after), reason=reason,
        created_at=_now(),
    )


def _audit(session: Any, tenant_id: str, entity_type: str, entity_id: str, action: str,
           actor_id: str | None, before: Any = None, after: Any = None,
           reason: str | None = None) -> None:
    session.add(_audit_row(tenant_id, entity_type, entity_id, action, actor_id, before, after, reason))


class StoresService:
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

    # ── config / masters ───────────────────────────────────────────────────
    @staticmethod
    async def config(tenant_id: str) -> dict:
        from app.models import (
            AccountsSettings,
            Admission,
            ItemCategory,
            StockBalance,
            StockLocation,
            StoreCustomer,
            StoreDocument,
            StoreItem,
            StoreTaxRate,
            Supplier,
            Unit,
        )

        factory = get_session_factory()
        async with factory() as session:
            categories = (
                await session.execute(
                    select(ItemCategory)
                    .where(ItemCategory.institution_id == tenant_id)
                    .order_by(ItemCategory.name)
                )
            ).scalars().all()
            item_counts = {
                row[0]: int(row[1])
                for row in (
                    await session.execute(
                        select(StoreItem.category_id, func.count())
                        .where(
                            StoreItem.institution_id == tenant_id,
                            StoreItem.category_id.is_not(None),
                        )
                        .group_by(StoreItem.category_id)
                    )
                ).all()
            }
            items = (
                await session.execute(
                    select(StoreItem)
                    .where(StoreItem.institution_id == tenant_id)
                    .order_by(StoreItem.name)
                )
            ).scalars().all()
            stock_by_item = {
                row[0]: _money(row[1])
                for row in (
                    await session.execute(
                        select(StockBalance.item_id, func.coalesce(func.sum(StockBalance.quantity), 0))
                        .where(StockBalance.institution_id == tenant_id)
                        .group_by(StockBalance.item_id)
                    )
                ).all()
            }
            locations = (
                await session.execute(
                    select(StockLocation)
                    .where(StockLocation.institution_id == tenant_id)
                    .order_by(StockLocation.name)
                )
            ).scalars().all()
            suppliers = (
                await session.execute(
                    select(Supplier)
                    .where(Supplier.institution_id == tenant_id)
                    .order_by(Supplier.name)
                )
            ).scalars().all()
            units = (
                await session.execute(
                    select(Unit).where(Unit.institution_id == tenant_id).order_by(Unit.name)
                )
            ).scalars().all()
            customers = (
                await session.execute(
                    select(StoreCustomer)
                    .where(StoreCustomer.institution_id == tenant_id)
                    .order_by(StoreCustomer.name)
                )
            ).scalars().all()
            tax_rates = (
                await session.execute(
                    select(StoreTaxRate)
                    .where(StoreTaxRate.institution_id == tenant_id)
                    .order_by(StoreTaxRate.name)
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
                    .limit(500)
                )
            ).scalars().all()
            settings = (
                await session.execute(
                    select(AccountsSettings).where(AccountsSettings.institution_id == tenant_id)
                )
            ).scalar_one_or_none()
            campus_ids = (
                await session.execute(
                    select(StoreDocument.campus_id)
                    .where(
                        StoreDocument.institution_id == tenant_id,
                        StoreDocument.campus_id.is_not(None),
                    )
                    .distinct()
                    .order_by(StoreDocument.campus_id)
                )
            ).scalars().all()
            institution = await StoresService._institution_row(tenant_id)
        return {
            "categories": [
                {
                    "id": row.id, "code": row.code, "name": row.name,
                    "description": row.description, "is_active": row.is_active,
                    "item_count": item_counts.get(row.id, 0),
                }
                for row in categories
            ],
            "items": [
                {
                    "id": row.id, "code": row.code, "name": row.name,
                    "barcode": row.barcode, "subcategory": row.subcategory,
                    "description": row.description,
                    "category_id": row.category_id, "unit_id": row.unit_id,
                    "purchase_price": _money(row.purchase_price),
                    "selling_price": _money(row.selling_price),
                    "gst_rate": _money(row.gst_rate),
                    "reorder_level": _money(row.reorder_level),
                    "min_stock_level": _money(row.reorder_level),
                    "max_stock_level": _money(row.max_stock_level),
                    "opening_stock": _money(row.opening_stock),
                    "image_url": row.image_url,
                    "stock_quantity": stock_by_item.get(row.id, 0.0),
                    "is_active": row.is_active,
                }
                for row in items
            ],
            "locations": [
                {"id": row.id, "code": row.code, "name": row.name,
                 "location_type": row.location_type, "is_active": row.is_active}
                for row in locations
            ],
            "suppliers": [
                {"id": row.id, "code": row.code, "name": row.name, "phone": row.phone,
                 "contact_person": row.contact_person, "email": row.email, "address": row.address}
                for row in suppliers
            ],
            "units": [
                {"id": row.id, "code": row.code, "name": row.name, "is_active": row.is_active}
                for row in units
            ],
            "customers": [
                {"id": row.id, "name": row.name, "kind": row.kind,
                 "admission_no": row.admission_no, "student_id": row.student_id, "phone": row.phone}
                for row in customers
            ],
            "tax_rates": [
                {"id": row.id, "name": row.name, "rate": _money(row.rate), "is_active": row.is_active}
                for row in tax_rates
            ],
            "students": [
                {"student_id": row.student_id, "admission_no": row.admission_no,
                 "name": row.student_name}
                for row in students
            ],
            "payment_modes": (
                list(settings.payment_modes or [])
                if settings is not None and settings.payment_modes
                else ["CASH", "BANK_TRANSFER", "CHEQUE", "UPI", "CREDIT"]
            ),
            "document_types": [
                {"value": doc_type, "label": DOCUMENT_LABELS[doc_type]}
                for doc_type in DOCUMENT_TYPES
            ],
            "branches": [
                {"value": "current", "label": StoresService._institution_name(institution)},
                *[{"value": value, "label": f"Branch {value}"} for value in campus_ids],
            ],
        }

    @staticmethod
    async def create_category(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import ItemCategory

        code = str(data.get("code") or "").strip()
        name = str(data.get("name") or "").strip()
        if not code or not name:
            raise StoresError("CATEGORY_CODE_NAME_REQUIRED")
        factory = get_session_factory()
        async with factory() as session:
            row = ItemCategory(
                id=_id(), institution_id=tenant_id, code=code, name=name,
                description=data.get("description"), is_active=bool(data.get("is_active", True)),
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                raise StoresError("DUPLICATE_CATEGORY_CODE") from exc
            _audit(session, tenant_id, "item_category", row.id, "created", actor_id, after={"code": code})
            await session.commit()
        return {"id": row.id, "code": row.code, "name": row.name}

    @staticmethod
    async def update_category(tenant_id: str, actor_id: str, category_id: str, data: dict) -> dict:
        from app.models import ItemCategory

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(ItemCategory).where(
                        ItemCategory.institution_id == tenant_id, ItemCategory.id == category_id
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise StoresError("CATEGORY_NOT_FOUND")
            if data.get("name") is not None:
                row.name = str(data["name"]).strip()
            if data.get("description") is not None:
                row.description = data["description"]
            if data.get("is_active") is not None:
                row.is_active = bool(data["is_active"])
            _audit(session, tenant_id, "item_category", row.id, "updated", actor_id, after={"name": row.name})
            await session.commit()
        return {"id": row.id, "name": row.name, "is_active": row.is_active}

    @staticmethod
    async def delete_category(tenant_id: str, actor_id: str, category_id: str) -> dict:
        from app.models import ItemCategory, StoreItem

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(ItemCategory).where(
                        ItemCategory.institution_id == tenant_id, ItemCategory.id == category_id
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise StoresError("CATEGORY_NOT_FOUND")
            in_use = (
                await session.execute(
                    select(func.count()).select_from(StoreItem).where(
                        StoreItem.institution_id == tenant_id,
                        StoreItem.category_id == category_id,
                    )
                )
            ).scalar_one()
            if in_use:
                raise StoresError("CATEGORY_IN_USE")
            _audit(session, tenant_id, "item_category", row.id, "deleted", actor_id,
                   before={"code": row.code, "name": row.name})
            await session.delete(row)
            await session.commit()
        return {"id": category_id, "deleted": True}

    @staticmethod
    async def create_item(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import ItemCategory, StockLocation, StoreItem, Unit

        code = str(data.get("code") or "").strip()
        name = str(data.get("name") or "").strip()
        if not code or not name:
            raise StoresError("ITEM_CODE_NAME_REQUIRED")
        factory = get_session_factory()
        async with factory() as session:
            if data.get("category_id"):
                category = (
                    await session.execute(
                        select(ItemCategory).where(
                            ItemCategory.institution_id == tenant_id,
                            ItemCategory.id == data["category_id"],
                        )
                    )
                ).scalar_one_or_none()
                if category is None:
                    raise StoresError("CATEGORY_NOT_FOUND")
            if data.get("unit_id"):
                unit = (
                    await session.execute(
                        select(Unit).where(Unit.institution_id == tenant_id, Unit.id == data["unit_id"])
                    )
                ).scalar_one_or_none()
                if unit is None:
                    raise StoresError("UNIT_NOT_FOUND")
            opening_stock = _dec(data.get("opening_stock"))
            row = StoreItem(
                id=_id(), institution_id=tenant_id, code=code, name=name,
                barcode=str(data["barcode"]).strip() or None if data.get("barcode") else None,
                subcategory=data.get("subcategory") or None,
                description=data.get("description") or None,
                category_id=data.get("category_id") or None,
                unit_id=data.get("unit_id") or None,
                purchase_price=_dec(data.get("purchase_price")),
                selling_price=_dec(data.get("selling_price")),
                gst_rate=_dec(data.get("gst_rate")),
                reorder_level=_dec(data.get("min_stock_level", data.get("reorder_level"))),
                max_stock_level=_dec(data.get("max_stock_level")),
                opening_stock=opening_stock,
                image_url=data.get("image_url") or None,
                is_active=bool(data.get("is_active", True)),
            )
            session.add(row)
            try:
                await session.flush()
            except IntegrityError as exc:
                raise StoresError("DUPLICATE_ITEM_CODE") from exc
            if opening_stock > 0:
                location_id = data.get("opening_location_id") or data.get("location_id")
                location = None
                if location_id:
                    location = (
                        await session.execute(
                            select(StockLocation).where(
                                StockLocation.institution_id == tenant_id,
                                StockLocation.id == location_id,
                            )
                        )
                    ).scalar_one_or_none()
                if location is None:
                    location = (
                        await session.execute(
                            select(StockLocation).where(
                                StockLocation.institution_id == tenant_id,
                                StockLocation.is_active.is_(True),
                            ).order_by(StockLocation.created_at).limit(1)
                        )
                    ).scalars().first()
                if location is None:
                    raise StoresError("LOCATION_NOT_FOUND")
                await StoresService._receive_stock(
                    session, tenant_id, location_id=location.id, item_id=row.id,
                    quantity=opening_stock, unit_cost=_dec(data.get("purchase_price")),
                    movement_type="OPENING", reference_type="ITEM", reference_id=row.id,
                    campus_id=data.get("campus_id") or None, actor_id=actor_id,
                    remarks="Opening stock",
                )
            _audit(session, tenant_id, "store_item", row.id, "created", actor_id, after={"code": code})
            try:
                await session.commit()
            except IntegrityError as exc:
                raise StoresError("DUPLICATE_ITEM_CODE") from exc
        return {"id": row.id, "code": row.code, "name": row.name, "barcode": row.barcode}

    @staticmethod
    async def update_item(tenant_id: str, actor_id: str, item_id: str, data: dict) -> dict:
        from app.models import StoreItem

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(StoreItem).where(
                        StoreItem.institution_id == tenant_id, StoreItem.id == item_id
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise StoresError("ITEM_NOT_FOUND")
            if data.get("name") is not None:
                row.name = str(data["name"]).strip()
            if data.get("barcode") is not None:
                row.barcode = str(data["barcode"]).strip() or None
            if data.get("subcategory") is not None:
                row.subcategory = data["subcategory"] or None
            if data.get("description") is not None:
                row.description = data["description"] or None
            if data.get("category_id") is not None:
                row.category_id = data["category_id"] or None
            if data.get("unit_id") is not None:
                row.unit_id = data["unit_id"] or None
            if data.get("purchase_price") is not None:
                row.purchase_price = _dec(data["purchase_price"])
            if data.get("selling_price") is not None:
                row.selling_price = _dec(data["selling_price"])
            if data.get("gst_rate") is not None:
                row.gst_rate = _dec(data["gst_rate"])
            if data.get("min_stock_level") is not None:
                row.reorder_level = _dec(data["min_stock_level"])
            if data.get("reorder_level") is not None:
                row.reorder_level = _dec(data["reorder_level"])
            if data.get("max_stock_level") is not None:
                row.max_stock_level = _dec(data["max_stock_level"])
            if data.get("image_url") is not None:
                row.image_url = data["image_url"] or None
            if data.get("is_active") is not None:
                row.is_active = bool(data["is_active"])
            _audit(session, tenant_id, "store_item", row.id, "updated", actor_id, after={"name": row.name})
            try:
                await session.commit()
            except IntegrityError as exc:
                raise StoresError("DUPLICATE_ITEM_CODE") from exc
        return {"id": row.id, "name": row.name, "is_active": row.is_active}

    @staticmethod
    async def create_supplier(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import Supplier

        name = str(data.get("name") or "").strip()
        if not name:
            raise StoresError("SUPPLIER_NAME_REQUIRED")
        code = str(data.get("code") or "").strip() or name.upper()[:20].replace(" ", "-")
        factory = get_session_factory()
        async with factory() as session:
            row = Supplier(
                id=_id(), institution_id=tenant_id, name=name, code=code,
                contact_person=data.get("contact_person"), phone=data.get("phone"),
                email=data.get("email"), address=data.get("address"),
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                raise StoresError("DUPLICATE_SUPPLIER_CODE") from exc
            _audit(session, tenant_id, "supplier", row.id, "created", actor_id, after={"name": name})
            await session.commit()
        return {"id": row.id, "code": row.code, "name": row.name}

    @staticmethod
    async def update_supplier(tenant_id: str, actor_id: str, supplier_id: str, data: dict) -> dict:
        from app.models import Supplier

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(Supplier).where(
                        Supplier.institution_id == tenant_id, Supplier.id == supplier_id
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise StoresError("SUPPLIER_NOT_FOUND")
            for field in ("name", "contact_person", "phone", "email", "address"):
                if data.get(field) is not None:
                    setattr(row, field, data[field])
            if data.get("is_active") is not None:
                row.is_active = bool(data["is_active"])
            _audit(session, tenant_id, "supplier", row.id, "updated", actor_id, after={"name": row.name})
            await session.commit()
        return {"id": row.id, "name": row.name, "is_active": row.is_active}

    @staticmethod
    async def create_location(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import StockLocation

        name = str(data.get("name") or "").strip()
        if not name:
            raise StoresError("LOCATION_NAME_REQUIRED")
        code = str(data.get("code") or "").strip() or name.upper()[:10].replace(" ", "")
        factory = get_session_factory()
        async with factory() as session:
            row = StockLocation(
                id=_id(), institution_id=tenant_id, name=name, code=code,
                description=data.get("description"), location_type="STORE",
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                raise StoresError("DUPLICATE_LOCATION_CODE") from exc
            _audit(session, tenant_id, "stock_location", row.id, "created", actor_id, after={"name": name})
            await session.commit()
        return {"id": row.id, "code": row.code, "name": row.name}

    @staticmethod
    async def update_location(tenant_id: str, actor_id: str, location_id: str, data: dict) -> dict:
        from app.models import StockLocation

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(StockLocation).where(
                        StockLocation.institution_id == tenant_id, StockLocation.id == location_id
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise StoresError("LOCATION_NOT_FOUND")
            if data.get("name") is not None:
                row.name = str(data["name"]).strip()
            if data.get("description") is not None:
                row.description = data["description"]
            if data.get("is_active") is not None:
                row.is_active = bool(data["is_active"])
            _audit(session, tenant_id, "stock_location", row.id, "updated", actor_id, after={"name": row.name})
            await session.commit()
        return {"id": row.id, "name": row.name, "is_active": row.is_active}

    @staticmethod
    async def create_unit(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import Unit

        name = str(data.get("name") or "").strip()
        code = str(data.get("code") or "").strip()
        if not name or not code:
            raise StoresError("UNIT_CODE_NAME_REQUIRED")
        factory = get_session_factory()
        async with factory() as session:
            row = Unit(id=_id(), institution_id=tenant_id, name=name, code=code)
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                raise StoresError("DUPLICATE_UNIT_CODE") from exc
            _audit(session, tenant_id, "unit", row.id, "created", actor_id, after={"code": code})
            await session.commit()
        return {"id": row.id, "code": row.code, "name": row.name}

    @staticmethod
    async def update_unit(tenant_id: str, actor_id: str, unit_id: str, data: dict) -> dict:
        from app.models import Unit

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(Unit).where(Unit.institution_id == tenant_id, Unit.id == unit_id)
                )
            ).scalar_one_or_none()
            if row is None:
                raise StoresError("UNIT_NOT_FOUND")
            if data.get("name") is not None:
                row.name = str(data["name"]).strip()
            if data.get("is_active") is not None:
                row.is_active = bool(data["is_active"])
            _audit(session, tenant_id, "unit", row.id, "updated", actor_id, after={"name": row.name})
            await session.commit()
        return {"id": row.id, "name": row.name, "is_active": row.is_active}

    @staticmethod
    async def create_customer(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import StoreCustomer

        name = str(data.get("name") or "").strip()
        if not name:
            raise StoresError("CUSTOMER_NAME_REQUIRED")
        factory = get_session_factory()
        async with factory() as session:
            row = StoreCustomer(
                id=_id(), institution_id=tenant_id, name=name,
                kind=str(data.get("kind") or "PUBLIC").upper(),
                admission_no=data.get("admission_no") or None,
                student_id=data.get("student_id") or None,
                phone=data.get("phone") or None,
            )
            session.add(row)
            _audit(session, tenant_id, "store_customer", row.id, "created", actor_id, after={"name": name})
            await session.commit()
        return {"id": row.id, "name": row.name}

    @staticmethod
    async def update_customer(tenant_id: str, actor_id: str, customer_id: str, data: dict) -> dict:
        from app.models import StoreCustomer

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(StoreCustomer).where(
                        StoreCustomer.institution_id == tenant_id, StoreCustomer.id == customer_id
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise StoresError("CUSTOMER_NOT_FOUND")
            for field in ("name", "kind", "admission_no", "student_id", "phone"):
                if data.get(field) is not None:
                    setattr(row, field, data[field])
            if data.get("is_active") is not None:
                row.is_active = bool(data["is_active"])
            _audit(session, tenant_id, "store_customer", row.id, "updated", actor_id, after={"name": row.name})
            await session.commit()
        return {"id": row.id, "name": row.name, "is_active": row.is_active}

    @staticmethod
    async def create_tax_rate(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import StoreTaxRate

        name = str(data.get("name") or "").strip()
        if not name:
            raise StoresError("TAX_NAME_REQUIRED")
        factory = get_session_factory()
        async with factory() as session:
            row = StoreTaxRate(
                id=_id(), institution_id=tenant_id, name=name,
                rate=_dec(data.get("rate")), is_active=bool(data.get("is_active", True)),
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                raise StoresError("DUPLICATE_TAX_NAME") from exc
            _audit(session, tenant_id, "store_tax_rate", row.id, "created", actor_id, after={"name": name})
            await session.commit()
        return {"id": row.id, "name": row.name, "rate": _money(row.rate)}

    @staticmethod
    async def update_tax_rate(tenant_id: str, actor_id: str, tax_id: str, data: dict) -> dict:
        from app.models import StoreTaxRate

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(StoreTaxRate).where(
                        StoreTaxRate.institution_id == tenant_id, StoreTaxRate.id == tax_id
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise StoresError("TAX_RATE_NOT_FOUND")
            if data.get("name") is not None:
                row.name = str(data["name"]).strip()
            if data.get("rate") is not None:
                row.rate = _dec(data["rate"])
            if data.get("is_active") is not None:
                row.is_active = bool(data["is_active"])
            _audit(session, tenant_id, "store_tax_rate", row.id, "updated", actor_id, after={"name": row.name})
            await session.commit()
        return {"id": row.id, "name": row.name, "rate": _money(row.rate)}

    # ── stock engine ────────────────────────────────────────────────────────
    @staticmethod
    async def _batch(session: Any, tenant_id: str, location_id: str, item_id: str,
                     batch_no: str, expiry: date | None = None) -> Any:
        from app.models import StockBatch

        batch_no = (batch_no or "DEFAULT").strip() or "DEFAULT"
        batch = (
            await session.execute(
                select(StockBatch).where(
                    StockBatch.institution_id == tenant_id,
                    StockBatch.location_id == location_id,
                    StockBatch.item_id == item_id,
                    StockBatch.batch_no == batch_no,
                ).with_for_update()
            )
        ).scalar_one_or_none()
        if batch is None:
            batch = StockBatch(
                id=_id(), institution_id=tenant_id, location_id=location_id,
                item_id=item_id, batch_no=batch_no, expiry_date=expiry,
            )
            session.add(batch)
            await session.flush()
        return batch

    @staticmethod
    async def _receive_stock(
        session: Any, tenant_id: str, *, location_id: str, item_id: str,
        quantity: Decimal, unit_cost: Decimal, movement_type: str,
        reference_type: str, reference_id: str, campus_id: str | None,
        actor_id: str | None, remarks: str | None = None,
        batch_no: str = "DEFAULT", expiry: date | None = None,
    ) -> Decimal:
        from app.models import StockBalance, StockLedger

        batch = await StoresService._batch(
            session, tenant_id, location_id, item_id, batch_no, expiry
        )
        balance = (
            await session.execute(
                select(StockBalance).where(
                    StockBalance.institution_id == tenant_id,
                    StockBalance.location_id == location_id,
                    StockBalance.item_id == item_id,
                    StockBalance.batch_id == batch.id,
                ).with_for_update()
            )
        ).scalar_one_or_none()
        if balance is None:
            balance = StockBalance(
                id=_id(), institution_id=tenant_id, location_id=location_id,
                item_id=item_id, batch_id=batch.id,
                quantity=Decimal("0"), average_cost=Decimal("0"),
            )
            session.add(balance)
            await session.flush()
        old_qty = _dec(balance.quantity)
        new_qty = old_qty + quantity
        if new_qty > 0:
            balance.average_cost = _q4(
                ((old_qty * _dec(balance.average_cost)) + (quantity * unit_cost)) / new_qty
            )
        balance.quantity = _q4(new_qty)
        session.add(
            StockLedger(
                id=_id(), institution_id=tenant_id, location_id=location_id,
                item_id=item_id, batch_id=batch.id, campus_id=campus_id,
                movement_type=movement_type, reference_type=reference_type,
                reference_id=reference_id, quantity=_q4(quantity),
                unit_cost=_q4(unit_cost), balance_after=_q4(new_qty),
                actor_id=actor_id, remarks=remarks, occurred_at=_now(),
            )
        )
        return _q4(new_qty)

    @staticmethod
    async def _issue_stock(
        session: Any, tenant_id: str, *, location_id: str, item_id: str,
        quantity: Decimal, movement_type: str, reference_type: str,
        reference_id: str, campus_id: str | None, actor_id: str | None,
        remarks: str | None = None,
    ) -> Decimal:
        """Consume stock FIFO across batches. Returns the cost of the issue."""
        from app.models import StockBalance, StockLedger

        rows = (
            await session.execute(
                select(StockBalance)
                .where(
                    StockBalance.institution_id == tenant_id,
                    StockBalance.location_id == location_id,
                    StockBalance.item_id == item_id,
                    StockBalance.quantity > 0,
                )
                .order_by(StockBalance.created_at, StockBalance.id)
                .with_for_update()
            )
        ).scalars().all()
        available = sum((_dec(row.quantity) for row in rows), Decimal("0"))
        if available < quantity:
            raise StoresError("INSUFFICIENT_STOCK")
        remaining = quantity
        cost = Decimal("0")
        for balance in rows:
            if remaining <= 0:
                break
            take = min(_dec(balance.quantity), remaining)
            if take <= 0:
                continue
            unit_cost = _dec(balance.average_cost)
            balance.quantity = _q4(_dec(balance.quantity) - take)
            cost += take * unit_cost
            session.add(
                StockLedger(
                    id=_id(), institution_id=tenant_id, location_id=location_id,
                    item_id=item_id, batch_id=balance.batch_id, campus_id=campus_id,
                    movement_type=movement_type, reference_type=reference_type,
                    reference_id=reference_id, quantity=_q4(-take),
                    unit_cost=_q4(unit_cost), balance_after=_q4(balance.quantity),
                    actor_id=actor_id, remarks=remarks, occurred_at=_now(),
                )
            )
            remaining -= take
        return _q2(cost)

    @staticmethod
    async def _reverse_stock(session: Any, tenant_id: str, document_id: str,
                             actor_id: str | None, reason: str | None) -> None:
        """Undo a posted document's original ledger rows, one by one."""
        from app.models import StockBalance, StockLedger

        entries = (
            await session.execute(
                select(StockLedger)
                .where(
                    StockLedger.institution_id == tenant_id,
                    StockLedger.reference_id == document_id,
                    StockLedger.reference_type != "REVERSAL",
                )
                .order_by(StockLedger.created_at, StockLedger.id)
            )
        ).scalars().all()
        for entry in entries:
            balance = (
                await session.execute(
                    select(StockBalance).where(
                        StockBalance.institution_id == tenant_id,
                        StockBalance.location_id == entry.location_id,
                        StockBalance.item_id == entry.item_id,
                        StockBalance.batch_id == entry.batch_id,
                    ).with_for_update()
                )
            ).scalar_one_or_none()
            if balance is None:
                raise StoresError("STOCK_STATE_MISMATCH")
            restored = _dec(balance.quantity) - _dec(entry.quantity)
            if restored < 0:
                raise StoresError("STOCK_ALREADY_CONSUMED")
            balance.quantity = _q4(restored)
            session.add(
                StockLedger(
                    id=_id(), institution_id=tenant_id, location_id=entry.location_id,
                    item_id=entry.item_id, batch_id=entry.batch_id,
                    campus_id=entry.campus_id, movement_type="REVERSAL",
                    reference_type="REVERSAL", reference_id=document_id,
                    quantity=_q4(-_dec(entry.quantity)), unit_cost=entry.unit_cost,
                    balance_after=_q4(restored), actor_id=actor_id,
                    remarks=reason or f"Reversal of {entry.movement_type}",
                    occurred_at=_now(),
                )
            )

    # ── documents ───────────────────────────────────────────────────────────
    @staticmethod
    def _document_filters(filters: dict | None) -> dict:
        filters = filters or {}
        return {
            "document_type": (filters.get("document_type") or "").upper() or None,
            "status": (filters.get("status") or "").upper() or None,
            "date_from": filters.get("date_from") or None,
            "date_to": filters.get("date_to") or None,
            "branch": filters.get("branch") or None,
            "item_id": filters.get("item_id") or None,
            "search": (filters.get("search") or "").strip(),
            "page": max(1, int(filters.get("page") or 1)),
            "page_size": min(200, max(1, int(filters.get("page_size") or 25))),
            "sort_by": filters.get("sort_by") or "document_date",
            "sort_dir": "asc" if str(filters.get("sort_dir") or "").lower() == "asc" else "desc",
        }

    @staticmethod
    def _document_row(row: Any, location_name: str | None = None,
                      lines: list[dict] | None = None) -> dict:
        return {
            "id": row.id,
            "document_type": row.document_type,
            "document_label": DOCUMENT_LABELS.get(row.document_type, row.document_type),
            "document_no": row.document_no,
            "document_date": row.document_date.isoformat(),
            "status": row.status,
            "campus_id": row.campus_id,
            "party_type": row.party_type,
            "party_id": row.party_id,
            "party_name": row.party_name,
            "admission_no": row.admission_no,
            "location_id": row.location_id,
            "location_name": location_name,
            "to_location_id": row.to_location_id,
            "source_document_id": row.source_document_id,
            "reference_no": row.reference_no,
            "invoice_no": row.invoice_no,
            "invoice_date": row.invoice_date.isoformat() if row.invoice_date else None,
            "department": row.department,
            "authorized_by": row.authorized_by,
            "payment_mode": row.payment_mode,
            "payment_status": row.payment_status,
            "bank_account_id": row.bank_account_id,
            "adjustment_type": row.adjustment_type,
            "return_reason": row.return_reason,
            "refund_mode": row.refund_mode,
            "total_quantity": _money(row.total_quantity),
            "total_amount": _money(row.total_amount),
            "narration": row.narration,
            "voucher_id": row.voucher_id,
            "fee_receipt_id": row.fee_receipt_id,
            "created_by": row.created_by,
            "cancelled_at": row.cancelled_at.isoformat() if row.cancelled_at else None,
            "cancellation_reason": row.cancellation_reason,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "items": lines or [],
        }

    @staticmethod
    async def _lines_for(session: Any, tenant_id: str, document_ids: list[str]) -> dict[str, list[dict]]:
        from app.models import StoreDocumentItem, StoreItem

        grouped: dict[str, list[dict]] = {}
        if not document_ids:
            return grouped
        for line, item_name, item_code in (
            await session.execute(
                select(StoreDocumentItem, StoreItem.name, StoreItem.code)
                .join(StoreItem, StoreItem.id == StoreDocumentItem.item_id)
                .where(
                    StoreDocumentItem.institution_id == tenant_id,
                    StoreDocumentItem.document_id.in_(document_ids),
                    StoreItem.institution_id == tenant_id,
                )
                .order_by(StoreDocumentItem.sort_order)
            )
        ).all():
            grouped.setdefault(line.document_id, []).append(
                {
                    "id": line.id, "item_id": line.item_id, "item_name": item_name,
                    "item_code": item_code, "batch_no": line.batch_no,
                    "expiry_date": line.expiry_date.isoformat() if line.expiry_date else None,
                    "quantity": _money(line.quantity),
                    "accepted_qty": _money(line.accepted_qty),
                    "rejected_qty": _money(line.rejected_qty),
                    "damaged_qty": _money(line.damaged_qty),
                    "rate": _money(line.rate), "discount": _money(line.discount),
                    "tax": _money(line.tax), "amount": _money(line.amount),
                    "remarks": line.remarks,
                }
            )
        return grouped

    @staticmethod
    async def list_documents(tenant_id: str, filters: dict | None = None) -> dict:
        from app.models import StockLocation, StoreDocument, StoreDocumentItem

        clean = StoresService._document_filters(filters)
        conditions = [StoreDocument.institution_id == tenant_id]
        if clean["document_type"]:
            if clean["document_type"] not in DOCUMENT_TYPES:
                raise StoresError("INVALID_DOCUMENT_TYPE")
            conditions.append(StoreDocument.document_type == clean["document_type"])
        if clean["status"]:
            conditions.append(StoreDocument.status == clean["status"])
        if clean["date_from"]:
            conditions.append(StoreDocument.document_date >= _date(clean["date_from"]))
        if clean["date_to"]:
            conditions.append(StoreDocument.document_date <= _date(clean["date_to"]))
        if clean["branch"] and clean["branch"] != "all":
            if clean["branch"] == "current":
                conditions.append(StoreDocument.campus_id.is_(None))
            else:
                conditions.append(StoreDocument.campus_id == clean["branch"])
        if clean["item_id"]:
            conditions.append(
                StoreDocument.id.in_(
                    select(StoreDocumentItem.document_id).where(
                        StoreDocumentItem.institution_id == tenant_id,
                        StoreDocumentItem.item_id == clean["item_id"],
                    )
                )
            )
        if clean["search"]:
            term = f"%{clean['search'].lower()}%"
            conditions.append(
                or_(
                    func.lower(StoreDocument.document_no).like(term),
                    func.lower(func.coalesce(StoreDocument.party_name, "")).like(term),
                    func.lower(func.coalesce(StoreDocument.reference_no, "")).like(term),
                    func.lower(func.coalesce(StoreDocument.invoice_no, "")).like(term),
                    func.lower(func.coalesce(StoreDocument.narration, "")).like(term),
                )
            )
        sort_column = getattr(StoreDocument, SORTABLE_COLUMNS.get(clean["sort_by"], "document_date"))
        order = sort_column.asc() if clean["sort_dir"] == "asc" else sort_column.desc()

        factory = get_session_factory()
        async with factory() as session:
            total = (
                await session.execute(select(func.count()).select_from(StoreDocument).where(*conditions))
            ).scalar_one()
            total_amount = (
                await session.execute(
                    select(func.coalesce(func.sum(StoreDocument.total_amount), 0)).where(*conditions)
                )
            ).scalar_one()
            rows = (
                await session.execute(
                    select(StoreDocument, StockLocation.name)
                    .outerjoin(StockLocation, StockLocation.id == StoreDocument.location_id)
                    .where(StoreDocument.institution_id == tenant_id, *conditions)
                    .order_by(order, StoreDocument.id)
                    .offset((clean["page"] - 1) * clean["page_size"])
                    .limit(clean["page_size"])
                )
            ).all()
            lines = await StoresService._lines_for(
                session, tenant_id, [row.id for row, _ in rows]
            )
            items = [
                StoresService._document_row(row, location_name, lines.get(row.id, []))
                for row, location_name in rows
            ]
        return {
            "items": items, "total": int(total), "total_amount": _money(total_amount),
            "page": clean["page"], "page_size": clean["page_size"], "filters": clean,
        }

    @staticmethod
    async def document_detail(tenant_id: str, document_id: str) -> dict:
        from app.models import StockLocation, StoreDocument

        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(StoreDocument).where(
                        StoreDocument.institution_id == tenant_id,
                        StoreDocument.id == document_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise StoresError("DOCUMENT_NOT_FOUND")
            location_name = None
            if row.location_id:
                location_name = (
                    await session.execute(
                        select(StockLocation.name).where(
                            StockLocation.institution_id == tenant_id,
                            StockLocation.id == row.location_id,
                        )
                    )
                ).scalar_one_or_none()
            lines = (await StoresService._lines_for(session, tenant_id, [row.id])).get(row.id, [])
            out = StoresService._document_row(row, location_name, lines)
        return out

    @staticmethod
    async def _validate_return(session: Any, tenant_id: str, doc_type: str,
                               source_document_id: str, lines: list[dict]) -> None:
        from app.models import StoreDocument, StoreDocumentItem

        original = (
            await session.execute(
                select(StoreDocument).where(
                    StoreDocument.institution_id == tenant_id,
                    StoreDocument.id == source_document_id,
                    StoreDocument.document_type == RETURN_ORIGINALS[doc_type],
                    StoreDocument.status == "POSTED",
                )
            )
        ).scalar_one_or_none()
        if original is None:
            raise StoresError("SOURCE_DOCUMENT_NOT_FOUND")
        original_qty: dict[str, Decimal] = {}
        for row in (
            await session.execute(
                select(StoreDocumentItem).where(
                    StoreDocumentItem.institution_id == tenant_id,
                    StoreDocumentItem.document_id == original.id,
                )
            )
        ).scalars().all():
            original_qty[row.item_id] = original_qty.get(row.item_id, Decimal("0")) + _dec(row.quantity)
        already: dict[str, Decimal] = {}
        for row in (
            await session.execute(
                select(StoreDocumentItem)
                .join(StoreDocument, StoreDocument.id == StoreDocumentItem.document_id)
                .where(
                    StoreDocument.institution_id == tenant_id,
                    StoreDocument.source_document_id == original.id,
                    StoreDocument.status != "CANCELLED",
                    StoreDocumentItem.institution_id == tenant_id,
                )
            )
        ).scalars().all():
            already[row.item_id] = already.get(row.item_id, Decimal("0")) + _dec(row.quantity)
        requested: dict[str, Decimal] = {}
        for line in lines:
            requested[line.get("item_id")] = requested.get(line.get("item_id"), Decimal("0")) + _dec(line.get("quantity"))
        for item_id, quantity in requested.items():
            if quantity > original_qty.get(item_id, Decimal("0")) - already.get(item_id, Decimal("0")):
                raise StoresError("RETURN_QUANTITY_EXCEEDED")

    @staticmethod
    async def _post_document(session: Any, tenant_id: str, actor_id: str,
                             document: Any, rows: list[dict]) -> None:
        """Apply stock + accounts effects for a document becoming POSTED."""
        from app.modules.accounts.service import AccountsService

        doc_type = document.document_type
        incoming = doc_type in INBOUND_TYPES or (
            doc_type == "ADJUSTMENT" and document.adjustment_type in ("INCREASE", "CORRECTION")
        )
        for line in rows:
            qty = _dec(line["quantity"])
            if incoming:
                await StoresService._receive_stock(
                    session, tenant_id, location_id=document.location_id,
                    item_id=line["item_id"], quantity=qty, unit_cost=_dec(line["rate"]),
                    movement_type=doc_type, reference_type="DOCUMENT",
                    reference_id=document.id, campus_id=document.campus_id,
                    actor_id=actor_id, remarks=document.narration,
                    batch_no=line["batch_no"], expiry=line.get("expiry_date"),
                )
            else:
                await StoresService._issue_stock(
                    session, tenant_id, location_id=document.location_id,
                    item_id=line["item_id"], quantity=qty, movement_type=doc_type,
                    reference_type="DOCUMENT", reference_id=document.id,
                    campus_id=document.campus_id, actor_id=actor_id,
                    remarks=document.narration,
                )
        if doc_type in ("PURCHASE", "PURCHASE_RETURN", "SALE", "SALE_RETURN"):
            voucher = await AccountsService.post_store_document(
                session, tenant_id, actor_id,
                {
                    "document_id": document.id,
                    "document_no": document.document_no,
                    "document_type": doc_type,
                    "amount": _money(document.total_amount),
                    "payment_mode": document.payment_mode,
                    "bank_account_id": document.bank_account_id,
                },
            )
            if voucher:
                document.voucher_id = voucher.get("id")
        if doc_type == "OUTWARD":
            from app.services.system.document_series_service import DocumentSeriesService

            inward_no = await DocumentSeriesService.next_number(
                series_key="store_inward", scope_chain="institution",
                prefix=DOCUMENT_PREFIXES["INWARD"], session=session,
            )
            from app.models import StoreDocument, StoreDocumentItem

            inward = StoreDocument(
                id=_id(), institution_id=tenant_id, campus_id=document.campus_id,
                document_type="INWARD", document_no=inward_no,
                document_date=document.document_date, status="PENDING",
                party_type="LOCATION", party_id=document.location_id,
                location_id=document.to_location_id,
                source_document_id=document.id, payment_mode="CASH",
                payment_status="PAID",
                total_quantity=document.total_quantity, total_amount=document.total_amount,
                narration=f"Inward against {document.document_no}",
                created_by=actor_id,
            )
            session.add(inward)
            await session.flush()
            for line in rows:
                session.add(
                    StoreDocumentItem(
                        id=_id(), institution_id=tenant_id, document_id=inward.id,
                        item_id=line["item_id"], batch_no=line["batch_no"],
                        quantity=_q4(_dec(line["quantity"])), rate=_dec(line["rate"]),
                        amount=_q2(_dec(line["quantity"]) * _dec(line["rate"])),
                        sort_order=line["sort_order"],
                    )
                )

    @staticmethod
    async def create_document(tenant_id: str, actor_id: str, data: dict) -> dict:
        from app.models import StockLocation, StoreDocument, StoreDocumentItem, StoreItem, Supplier
        from app.services.system.document_series_service import DocumentSeriesService

        doc_type = str(data.get("document_type") or "").upper()
        if doc_type not in DOCUMENT_TYPES:
            raise StoresError("INVALID_DOCUMENT_TYPE")
        if doc_type == "INWARD":
            raise StoresError("INWARD_IS_GENERATED")
        lines = data.get("items") or []
        if not isinstance(lines, list) or not lines:
            raise StoresError("DOCUMENT_ITEMS_REQUIRED")
        doc_date = _date(data.get("document_date") or tenant_today())
        location_id = data.get("location_id")
        to_location_id = data.get("to_location_id")
        adjustment_type = str(data.get("adjustment_type") or "").upper() or None
        if doc_type == "ADJUSTMENT" and adjustment_type not in ADJUSTMENT_TYPES:
            raise StoresError("INVALID_ADJUSTMENT_TYPE")
        if adjustment_type in ("DAMAGED", "EXPIRED", "LOST"):
            adjustment_type = "DECREASE"
        idempotency_key = data.get("idempotency_key")
        source_document_id = data.get("source_document_id") or None
        as_draft = bool(data.get("save_as_draft")) or str(data.get("status") or "").upper() == "DRAFT"

        factory = get_session_factory()
        document_id = None
        async with factory() as session:
            if idempotency_key:
                existing = (
                    await session.execute(
                        select(StoreDocument).where(
                            StoreDocument.institution_id == tenant_id,
                            StoreDocument.idempotency_key == idempotency_key,
                        )
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    detail = await StoresService.document_detail(tenant_id, existing.id)
                    detail["duplicate"] = True
                    return detail
            location = (
                await session.execute(
                    select(StockLocation).where(
                        StockLocation.institution_id == tenant_id,
                        StockLocation.id == location_id,
                    )
                )
            ).scalar_one_or_none()
            if location is None:
                raise StoresError("LOCATION_NOT_FOUND")
            if doc_type == "OUTWARD":
                target = (
                    await session.execute(
                        select(StockLocation).where(
                            StockLocation.institution_id == tenant_id,
                            StockLocation.id == to_location_id,
                        )
                    )
                ).scalar_one_or_none()
                if target is None or target.id == location.id:
                    raise StoresError("INVALID_TRANSFER_LOCATION")

            item_ids = [str(line.get("item_id")) for line in lines if line.get("item_id")]
            item_rows = {
                row.id: row
                for row in (
                    await session.execute(
                        select(StoreItem).where(
                            StoreItem.institution_id == tenant_id, StoreItem.id.in_(item_ids)
                        )
                    )
                ).scalars().all()
            }
            if len(item_rows) != len(set(item_ids)):
                raise StoresError("ITEM_NOT_FOUND")

            party_type = PARTY_TYPES.get(doc_type)
            party_id = data.get("party_id") or None
            party_name = str(data.get("party_name") or "").strip() or None
            if party_id and party_type == "SUPPLIER":
                supplier = (
                    await session.execute(
                        select(Supplier).where(
                            Supplier.institution_id == tenant_id, Supplier.id == party_id
                        )
                    )
                ).scalar_one_or_none()
                if supplier is None:
                    raise StoresError("SUPPLIER_NOT_FOUND")
                party_name = party_name or supplier.name

            if source_document_id:
                await StoresService._validate_return(session, tenant_id, doc_type, source_document_id, lines)

            totals_qty = Decimal("0")
            totals_amount = Decimal("0")
            parsed: list[dict] = []
            for index, line in enumerate(lines):
                quantity = _dec(line.get("quantity"))
                if quantity <= 0:
                    raise StoresError("INVALID_QUANTITY")
                item = item_rows.get(str(line.get("item_id")))
                rate = _dec(line.get("rate", item.selling_price if item and doc_type in ("SALE", "SALE_RETURN") else 0))
                if rate < 0:
                    raise StoresError("INVALID_RATE")
                discount = _dec(line.get("discount"))
                if line.get("tax") is None and item is not None and _dec(item.gst_rate) > 0:
                    tax = _q2(max(Decimal("0"), quantity * rate - discount) * _dec(item.gst_rate) / Decimal("100"))
                else:
                    tax = _dec(line.get("tax"))
                amount = _q2(quantity * rate - discount + tax)
                if amount < 0:
                    raise StoresError("INVALID_AMOUNT")
                totals_qty += quantity
                totals_amount += amount
                parsed.append({
                    "item_id": line.get("item_id"), "quantity": quantity, "rate": rate,
                    "discount": discount, "tax": tax, "amount": amount,
                    "batch_no": str(line.get("batch_no") or "DEFAULT"),
                    "expiry_date": _date(line["expiry_date"]) if line.get("expiry_date") else None,
                    "remarks": line.get("remarks"), "sort_order": index,
                })

            payment_mode = str(data.get("payment_mode") or "CASH").upper()
            status = "DRAFT" if as_draft else ("PENDING" if doc_type in PENDING_TYPES else "POSTED")
            document_no = await DocumentSeriesService.next_number(
                series_key=f"store_{doc_type.lower()}",
                scope_chain="institution",
                prefix=DOCUMENT_PREFIXES[doc_type],
                session=session,
            )
            document = StoreDocument(
                id=_id(), institution_id=tenant_id,
                campus_id=data.get("campus_id") or None,
                document_type=doc_type, document_no=document_no,
                document_date=doc_date, status=status,
                party_type=party_type, party_id=party_id, party_name=party_name,
                admission_no=data.get("admission_no") or None,
                location_id=location.id, to_location_id=to_location_id or None,
                source_document_id=source_document_id,
                reference_no=data.get("reference_no") or None,
                invoice_no=data.get("invoice_no") or None,
                invoice_date=_date(data["invoice_date"]) if data.get("invoice_date") else None,
                department=data.get("department") or None,
                authorized_by=data.get("authorized_by") or actor_id,
                payment_mode=payment_mode,
                payment_status=str(data.get("payment_status") or ("PENDING" if payment_mode == "CREDIT" else "PAID")).upper(),
                bank_account_id=data.get("bank_account_id") or None,
                adjustment_type=adjustment_type,
                return_reason=data.get("return_reason") or None,
                refund_mode=str(data.get("refund_mode") or "").upper() or None,
                total_quantity=_q4(totals_qty), total_amount=_q2(totals_amount),
                narration=data.get("narration"), idempotency_key=idempotency_key,
                created_by=actor_id, posted_by=actor_id if status == "POSTED" else None,
            )
            session.add(document)
            await session.flush()
            for line in parsed:
                session.add(
                    StoreDocumentItem(
                        id=_id(), institution_id=tenant_id, document_id=document.id,
                        item_id=line["item_id"], batch_no=line["batch_no"],
                        expiry_date=line["expiry_date"], quantity=_q4(line["quantity"]),
                        rate=line["rate"], discount=line["discount"], tax=line["tax"],
                        amount=line["amount"], remarks=line["remarks"],
                        sort_order=line["sort_order"],
                    )
                )
            if status == "POSTED":
                await StoresService._post_document(session, tenant_id, actor_id, document, parsed)
            _audit(
                session, tenant_id, "store_document", document.id,
                "created_draft" if status == "DRAFT" else ("created_pending" if status == "PENDING" else "posted"),
                actor_id,
                after={"document_no": document_no, "document_type": doc_type,
                       "total_amount": _money(totals_amount), "status": status},
            )
            document_id = document.id
            await session.commit()
        return await StoresService.document_detail(tenant_id, document_id)

    @staticmethod
    async def _load_document(session: Any, tenant_id: str, document_id: str) -> Any:
        from app.models import StoreDocument

        return (
            await session.execute(
                select(StoreDocument).where(
                    StoreDocument.institution_id == tenant_id,
                    StoreDocument.id == document_id,
                ).with_for_update()
            )
        ).scalar_one_or_none()

    @staticmethod
    async def _document_lines(session: Any, tenant_id: str, document_id: str) -> list[dict]:
        from app.models import StoreDocumentItem

        return [
            {
                "item_id": row.item_id, "quantity": _dec(row.quantity), "rate": _dec(row.rate),
                "batch_no": row.batch_no, "expiry_date": row.expiry_date,
                "sort_order": row.sort_order, "line_id": row.id,
            }
            for row in (
                await session.execute(
                    select(StoreDocumentItem).where(
                        StoreDocumentItem.institution_id == tenant_id,
                        StoreDocumentItem.document_id == document_id,
                    ).order_by(StoreDocumentItem.sort_order)
                )
            ).scalars().all()
        ]

    @staticmethod
    async def submit_document(tenant_id: str, actor_id: str, document_id: str) -> dict:
        """Submit a draft: pending types await approval, others post now."""
        factory = get_session_factory()
        async with factory() as session:
            document = await StoresService._load_document(session, tenant_id, document_id)
            if document is None:
                raise StoresError("DOCUMENT_NOT_FOUND")
            if document.status != "DRAFT":
                raise StoresError("DOCUMENT_NOT_DRAFT")
            rows = await StoresService._document_lines(session, tenant_id, document.id)
            if document.document_type in PENDING_TYPES:
                document.status = "PENDING"
            else:
                await StoresService._post_document(session, tenant_id, actor_id, document, rows)
                document.status = "POSTED"
                document.posted_by = actor_id
            _audit(session, tenant_id, "store_document", document.id, "submitted", actor_id,
                   before={"status": "DRAFT"}, after={"status": document.status})
            await session.commit()
        return await StoresService.document_detail(tenant_id, document_id)

    @staticmethod
    async def approve_document(tenant_id: str, actor_id: str, document_id: str) -> dict:
        """Approve a pending outward/return: post its stock effect now."""
        factory = get_session_factory()
        async with factory() as session:
            document = await StoresService._load_document(session, tenant_id, document_id)
            if document is None:
                raise StoresError("DOCUMENT_NOT_FOUND")
            if document.status != "PENDING" or document.document_type == "INWARD":
                raise StoresError("DOCUMENT_NOT_PENDING")
            rows = await StoresService._document_lines(session, tenant_id, document.id)
            await StoresService._post_document(session, tenant_id, actor_id, document, rows)
            document.status = "POSTED"
            document.posted_by = actor_id
            _audit(session, tenant_id, "store_document", document.id, "approved", actor_id,
                   before={"status": "PENDING"}, after={"status": "POSTED"})
            await session.commit()
        return await StoresService.document_detail(tenant_id, document_id)

    @staticmethod
    async def confirm_inward(tenant_id: str, actor_id: str, document_id: str,
                             payload: dict | None = None) -> dict:
        """GRN receipt: stock increases by accepted quantity only."""
        from app.models import StoreDocumentItem

        factory = get_session_factory()
        async with factory() as session:
            document = await StoresService._load_document(session, tenant_id, document_id)
            if document is None or document.document_type != "INWARD":
                raise StoresError("DOCUMENT_NOT_FOUND")
            if document.status != "PENDING":
                raise StoresError("INWARD_NOT_PENDING")
            lines = (
                await session.execute(
                    select(StoreDocumentItem).where(
                        StoreDocumentItem.institution_id == tenant_id,
                        StoreDocumentItem.document_id == document.id,
                    ).with_for_update()
                )
            ).scalars().all()
            qc_by_id = {}
            qc_by_item = {}
            for entry in (payload or {}).get("items") or []:
                if entry.get("line_id"):
                    qc_by_id[str(entry["line_id"])] = entry
                if entry.get("item_id"):
                    qc_by_item[str(entry["item_id"])] = entry
            for line in lines:
                entry = qc_by_id.get(line.id) or qc_by_item.get(line.item_id) or {}
                accepted = _dec(entry.get("accepted_qty", line.quantity))
                rejected = _dec(entry.get("rejected_qty", 0))
                damaged = _dec(entry.get("damaged_qty", 0))
                if accepted < 0 or rejected < 0 or damaged < 0:
                    raise StoresError("INVALID_QC_QUANTITY")
                if accepted + rejected + damaged > _dec(line.quantity):
                    raise StoresError("QC_QUANTITY_EXCEEDED")
                line.accepted_qty = _q4(accepted)
                line.rejected_qty = _q4(rejected)
                line.damaged_qty = _q4(damaged)
                if accepted > 0:
                    await StoresService._receive_stock(
                        session, tenant_id, location_id=document.location_id,
                        item_id=line.item_id, quantity=accepted, unit_cost=_dec(line.rate),
                        movement_type="INWARD", reference_type="DOCUMENT",
                        reference_id=document.id, campus_id=document.campus_id,
                        actor_id=actor_id, remarks=document.narration,
                        batch_no=line.batch_no,
                    )
            document.status = "POSTED"
            document.posted_by = actor_id
            _audit(session, tenant_id, "store_document", document.id, "inward_confirmed",
                   actor_id, before={"status": "PENDING"}, after={"status": "POSTED"})
            await session.commit()
        return await StoresService.document_detail(tenant_id, document_id)

    @staticmethod
    async def cancel_document(tenant_id: str, actor_id: str, document_id: str,
                              reason: str | None = None) -> dict:
        from app.models import StoreDocument

        factory = get_session_factory()
        async with factory() as session:
            document = await StoresService._load_document(session, tenant_id, document_id)
            if document is None:
                raise StoresError("DOCUMENT_NOT_FOUND")
            if document.status == "CANCELLED":
                raise StoresError("DOCUMENT_ALREADY_CANCELLED")
            if document.status == "POSTED":
                linked_inward = (
                    await session.execute(
                        select(StoreDocument).where(
                            StoreDocument.institution_id == tenant_id,
                            StoreDocument.source_document_id == document.id,
                            StoreDocument.document_type == "INWARD",
                        ).with_for_update()
                    )
                ).scalars().first()
                if linked_inward is not None:
                    if linked_inward.status == "POSTED":
                        raise StoresError("INWARD_ALREADY_POSTED")
                    linked_inward.status = "CANCELLED"
                    linked_inward.cancelled_by = actor_id
                    linked_inward.cancelled_at = _now()
                    linked_inward.cancellation_reason = reason
                await StoresService._reverse_stock(session, tenant_id, document.id, actor_id, reason)
                if document.voucher_id:
                    from app.modules.accounts.service import AccountsService

                    await AccountsService.reverse_store_voucher(
                        session, tenant_id, actor_id, document.id, reason
                    )
            document.status = "CANCELLED"
            document.cancelled_by = actor_id
            document.cancelled_at = _now()
            document.cancellation_reason = reason
            _audit(session, tenant_id, "store_document", document.id, "cancelled", actor_id,
                   after={"status": "CANCELLED"}, reason=reason)
            await session.commit()
        return {"id": document_id, "status": "CANCELLED"}

    @staticmethod
    async def document_pdf(tenant_id: str, document_id: str) -> bytes:
        from app.modules.stores.exports import export_store_document_pdf

        document = await StoresService.document_detail(tenant_id, document_id)
        institution = await StoresService._institution_row(tenant_id)
        return export_store_document_pdf(document, institution)

    @staticmethod
    async def export_documents(tenant_id: str, filters: dict | None, format: str) -> bytes:
        from app.modules.stores.exports import (
            export_store_documents_excel,
            export_store_documents_pdf,
        )

        export_filters = dict(filters or {})
        export_filters.update({"page": 1, "page_size": 200})
        listing = await StoresService.list_documents(tenant_id, export_filters)
        items = list(listing["items"])
        page = 1
        while len(items) < listing["total"] and len(items) < 20000 and listing["items"]:
            page += 1
            export_filters["page"] = page
            listing = await StoresService.list_documents(tenant_id, export_filters)
            if not listing["items"]:
                break
            items.extend(listing["items"])
        listing["items"] = items
        institution = await StoresService._institution_row(tenant_id)
        listing["institution_name"] = StoresService._institution_name(institution)
        if format == "excel":
            return export_store_documents_excel(listing)
        return export_store_documents_pdf(listing, institution)

    # ── stock views ─────────────────────────────────────────────────────────
    @staticmethod
    async def stock_overview(tenant_id: str, filters: dict | None = None) -> dict:
        from app.models import StockBalance, StockLocation, StoreItem

        filters = filters or {}
        page = max(1, int(filters.get("page") or 1))
        page_size = min(200, max(1, int(filters.get("page_size") or 25)))
        search = (filters.get("search") or "").strip().lower()
        conditions = [StockBalance.institution_id == tenant_id]
        if filters.get("location_id"):
            conditions.append(StockBalance.location_id == filters["location_id"])
        if filters.get("item_id"):
            conditions.append(StockBalance.item_id == filters["item_id"])
        if search:
            conditions.append(
                or_(
                    func.lower(StoreItem.name).like(f"%{search}%"),
                    func.lower(StoreItem.code).like(f"%{search}%"),
                    func.lower(func.coalesce(StoreItem.barcode, "")).like(f"%{search}%"),
                )
            )
        grouped = (
            select(
                StoreItem.id,
                StoreItem.code,
                StoreItem.name,
                StoreItem.reorder_level,
                StockLocation.name,
                func.coalesce(func.sum(StockBalance.quantity), 0).label("quantity"),
                func.coalesce(
                    func.sum(StockBalance.quantity * StockBalance.average_cost), 0
                ).label("value"),
            )
            .join(StoreItem, StoreItem.id == StockBalance.item_id)
            .join(StockLocation, StockLocation.id == StockBalance.location_id)
            .where(StockBalance.institution_id == tenant_id, *conditions)
            .group_by(StoreItem.id, StoreItem.code, StoreItem.name, StoreItem.reorder_level, StockLocation.name)
        )
        factory = get_session_factory()
        async with factory() as session:
            rows = (await session.execute(grouped.order_by(StoreItem.name))).all()
        items = [
            {
                "item_id": item_id, "code": code, "name": name,
                "location": location, "quantity": _money(quantity),
                "value": _money(value), "reorder_level": _money(reorder),
                "status": (
                    "OUT_OF_STOCK" if _dec(quantity) <= 0
                    else ("LOW_STOCK" if _dec(quantity) <= _dec(reorder) else "IN_STOCK")
                ),
            }
            for item_id, code, name, reorder, location, quantity, value in rows
        ]
        if filters.get("low_only"):
            items = [row for row in items if row["status"] == "LOW_STOCK"]
        if filters.get("out_only"):
            items = [row for row in items if row["status"] == "OUT_OF_STOCK"]
        total = len(items)
        total_qty = sum(row["quantity"] for row in items)
        total_value = sum(row["value"] for row in items)
        start = (page - 1) * page_size
        return {
            "items": items[start:start + page_size],
            "total": total,
            "total_quantity": round(total_qty, 4),
            "total_value": round(total_value, 2),
            "page": page,
            "page_size": page_size,
        }

    @staticmethod
    async def stock_movements(tenant_id: str, filters: dict | None = None) -> list[dict]:
        from app.models import StockLedger, StoreItem

        filters = filters or {}
        conditions = [StockLedger.institution_id == tenant_id]
        if filters.get("item_id"):
            conditions.append(StockLedger.item_id == filters["item_id"])
        if filters.get("date_from"):
            conditions.append(func.date(StockLedger.occurred_at) >= _date(filters["date_from"]))
        if filters.get("date_to"):
            conditions.append(func.date(StockLedger.occurred_at) <= _date(filters["date_to"]))
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(StockLedger, StoreItem.name, StoreItem.code)
                    .join(StoreItem, StoreItem.id == StockLedger.item_id)
                    .where(*conditions, StoreItem.institution_id == tenant_id)
                    .order_by(StockLedger.occurred_at.desc())
                    .limit(500)
                )
            ).all()
        return [
            {
                "id": row.id, "item": name, "code": code,
                "movement_type": row.movement_type, "quantity": _money(row.quantity),
                "unit_cost": _money(row.unit_cost), "balance_after": _money(row.balance_after),
                "reference_id": row.reference_id, "occurred_at": row.occurred_at.isoformat(),
                "actor_id": row.actor_id, "remarks": row.remarks,
            }
            for row, name, code in rows
        ]

    # ── dashboard ──────────────────────────────────────────────────────────
    @staticmethod
    async def dashboard(tenant_id: str, filters: dict | None = None) -> dict:
        from app.models import (
            ItemCategory,
            StockBalance,
            StockLedger,
            StoreDocument,
            StoreDocumentItem,
            StoreItem,
            Supplier,
        )

        filters = filters or {}
        today = tenant_today()
        date_to = _date(filters["date_to"]) if filters.get("date_to") else today
        date_from = _date(filters["date_from"]) if filters.get("date_from") else date_to.replace(day=1)
        if date_to < date_from:
            raise StoresError("INVALID_DATE_RANGE")
        span = (date_to - date_from).days + 1
        prev_to = date_from - timedelta(days=1)
        prev_from = prev_to - timedelta(days=span)

        factory = get_session_factory()
        async with factory() as session:
            total_items = (
                await session.execute(
                    select(func.count()).select_from(StoreItem).where(
                        StoreItem.institution_id == tenant_id, StoreItem.is_active.is_(True)
                    )
                )
            ).scalar_one()
            stock_qty, stock_value = (
                await session.execute(
                    select(
                        func.coalesce(func.sum(StockBalance.quantity), 0),
                        func.coalesce(func.sum(StockBalance.quantity * StockBalance.average_cost), 0),
                    ).where(StockBalance.institution_id == tenant_id)
                )
            ).one()
            per_item = (
                select(
                    StoreItem.id,
                    StoreItem.name,
                    StoreItem.reorder_level,
                    func.coalesce(func.sum(StockBalance.quantity), 0).label("quantity"),
                )
                .outerjoin(StockBalance, StockBalance.item_id == StoreItem.id)
                .where(StoreItem.institution_id == tenant_id, StoreItem.is_active.is_(True))
                .group_by(StoreItem.id, StoreItem.name, StoreItem.reorder_level)
                .subquery()
            )
            low_stock = (
                await session.execute(
                    select(func.count()).select_from(per_item).where(
                        per_item.c.quantity > 0, per_item.c.quantity <= per_item.c.reorder_level
                    )
                )
            ).scalar_one()
            out_of_stock = (
                await session.execute(
                    select(func.count()).select_from(per_item).where(per_item.c.quantity <= 0)
                )
            ).scalar_one()
            total_suppliers = (
                await session.execute(
                    select(func.count()).select_from(Supplier).where(
                        Supplier.institution_id == tenant_id, Supplier.is_active.is_(True)
                    )
                )
            ).scalar_one()
            pending_inwards = (
                await session.execute(
                    select(func.count()).select_from(StoreDocument).where(
                        StoreDocument.institution_id == tenant_id,
                        StoreDocument.document_type == "INWARD",
                        StoreDocument.status == "PENDING",
                    )
                )
            ).scalar_one()
            pending_returns = (
                await session.execute(
                    select(StoreDocument.document_type, func.count())
                    .where(
                        StoreDocument.institution_id == tenant_id,
                        StoreDocument.document_type.in_(("PURCHASE_RETURN", "SALE_RETURN")),
                        StoreDocument.status == "PENDING",
                    )
                    .group_by(StoreDocument.document_type)
                )
            ).all()
            pending_by_type = {doc_type: int(count) for doc_type, count in pending_returns}

            async def totals(start: date, end: date) -> dict:
                rows = (
                    await session.execute(
                        select(
                            StoreDocument.document_type,
                            func.count(),
                            func.coalesce(func.sum(StoreDocument.total_amount), 0),
                            func.coalesce(func.sum(StoreDocument.total_quantity), 0),
                        )
                        .where(
                            StoreDocument.institution_id == tenant_id,
                            StoreDocument.status == "POSTED",
                            StoreDocument.document_date >= start,
                            StoreDocument.document_date <= end,
                        )
                        .group_by(StoreDocument.document_type)
                    )
                ).all()
                return {
                    doc_type: {"count": int(c), "amount": _money(a), "quantity": _money(q)}
                    for doc_type, c, a, q in rows
                }

            current = await totals(date_from, date_to)
            previous = await totals(prev_from, prev_to)

            def card(key: str) -> dict:
                now_row = current.get(key, {"count": 0, "amount": 0.0, "quantity": 0.0})
                prev_row = previous.get(key, {"count": 0, "amount": 0.0, "quantity": 0.0})
                delta = now_row["amount"] - prev_row["amount"]
                pct = (delta / prev_row["amount"] * 100) if prev_row["amount"] else None
                return {
                    "count": now_row["count"], "amount": now_row["amount"],
                    "quantity": now_row["quantity"],
                    "previous_amount": prev_row["amount"],
                    "change_percent": round(pct, 1) if pct is not None else None,
                }

            month_expr = func.substr(cast(StoreDocument.document_date, String), 1, 7)
            monthly_rows = (
                await session.execute(
                    select(
                        month_expr,
                        StoreDocument.document_type,
                        func.coalesce(func.sum(StoreDocument.total_amount), 0),
                    )
                    .where(
                        StoreDocument.institution_id == tenant_id,
                        StoreDocument.status == "POSTED",
                    )
                    .group_by(month_expr, StoreDocument.document_type)
                    .order_by(month_expr)
                )
            ).all()
            daily_rows = (
                await session.execute(
                    select(
                        StoreDocument.document_date,
                        func.coalesce(func.sum(StoreDocument.total_amount), 0),
                    )
                    .where(
                        StoreDocument.institution_id == tenant_id,
                        StoreDocument.document_type == "SALE",
                        StoreDocument.status == "POSTED",
                        StoreDocument.document_date >= date_to - timedelta(days=14),
                        StoreDocument.document_date <= date_to,
                    )
                    .group_by(StoreDocument.document_date)
                    .order_by(StoreDocument.document_date)
                )
            ).all()
            category_rows = (
                await session.execute(
                    select(
                        ItemCategory.name,
                        func.coalesce(func.sum(StockBalance.quantity * StockBalance.average_cost), 0),
                    )
                    .select_from(StoreItem)
                    .outerjoin(ItemCategory, ItemCategory.id == StoreItem.category_id)
                    .join(StockBalance, StockBalance.item_id == StoreItem.id)
                    .where(StoreItem.institution_id == tenant_id)
                    .group_by(ItemCategory.name)
                )
            ).all()
            top_selling = (
                await session.execute(
                    select(
                        StoreItem.name,
                        func.coalesce(func.sum(StoreDocumentItem.quantity), 0),
                        func.coalesce(func.sum(StoreDocumentItem.amount), 0),
                    )
                    .join(StoreDocument, StoreDocument.id == StoreDocumentItem.document_id)
                    .join(StoreItem, StoreItem.id == StoreDocumentItem.item_id)
                    .where(
                        StoreDocument.institution_id == tenant_id,
                        StoreDocument.document_type == "SALE",
                        StoreDocument.status == "POSTED",
                        StoreDocument.document_date >= date_from,
                        StoreDocument.document_date <= date_to,
                        StoreDocumentItem.institution_id == tenant_id,
                        StoreItem.institution_id == tenant_id,
                    )
                    .group_by(StoreItem.name)
                    .order_by(func.sum(StoreDocumentItem.quantity).desc())
                    .limit(10)
                )
            ).all()
            branch_stock = (
                await session.execute(
                    select(
                        StockLedger.campus_id,
                        func.coalesce(func.sum(StockLedger.quantity), 0),
                        func.coalesce(func.sum(StockLedger.quantity * StockLedger.unit_cost), 0),
                    )
                    .where(StockLedger.institution_id == tenant_id)
                    .group_by(StockLedger.campus_id)
                    .order_by(StockLedger.campus_id)
                )
            ).all()
            low_rows = (
                await session.execute(
                    select(StoreItem.name, per_item.c.quantity, per_item.c.reorder_level)
                    .join(per_item, per_item.c.id == StoreItem.id)
                    .where(
                        StoreItem.institution_id == tenant_id,
                        per_item.c.quantity <= per_item.c.reorder_level,
                    )
                    .order_by((per_item.c.reorder_level - per_item.c.quantity).desc())
                    .limit(20)
                )
            ).all()
            from app.models import StockLocation
            from app.models import StoreDocumentItem as _Lines

            recent_rows = (
                await session.execute(
                    select(StoreDocument, StockLocation.name)
                    .outerjoin(StockLocation, StockLocation.id == StoreDocument.location_id)
                    .where(StoreDocument.institution_id == tenant_id)
                    .order_by(StoreDocument.created_at.desc())
                    .limit(10)
                )
            ).all()
            recent_lines = await StoresService._lines_for(
                session, tenant_id, [row.id for row, _ in recent_rows]
            )

        monthly: dict[str, dict[str, float]] = {}
        for month, doc_type, amount in monthly_rows:
            monthly.setdefault(month, {"PURCHASE": 0.0, "SALE": 0.0})
            if doc_type in ("PURCHASE", "SALE"):
                monthly[month][doc_type] = _money(amount)
        months = list(monthly.items())[-12:]
        stock_value_trend = []
        cumulative = 0.0
        for month, values in months:
            cumulative = round(cumulative + values["PURCHASE"] - values["SALE"], 2)
            stock_value_trend.append({"month": month, "value": cumulative})

        return {
            "range": {"date_from": date_from.isoformat(), "date_to": date_to.isoformat()},
            "cards": {
                "total_items": int(total_items),
                "total_stock_quantity": _money(stock_qty),
                "total_stock_value": _money(stock_value),
                "total_purchases": card("PURCHASE"),
                "total_sales": card("SALE"),
                "total_outward_items": card("OUTWARD"),
                "low_stock_items": int(low_stock),
                "out_of_stock_items": int(out_of_stock),
                "total_suppliers": int(total_suppliers),
                "pending_inwards": int(pending_inwards),
                "pending_purchase_returns": pending_by_type.get("PURCHASE_RETURN", 0),
                "pending_sale_returns": pending_by_type.get("SALE_RETURN", 0),
            },
            "charts": {
                "monthly_purchase_sales": [
                    {"month": month, "purchase": values["PURCHASE"], "sale": values["SALE"]}
                    for month, values in months
                ],
                "stock_availability": [
                    {"name": "In stock", "value": max(0, int(total_items) - int(low_stock) - int(out_of_stock))},
                    {"name": "Low stock", "value": int(low_stock)},
                    {"name": "Out of stock", "value": int(out_of_stock)},
                ],
                "category_stock": [
                    {"name": name or "Uncategorised", "value": _money(value)}
                    for name, value in category_rows
                ],
                "daily_collection": [
                    {"date": day.isoformat(), "amount": _money(amount)}
                    for day, amount in daily_rows
                ],
                "purchase_vs_sale": [
                    {"month": month, "purchase": values["PURCHASE"], "sale": values["SALE"]}
                    for month, values in months
                ],
                "stock_value": stock_value_trend,
                "low_stock_analysis": [
                    {
                        "name": name,
                        "quantity": _money(qty),
                        "reorder_level": _money(reorder),
                        "shortfall": _money(_dec(reorder) - _dec(qty)),
                    }
                    for name, qty, reorder in low_rows
                ],
                "top_selling_items": [
                    {"name": name, "quantity": _money(qty), "amount": _money(amount)}
                    for name, qty, amount in top_selling
                ],
                "branch_stock_summary": [
                    {"branch": campus or "Main Branch", "quantity": _money(qty), "value": _money(value)}
                    for campus, qty, value in branch_stock
                ],
            },
            "recent_transactions": [
                StoresService._document_row(row, location_name, recent_lines.get(row.id, []))
                for row, location_name in recent_rows
            ],
        }

    # ── reports ────────────────────────────────────────────────────────────
    REPORT_TITLES = {
        "store_collection_daily": "Store Collection Daily",
        "store_collection_between_dates": "Store Collection Between Dates",
        "store_collected_not_collected": "Store Collected / Not Collected Students",
        "stock_report": "Stock Report",
        "purchase_report": "Purchase Report",
        "outward_report": "Outward Report",
        "inward_report": "Inward Report",
        "branch_wise_collection": "Branch Wise Store Collection",
        "branch_collection_date_wise": "Branch Store Collection Date Wise",
    }

    @staticmethod
    async def report(tenant_id: str, report: str, filters: dict | None = None) -> dict:
        from app.models import (
            StockBalance,
            StockLedger,
            StoreDocument,
            StoreDocumentItem,
            StoreItem,
        )

        if report not in StoresService.REPORT_TITLES:
            raise StoresError("UNKNOWN_REPORT")
        filters = filters or {}
        today = tenant_today()
        date_to = _date(filters["date_to"]) if filters.get("date_to") else today
        date_from = _date(filters["date_from"]) if filters.get("date_from") else date_to.replace(day=1)
        if date_to < date_from:
            raise StoresError("INVALID_DATE_RANGE")
        conditions = [StoreDocument.institution_id == tenant_id]
        if filters.get("branch") and filters["branch"] != "all":
            if filters["branch"] == "current":
                conditions.append(StoreDocument.campus_id.is_(None))
            else:
                conditions.append(StoreDocument.campus_id == filters["branch"])
        if filters.get("item_id"):
            conditions.append(
                StoreDocument.id.in_(
                    select(StoreDocumentItem.document_id).where(
                        StoreDocumentItem.institution_id == tenant_id,
                        StoreDocumentItem.item_id == filters["item_id"],
                    )
                )
            )
        search = (filters.get("search") or "").strip().lower()
        if search:
            conditions.append(
                or_(
                    func.lower(StoreDocument.document_no).like(f"%{search}%"),
                    func.lower(func.coalesce(StoreDocument.party_name, "")).like(f"%{search}%"),
                )
            )

        factory = get_session_factory()
        async with factory() as session:
            rows: list[dict] = []
            summary: dict = {}
            columns: list[str] = []

            def scoped(doc_type: str, extra: list[Any] | None = None) -> list[Any]:
                return [
                    *conditions[1:],
                    StoreDocument.document_type == doc_type,
                    StoreDocument.status == "POSTED",
                    StoreDocument.document_date >= date_from,
                    StoreDocument.document_date <= date_to,
                    *(extra or []),
                ]

            if report in ("store_collection_daily", "store_collection_between_dates", "branch_wise_collection", "branch_collection_date_wise"):
                sale_conditions = scoped("SALE")
                if report == "store_collection_daily":
                    columns = ["date", "transactions", "amount"]
                    for day, count, amount in (
                        await session.execute(
                            select(StoreDocument.document_date, func.count(), func.coalesce(func.sum(StoreDocument.total_amount), 0))
                            .where(StoreDocument.institution_id == tenant_id, *sale_conditions)
                            .group_by(StoreDocument.document_date)
                            .order_by(StoreDocument.document_date)
                        )
                    ).all():
                        rows.append({"date": day.isoformat(), "transactions": int(count), "amount": _money(amount)})
                elif report == "store_collection_between_dates":
                    columns = ["document_no", "date", "party", "admission_no", "receipt_no", "payment_mode", "amount"]
                    for row in (
                        await session.execute(
                            select(StoreDocument)
                            .where(StoreDocument.institution_id == tenant_id, *sale_conditions)
                            .order_by(StoreDocument.document_date, StoreDocument.document_no)
                        )
                    ).scalars().all():
                        rows.append({
                            "id": row.id, "document_no": row.document_no,
                            "date": row.document_date.isoformat(),
                            "party": row.party_name or "Walk-in",
                            "admission_no": row.admission_no,
                            "receipt_no": row.reference_no,
                            "payment_mode": row.payment_mode,
                            "amount": _money(row.total_amount),
                        })
                elif report == "branch_wise_collection":
                    columns = ["branch", "transactions", "total_sales", "total_collection", "pending_collection"]
                    pending_conditions = scoped("SALE", [StoreDocument.payment_mode == "CREDIT"])
                    branch_rows = (
                        await session.execute(
                            select(StoreDocument.campus_id, func.count(), func.coalesce(func.sum(StoreDocument.total_amount), 0))
                            .where(StoreDocument.institution_id == tenant_id, *sale_conditions)
                            .group_by(StoreDocument.campus_id)
                            .order_by(StoreDocument.campus_id)
                        )
                    ).all()
                    pending_map = {
                        campus or "": _money(amount)
                        for campus, amount in (
                            await session.execute(
                                select(StoreDocument.campus_id, func.coalesce(func.sum(StoreDocument.total_amount), 0))
                                .where(StoreDocument.institution_id == tenant_id, *pending_conditions)
                                .group_by(StoreDocument.campus_id)
                            )
                        ).all()
                    }
                    for campus, count, amount in branch_rows:
                        pending_amt = pending_map.get(campus or "", 0.0)
                        rows.append({
                            "branch": campus or "Main Branch", "transactions": int(count),
                            "total_sales": _money(amount),
                            "total_collection": round(_money(amount) - pending_amt, 2),
                            "pending_collection": pending_amt,
                        })
                else:
                    columns = ["branch", "date", "transactions", "total_collection", "payment_mode", "outstanding_amount"]
                    for campus, day, mode, count, amount in (
                        await session.execute(
                            select(StoreDocument.campus_id, StoreDocument.document_date, StoreDocument.payment_mode, func.count(), func.coalesce(func.sum(StoreDocument.total_amount), 0))
                            .where(StoreDocument.institution_id == tenant_id, *sale_conditions)
                            .group_by(StoreDocument.campus_id, StoreDocument.document_date, StoreDocument.payment_mode)
                            .order_by(StoreDocument.campus_id, StoreDocument.document_date)
                        )
                    ).all():
                        rows.append({
                            "branch": campus or "Main Branch", "date": day.isoformat(),
                            "transactions": int(count), "total_collection": _money(amount),
                            "payment_mode": mode,
                            "outstanding_amount": _money(amount) if mode == "CREDIT" else 0.0,
                        })
                summary = {"total_amount": round(sum(r.get("total_collection", r.get("amount", 0)) for r in rows), 2), "rows": len(rows)}

            elif report == "store_collected_not_collected":
                columns = ["student", "admission_no", "class", "section", "item", "document_no", "date", "amount", "collection_status", "pending_amount"]
                from app.models import Admission

                sale_rows = (
                    await session.execute(
                        select(StoreDocument)
                        .where(StoreDocument.institution_id == tenant_id, *scoped("SALE"))
                        .order_by(StoreDocument.document_date, StoreDocument.document_no)
                    )
                ).scalars().all()
                admissions = (
                    await session.execute(
                        select(Admission).where(
                            Admission.institution_id == tenant_id,
                            Admission.admission_no.is_not(None),
                        )
                    )
                ).scalars().all()
                by_student = {
                    adm.student_id: adm for adm in admissions if adm.student_id and adm.admission_no
                }
                by_name = {
                    (adm.student_name or "").strip().lower(): adm
                    for adm in admissions if adm.admission_no
                }
                lines = await StoresService._lines_for(
                    session, tenant_id, [row.id for row in sale_rows]
                )
                for row in sale_rows:
                    adm = by_student.get(row.party_id or "") or by_name.get(
                        (row.party_name or "").strip().lower()
                    )
                    collected = row.payment_status != "PENDING" and (
                        row.fee_receipt_id is not None or row.payment_mode != "CREDIT"
                    )
                    item_names = ", ".join(
                        line["item_name"] for line in lines.get(row.id, [])
                    ) or "N/A"
                    rows.append({
                        "student": row.party_name or "Walk-in",
                        "admission_no": adm.admission_no if adm else row.admission_no,
                        "class": getattr(adm, "class_name", None) if adm else None,
                        "section": getattr(adm, "section_name", None) if adm else None,
                        "item": item_names,
                        "document_no": row.document_no,
                        "date": row.document_date.isoformat(),
                        "amount": _money(row.total_amount),
                        "collection_status": "Collected" if collected else "Not Collected",
                        "pending_amount": 0.0 if collected else _money(row.total_amount),
                    })
                summary = {
                    "collected": round(sum(r["amount"] for r in rows if r["collection_status"] == "Collected"), 2),
                    "not_collected": round(sum(r["pending_amount"] for r in rows), 2),
                }

            elif report == "stock_report":
                columns = ["code", "item", "category", "opening_stock", "purchased_quantity", "sold_quantity",
                           "outward_quantity", "returned_quantity", "adjusted_quantity", "available_stock", "stock_value"]
                from app.models import ItemCategory

                balances = {
                    row[0]: _money(row[1])
                    for row in (
                        await session.execute(
                            select(StockBalance.item_id, func.coalesce(func.sum(StockBalance.quantity), 0))
                            .where(StockBalance.institution_id == tenant_id)
                            .group_by(StockBalance.item_id)
                        )
                    ).all()
                }
                values = {
                    row[0]: _money(row[1])
                    for row in (
                        await session.execute(
                            select(
                                StockBalance.item_id,
                                func.coalesce(func.sum(StockBalance.quantity * StockBalance.average_cost), 0),
                            )
                            .where(StockBalance.institution_id == tenant_id)
                            .group_by(StockBalance.item_id)
                        )
                    ).all()
                }
                movements = (
                    await session.execute(
                        select(StockLedger.item_id, StockLedger.movement_type, func.coalesce(func.sum(StockLedger.quantity), 0))
                        .where(
                            StockLedger.institution_id == tenant_id,
                            func.date(StockLedger.occurred_at) >= date_from,
                            func.date(StockLedger.occurred_at) <= date_to,
                        )
                        .group_by(StockLedger.item_id, StockLedger.movement_type)
                    )
                ).all()
                buckets: dict[str, dict[str, float]] = {}
                for item_id, movement, qty in movements:
                    entry = buckets.setdefault(item_id, {})
                    entry[movement] = _money(qty)
                items = (
                    await session.execute(
                        select(StoreItem, ItemCategory.name)
                        .outerjoin(ItemCategory, ItemCategory.id == StoreItem.category_id)
                        .where(StoreItem.institution_id == tenant_id)
                        .order_by(StoreItem.name)
                    )
                ).all()
                for item, category in items:
                    moved = buckets.get(item.id, {})
                    purchased = moved.get("PURCHASE", 0.0) + moved.get("OPENING", 0.0) + moved.get("INWARD", 0.0)
                    sold = -moved.get("SALE", 0.0)
                    outward = -moved.get("OUTWARD", 0.0)
                    returned = moved.get("SALE_RETURN", 0.0) - moved.get("PURCHASE_RETURN", 0.0)
                    adjusted = moved.get("ADJUSTMENT", 0.0)
                    available = balances.get(item.id, 0.0)
                    net = purchased - sold - outward + returned + adjusted
                    rows.append({
                        "code": item.code, "item": item.name, "category": category or "Uncategorised",
                        "opening_stock": round(available - net, 4),
                        "purchased_quantity": round(purchased, 4),
                        "sold_quantity": round(sold, 4),
                        "outward_quantity": round(outward, 4),
                        "returned_quantity": round(returned, 4),
                        "adjusted_quantity": round(adjusted, 4),
                        "available_stock": round(available, 4),
                        "stock_value": round(values.get(item.id, 0.0), 2),
                    })
                summary = {
                    "total_quantity": round(sum(r["available_stock"] for r in rows), 4),
                    "total_value": round(sum(r["stock_value"] for r in rows), 2),
                }

            elif report == "purchase_report":
                columns = ["document_no", "date", "supplier", "item", "quantity", "rate", "tax", "amount"]
                purchase_rows = (
                    await session.execute(
                        select(StoreDocument)
                        .where(StoreDocument.institution_id == tenant_id, *scoped("PURCHASE"))
                        .order_by(StoreDocument.document_date, StoreDocument.document_no)
                    )
                ).scalars().all()
                lines = await StoresService._lines_for(session, tenant_id, [r.id for r in purchase_rows])
                for row in purchase_rows:
                    for line in lines.get(row.id, []):
                        rows.append({
                            "document_no": row.document_no, "date": row.document_date.isoformat(),
                            "supplier": row.party_name or "N/A", "item": line["item_name"],
                            "quantity": line["quantity"], "rate": line["rate"],
                            "tax": line["tax"], "amount": line["amount"],
                        })
                summary = {"count": len(purchase_rows), "rows": len(rows), "total_amount": round(sum(r["amount"] for r in rows), 2)}

            elif report == "outward_report":
                columns = ["document_no", "date", "issued_to", "department", "item", "quantity", "purpose", "status"]
                outward_rows = (
                    await session.execute(
                        select(StoreDocument)
                        .where(
                            StoreDocument.institution_id == tenant_id,
                            *conditions[1:],
                            StoreDocument.document_type == "OUTWARD",
                            StoreDocument.document_date >= date_from,
                            StoreDocument.document_date <= date_to,
                        )
                        .order_by(StoreDocument.document_date, StoreDocument.document_no)
                    )
                ).scalars().all()
                lines = await StoresService._lines_for(session, tenant_id, [r.id for r in outward_rows])
                for row in outward_rows:
                    for line in lines.get(row.id, []):
                        rows.append({
                            "document_no": row.document_no, "date": row.document_date.isoformat(),
                            "issued_to": row.party_name or "N/A", "department": row.department or "N/A",
                            "item": line["item_name"], "quantity": line["quantity"],
                            "purpose": row.narration or "N/A", "status": row.status,
                        })
                summary = {"rows": len(rows), "total_quantity": round(sum(r["quantity"] for r in rows), 4)}

            elif report == "inward_report":
                columns = ["document_no", "date", "supplier", "item", "received_quantity", "accepted_quantity", "rejected_quantity", "damaged_quantity"]
                inward_rows = (
                    await session.execute(
                        select(StoreDocument)
                        .where(
                            StoreDocument.institution_id == tenant_id,
                            *conditions[1:],
                            StoreDocument.document_type == "INWARD",
                            StoreDocument.document_date >= date_from,
                            StoreDocument.document_date <= date_to,
                        )
                        .order_by(StoreDocument.document_date, StoreDocument.document_no)
                    )
                ).scalars().all()
                lines = await StoresService._lines_for(session, tenant_id, [r.id for r in inward_rows])
                for row in inward_rows:
                    for line in lines.get(row.id, []):
                        rows.append({
                            "document_no": row.document_no, "date": row.document_date.isoformat(),
                            "supplier": row.party_name or "N/A", "item": line["item_name"],
                            "received_quantity": line["quantity"],
                            "accepted_quantity": line["accepted_qty"] or (line["quantity"] if row.status == "POSTED" else 0),
                            "rejected_quantity": line["rejected_qty"],
                            "damaged_quantity": line["damaged_qty"],
                        })
                summary = {
                    "rows": len(rows),
                    "received_quantity": round(sum(r["received_quantity"] for r in rows), 4),
                    "accepted_quantity": round(sum(r["accepted_quantity"] for r in rows), 4),
                }

            institution = await StoresService._institution_row(tenant_id)
        return {
            "report": report,
            "title": StoresService.REPORT_TITLES[report],
            "institution_name": StoresService._institution_name(institution),
            "filters": {
                "date_from": date_from.isoformat(),
                "date_to": date_to.isoformat(),
                "branch": filters.get("branch") or "all",
                "item_id": filters.get("item_id"),
                "search": filters.get("search"),
            },
            "columns": columns,
            "rows": rows,
            "summary": summary,
            "generated_at": _now().isoformat(),
        }

    @staticmethod
    async def export_report(tenant_id: str, report: str, filters: dict | None,
                            format: str) -> bytes:
        from app.modules.stores.exports import export_store_report_excel, export_store_report_pdf

        data = await StoresService.report(tenant_id, report, filters)
        if format == "excel":
            return export_store_report_excel(data)
        institution = await StoresService._institution_row(tenant_id)
        return export_store_report_pdf(data, institution)
