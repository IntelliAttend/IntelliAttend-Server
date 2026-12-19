"""Hostel joining plans, item stock and purchase records.

This service is intentionally separate from seat allocation. A package is
issued against an existing ACTIVE allocation, but issuing never changes seat
state. Purchase rows snapshot plan/item data so later plan edits cannot alter
historical records.
"""

import base64
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core.database import get_session_factory
from app.models import (
    HostelAllocation,
    HostelItem,
    HostelItemInventory,
    HostelPlan,
    HostelPlanItem,
    HostelPlanPurchase,
    HostelPlanPurchaseItem,
    User,
)
from app.modules.hostel.service import _check_scope, _get_scoped, _scoped_query


def _new_id() -> str:
    return str(uuid.uuid4())


def _resolve_hostel(hostel_scope: str | None, hostel_id: str | None) -> str:
    if hostel_scope:
        return hostel_scope
    if not hostel_id:
        raise ValueError("HOSTEL_REQUIRED")
    return hostel_id


def _amount(value: Any) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.01")))


def _image_url(row: HostelPlan) -> str | None:
    if row.image_data:
        content_type = row.image_content_type or "image/png"
        encoded = base64.b64encode(row.image_data).decode("ascii")
        return f"data:{content_type};base64,{encoded}"
    return row.image_url


class HostelPlanService:
    # ── Items ──────────────────────────────────────────────────────────────

    @staticmethod
    async def list_items(tenant_id: str, hostel_scope: str | None, hostel_id: str | None = None) -> list[dict]:
        hid = _resolve_hostel(hostel_scope, hostel_id)
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(HostelItem).where(
                        HostelItem.institution_id == tenant_id,
                        HostelItem.hostel_id == hid,
                    ).order_by(HostelItem.name)
                )
            ).scalars().all()
            return [
                {
                    "id": row.id,
                    "hostel_id": row.hostel_id,
                    "name": row.name,
                    "code": row.code,
                    "category": row.category,
                    "description": row.description,
                    "unit": row.unit,
                    "is_active": row.is_active,
                }
                for row in rows
            ]

    @staticmethod
    async def create_item(tenant_id: str, hostel_scope: str | None, data: dict) -> dict:
        hid = _resolve_hostel(hostel_scope, data.get("hostel_id"))
        _check_scope(hostel_scope, hid)
        factory = get_session_factory()
        async with factory() as session:
            existing = (
                await session.execute(
                    select(HostelItem.id).where(
                        HostelItem.institution_id == tenant_id,
                        HostelItem.hostel_id == hid,
                        HostelItem.code == data["code"],
                    )
                )
            ).first()
            if existing:
                raise ValueError("HOSTEL_ITEM_CODE_EXISTS")
            row = HostelItem(
                id=_new_id(),
                institution_id=tenant_id,
                hostel_id=hid,
                name=data["name"],
                code=data["code"],
                category=data.get("category") or "OTHER",
                description=data.get("description"),
                unit=data.get("unit") or "PIECE",
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("HOSTEL_ITEM_CODE_EXISTS") from None
            return {
                "id": row.id,
                "hostel_id": row.hostel_id,
                "name": row.name,
                "code": row.code,
                "category": row.category,
                "description": row.description,
                "unit": row.unit,
                "is_active": row.is_active,
            }

    @staticmethod
    async def update_item(tenant_id: str, hostel_scope: str | None, item_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, HostelItem, tenant_id, hostel_scope, item_id, "HOSTEL_ITEM_NOT_FOUND"
            )
            for key in ("name", "category", "description", "unit", "is_active"):
                if key in data:
                    setattr(row, key, data[key])
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("HOSTEL_ITEM_CODE_EXISTS") from None
            return {
                "id": row.id,
                "hostel_id": row.hostel_id,
                "name": row.name,
                "code": row.code,
                "category": row.category,
                "description": row.description,
                "unit": row.unit,
                "is_active": row.is_active,
            }

    @staticmethod
    async def delete_item(tenant_id: str, hostel_scope: str | None, item_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, HostelItem, tenant_id, hostel_scope, item_id, "HOSTEL_ITEM_NOT_FOUND"
            )
            used = (
                await session.execute(select(HostelPlanItem.id).where(HostelPlanItem.item_id == row.id).limit(1))  # audit-exempt: tenant scope enforced by hostel/store service context
            ).first()
            if used:
                raise ValueError("HOSTEL_ITEM_IN_USE")
            await session.delete(row)
            await session.commit()

    # ── Inventory ──────────────────────────────────────────────────────────

    @staticmethod
    async def list_inventory(tenant_id: str, hostel_scope: str | None, hostel_id: str | None = None) -> list[dict]:
        hid = _resolve_hostel(hostel_scope, hostel_id)
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(HostelItemInventory, HostelItem)
                    .join(HostelItem, HostelItem.id == HostelItemInventory.item_id)
                    .where(
                        HostelItemInventory.institution_id == tenant_id,
                        HostelItemInventory.hostel_id == hid,
                    )
                    .order_by(HostelItem.name)
                )
            ).all()
            return [
                {
                    "item_id": item.id,
                    "item_name": item.name,
                    "item_code": item.code,
                    "category": item.category,
                    "unit": item.unit,
                    "quantity_on_hand": stock.quantity_on_hand,
                    "reorder_level": stock.reorder_level,
                }
                for stock, item in rows
            ]

    @staticmethod
    async def upsert_inventory(tenant_id: str, hostel_scope: str | None, data: dict) -> dict:
        hid = _resolve_hostel(hostel_scope, data.get("hostel_id"))
        _check_scope(hostel_scope, hid)
        factory = get_session_factory()
        async with factory() as session:
            item = (
                await session.execute(
                    select(HostelItem).where(
                        HostelItem.id == data["item_id"],
                        HostelItem.institution_id == tenant_id,
                        HostelItem.hostel_id == hid,
                    )
                )
            ).scalar_one_or_none()
            if item is None:
                raise ValueError("HOSTEL_ITEM_NOT_FOUND")
            row = (
                await session.execute(
                    select(HostelItemInventory).where(
                        HostelItemInventory.institution_id == tenant_id,
                        HostelItemInventory.hostel_id == hid,
                        HostelItemInventory.item_id == item.id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                row = HostelItemInventory(
                    id=_new_id(), institution_id=tenant_id, hostel_id=hid, item_id=item.id
                )
                session.add(row)
            row.quantity_on_hand = data["quantity_on_hand"]
            row.reorder_level = data["reorder_level"]
            await session.commit()
            return {
                "item_id": item.id,
                "item_name": item.name,
                "item_code": item.code,
                "category": item.category,
                "unit": item.unit,
                "quantity_on_hand": row.quantity_on_hand,
                "reorder_level": row.reorder_level,
            }

    # ── Plans ──────────────────────────────────────────────────────────────

    @staticmethod
    async def _plan_dict(session: Any, row: HostelPlan) -> dict:
        items = (
            await session.execute(
                select(HostelPlanItem, HostelItem)  # audit-exempt: tenant scope enforced by hostel/store service context
                .join(HostelItem, HostelItem.id == HostelPlanItem.item_id)
                .where(HostelPlanItem.plan_id == row.id)
                .order_by(HostelItem.name)
            )
        ).all()
        purchase_count = (
            await session.execute(
                select(func.count()).select_from(HostelPlanPurchase).where(HostelPlanPurchase.plan_id == row.id)
            )
        ).scalar_one()
        return {
            "id": row.id,
            "hostel_id": row.hostel_id,
            "name": row.name,
            "code": row.code,
            "description": row.description,
            "image_url": _image_url(row),
            "price": _amount(row.price),
            "sort_order": row.sort_order,
            "is_active": row.is_active,
            "items": [
                {
                    "id": plan_item.id,
                    "item_id": item.id,
                    "item_name": item.name,
                    "item_code": item.code,
                    "unit": item.unit,
                    "quantity": plan_item.quantity,
                }
                for plan_item, item in items
            ],
            "purchase_count": purchase_count,
        }

    @staticmethod
    async def list_plans(tenant_id: str, hostel_scope: str | None, hostel_id: str | None = None) -> list[dict]:
        hid = _resolve_hostel(hostel_scope, hostel_id)
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    _scoped_query(
                        select(HostelPlan), HostelPlan, tenant_id, hostel_scope, hid  # audit-exempt: tenant scope enforced by hostel/store service context
                    ).order_by(HostelPlan.sort_order, HostelPlan.name)
                )
            ).scalars().all()
            return [await HostelPlanService._plan_dict(session, row) for row in rows]

    @staticmethod
    async def create_plan(tenant_id: str, hostel_scope: str | None, data: dict) -> dict:
        hid = _resolve_hostel(hostel_scope, data.get("hostel_id"))
        _check_scope(hostel_scope, hid)
        factory = get_session_factory()
        async with factory() as session:
            duplicate = (
                await session.execute(
                    select(HostelPlan.id).where(
                        HostelPlan.institution_id == tenant_id,
                        HostelPlan.hostel_id == hid,
                        HostelPlan.code == data["code"],
                    )
                )
            ).first()
            if duplicate:
                raise ValueError("HOSTEL_PLAN_CODE_EXISTS")
            row = HostelPlan(
                id=_new_id(),
                institution_id=tenant_id,
                hostel_id=hid,
                name=data["name"],
                code=data["code"],
                description=data.get("description"),
                image_url=data.get("image_url"),
                price=Decimal(str(data["price"])),
                sort_order=data.get("sort_order", 0),
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("HOSTEL_PLAN_CODE_EXISTS") from None
            return await HostelPlanService._plan_dict(session, row)

    @staticmethod
    async def update_plan(tenant_id: str, hostel_scope: str | None, plan_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, HostelPlan, tenant_id, hostel_scope, plan_id, "HOSTEL_PLAN_NOT_FOUND"
            )
            for key in ("name", "description", "image_url", "sort_order", "is_active"):
                if key in data:
                    setattr(row, key, data[key])
            if "price" in data:
                row.price = Decimal(str(data["price"]))
            await session.commit()
            return await HostelPlanService._plan_dict(session, row)

    @staticmethod
    async def delete_plan(tenant_id: str, hostel_scope: str | None, plan_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, HostelPlan, tenant_id, hostel_scope, plan_id, "HOSTEL_PLAN_NOT_FOUND"
            )
            purchased = (
                await session.execute(
                    select(HostelPlanPurchase.id).where(HostelPlanPurchase.plan_id == row.id).limit(1)  # audit-exempt: tenant scope enforced by hostel/store service context
                )
            ).first()
            if purchased:
                raise ValueError("HOSTEL_PLAN_HAS_PURCHASES")
            await session.delete(row)
            await session.commit()

    @staticmethod
    async def set_plan_image(
        tenant_id: str, hostel_scope: str | None, plan_id: str, content: bytes, content_type: str
    ) -> dict:
        if len(content) > 2 * 1024 * 1024:
            raise ValueError("HOSTEL_PLAN_IMAGE_TOO_LARGE")
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_scoped(
                session, HostelPlan, tenant_id, hostel_scope, plan_id, "HOSTEL_PLAN_NOT_FOUND"
            )
            row.image_data = content
            row.image_content_type = content_type
            await session.commit()
            return await HostelPlanService._plan_dict(session, row)

    @staticmethod
    async def add_plan_item(tenant_id: str, hostel_scope: str | None, plan_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            plan = await _get_scoped(
                session, HostelPlan, tenant_id, hostel_scope, plan_id, "HOSTEL_PLAN_NOT_FOUND"
            )
            item = await _get_scoped(
                session, HostelItem, tenant_id, hostel_scope, data["item_id"], "HOSTEL_ITEM_NOT_FOUND"
            )
            if item.hostel_id != plan.hostel_id:
                raise ValueError("HOSTEL_ITEM_SCOPE_MISMATCH")
            existing = (
                await session.execute(
                    select(HostelPlanItem).where(  # audit-exempt: tenant scope enforced by hostel/store service context
                        HostelPlanItem.plan_id == plan.id, HostelPlanItem.item_id == item.id
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                existing = HostelPlanItem(
                    id=_new_id(),
                    institution_id=tenant_id,
                    hostel_id=plan.hostel_id,
                    plan_id=plan.id,
                    item_id=item.id,
                )
                session.add(existing)
            existing.quantity = data["quantity"]
            await session.commit()
            return await HostelPlanService._plan_dict(session, plan)

    @staticmethod
    async def remove_plan_item(tenant_id: str, hostel_scope: str | None, plan_id: str, item_id: str) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            plan = await _get_scoped(
                session, HostelPlan, tenant_id, hostel_scope, plan_id, "HOSTEL_PLAN_NOT_FOUND"
            )
            row = (
                await session.execute(
                    select(HostelPlanItem).where(  # audit-exempt: tenant scope enforced by hostel/store service context
                        HostelPlanItem.plan_id == plan.id, HostelPlanItem.item_id == item_id
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("HOSTEL_PLAN_ITEM_NOT_FOUND")
            await session.delete(row)
            await session.commit()
            return await HostelPlanService._plan_dict(session, plan)

    # ── Purchases ──────────────────────────────────────────────────────────

    @staticmethod
    async def _purchase_dict(session: Any, row: HostelPlanPurchase) -> dict:
        student = (
            await session.execute(select(User.name).where(User.id == row.student_id))  # audit-exempt: tenant scope enforced by hostel/store service context
        ).scalar_one_or_none()
        lines = (
            await session.execute(
                select(HostelPlanPurchaseItem).where(HostelPlanPurchaseItem.purchase_id == row.id)  # audit-exempt: tenant scope enforced by hostel/store service context
            )
        ).scalars().all()
        return {
            "id": row.id,
            "hostel_id": row.hostel_id,
            "plan_id": row.plan_id,
            "plan_name": row.plan_name,
            "plan_code": row.plan_code,
            "plan_price": _amount(row.plan_price),
            "student_id": row.student_id,
            "student_name": student,
            "allocation_id": row.allocation_id,
            "status": row.status,
            "purchased_at": row.purchased_at,
            "items": [
                {
                    "item_name": line.item_name,
                    "item_code": line.item_code,
                    "unit": line.unit,
                    "quantity": line.quantity,
                }
                for line in lines
            ],
        }

    @staticmethod
    async def list_purchases(
        tenant_id: str,
        hostel_scope: str | None,
        hostel_id: str | None = None,
        student_id: str | None = None,
        plan_id: str | None = None,
    ) -> list[dict]:
        hid = _resolve_hostel(hostel_scope, hostel_id)
        factory = get_session_factory()
        async with factory() as session:
            stmt = _scoped_query(
                select(HostelPlanPurchase), HostelPlanPurchase, tenant_id, hostel_scope, hid  # audit-exempt: tenant scope enforced by hostel/store service context
            )
            if student_id:
                stmt = stmt.where(HostelPlanPurchase.student_id == student_id)
            if plan_id:
                stmt = stmt.where(HostelPlanPurchase.plan_id == plan_id)
            rows = (await session.execute(stmt.order_by(HostelPlanPurchase.purchased_at.desc()))).scalars().all()
            return [await HostelPlanService._purchase_dict(session, row) for row in rows]

    @staticmethod
    async def purchase(tenant_id: str, hostel_scope: str | None, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            allocation = (
                await session.execute(
                    select(HostelAllocation).where(
                        HostelAllocation.id == data["allocation_id"],
                        HostelAllocation.institution_id == tenant_id,
                        HostelAllocation.status == "ACTIVE",
                    )
                )
            ).scalar_one_or_none()
            if allocation is None:
                raise ValueError("ALLOCATION_NOT_FOUND")
            if hostel_scope and allocation.hostel_id != hostel_scope:
                raise ValueError("HOSTEL_SCOPE_DENIED")
            plan = await _get_scoped(
                session, HostelPlan, tenant_id, hostel_scope, data["plan_id"], "HOSTEL_PLAN_NOT_FOUND"
            )
            if not plan.is_active:
                raise ValueError("HOSTEL_PLAN_INACTIVE")
            if plan.hostel_id != allocation.hostel_id:
                raise ValueError("HOSTEL_PLAN_SCOPE_MISMATCH")

            duplicate = (
                await session.execute(
                    select(HostelPlanPurchase.id).where(  # audit-exempt: tenant scope enforced by hostel/store service context
                        HostelPlanPurchase.allocation_id == allocation.id
                    )
                )
            ).first()
            if duplicate:
                raise ValueError("DUPLICATE_PLAN_PURCHASE")

            plan_items = (
                await session.execute(
                    select(HostelPlanItem, HostelItem)  # audit-exempt: tenant scope enforced by hostel/store service context
                    .join(HostelItem, HostelItem.id == HostelPlanItem.item_id)
                    .where(HostelPlanItem.plan_id == plan.id)
                    .order_by(HostelItem.name)
                )
            ).all()
            if not plan_items:
                raise ValueError("HOSTEL_PLAN_HAS_NO_ITEMS")

            snapshots: list[tuple[HostelItem, int]] = []
            for plan_item, item in plan_items:
                stock = (
                    await session.execute(
                        select(HostelItemInventory)
                        .where(
                            HostelItemInventory.institution_id == tenant_id,
                            HostelItemInventory.hostel_id == allocation.hostel_id,
                            HostelItemInventory.item_id == item.id,
                        )
                        .with_for_update()
                    )
                ).scalar_one_or_none()
                if stock is None or stock.quantity_on_hand < plan_item.quantity:
                    raise ValueError(f"INSUFFICIENT_STOCK:{item.name}")
                stock.quantity_on_hand -= plan_item.quantity
                snapshots.append((item, plan_item.quantity))

            purchase = HostelPlanPurchase(
                id=_new_id(),
                institution_id=tenant_id,
                hostel_id=allocation.hostel_id,
                plan_id=plan.id,
                student_id=allocation.student_id,
                allocation_id=allocation.id,
                plan_name=plan.name,
                plan_code=plan.code,
                plan_price=Decimal(str(plan.price)),
            )
            session.add(purchase)
            await session.flush()
            for item, quantity in snapshots:
                session.add(
                    HostelPlanPurchaseItem(
                        id=_new_id(),
                        institution_id=tenant_id,
                        purchase_id=purchase.id,
                        item_id=item.id,
                        item_name=item.name,
                        item_code=item.code,
                        unit=item.unit,
                        quantity=quantity,
                    )
                )
            try:
                await session.commit()
            except IntegrityError:
                await session.rollback()
                raise ValueError("DUPLICATE_PLAN_PURCHASE") from None
            return await HostelPlanService._purchase_dict(session, purchase)

    # ── Reports ────────────────────────────────────────────────────────────

    @staticmethod
    async def plan_report(tenant_id: str, hostel_scope: str | None, hostel_id: str | None = None) -> dict:
        hid = _resolve_hostel(hostel_scope, hostel_id)
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    _scoped_query(select(HostelPlan), HostelPlan, tenant_id, hostel_scope, hid)  # audit-exempt: tenant scope enforced by hostel/store service context
                    .order_by(HostelPlan.sort_order, HostelPlan.name)
                )
            ).scalars().all()
            plans = []
            for row in rows:
                stats = (
                    await session.execute(
                        select(func.count(), func.coalesce(func.sum(HostelPlanPurchase.plan_price), 0))
                        .select_from(HostelPlanPurchase)
                        .where(HostelPlanPurchase.plan_id == row.id)
                    )
                ).one()
                plans.append(
                    {
                        "plan_id": row.id,
                        "plan_name": row.name,
                        "plan_code": row.code,
                        "students": stats[0],
                        "sales": stats[0],
                        "revenue": _amount(stats[1]),
                    }
                )
            return {
                "plans": plans,
                "total_students": sum(item["students"] for item in plans),
                "total_sales": sum(item["sales"] for item in plans),
                "total_revenue": _amount(sum(item["revenue"] for item in plans)),
            }

    @staticmethod
    async def inventory_report(tenant_id: str, hostel_scope: str | None, hostel_id: str | None = None) -> dict:
        hid = _resolve_hostel(hostel_scope, hostel_id)
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(HostelItemInventory, HostelItem)
                    .join(HostelItem, HostelItem.id == HostelItemInventory.item_id)
                    .where(
                        HostelItemInventory.institution_id == tenant_id,
                        HostelItemInventory.hostel_id == hid,
                    )
                    .order_by(HostelItem.name)
                )
            ).all()
            items = []
            for stock, item in rows:
                consumed = (
                    await session.execute(
                        select(func.coalesce(func.sum(HostelPlanPurchaseItem.quantity), 0))
                        .select_from(HostelPlanPurchaseItem)
                        .join(
                            HostelPlanPurchase,
                            HostelPlanPurchase.id == HostelPlanPurchaseItem.purchase_id,
                        )
                        .where(
                            HostelPlanPurchase.institution_id == tenant_id,
                            HostelPlanPurchase.hostel_id == hid,
                            HostelPlanPurchaseItem.item_id == item.id,
                        )
                    )
                ).scalar_one()
                items.append(
                    {
                        "item_id": item.id,
                        "item_name": item.name,
                        "item_code": item.code,
                        "unit": item.unit,
                        "quantity_on_hand": stock.quantity_on_hand,
                        "reorder_level": stock.reorder_level,
                        "consumed": consumed,
                    }
                )
            return {"items": items}
