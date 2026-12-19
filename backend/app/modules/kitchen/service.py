"""Transactional hostel kitchen operations.

The service owns every stock mutation. Routes only translate HTTP to these
methods; they never query models or write balances directly. Tenant and
contextual scope always come from the authenticated access object.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError

from app.core.database import get_session_factory
from app.core.time import today as tenant_today
from app.models.hostel import Hostel, HostelRoom, HostelSeat
from app.models.inventory import StockLocation, Supplier, Unit, UnitConversion
from app.models.kitchen import (
    MEAL_TYPES,
    SNACK_MEAL_TYPES,
    DailyMealCount,
    HostelMember,
    Ingredient,
    IngredientCategory,
    IngredientUnitConversion,
    KitchenAuditEvent,
    KitchenConsumption,
    KitchenConsumptionItem,
    KitchenIssue,
    KitchenIssueItem,
    KitchenStockBalance,
    KitchenStockBatch,
    KitchenStockLedger,
    KitchenWastage,
    KitchenWastageItem,
    MealPlan,
    MealPlanItem,
    MealPlanRequirement,
    MealSession,
    Menu,
    MenuItem,
    PurchasePlan,
    PurchasePlanItem,
    PurchaseReceipt,
    PurchaseReceiptItem,
    Recipe,
    RecipeIngredient,
    RecipeVersion,
)
from app.models.user import User

MEALS = MEAL_TYPES
DEFAULT_SESSIONS: tuple[tuple[str, str, int, bool, bool], ...] = (
    ("BREAKFAST", "Breakfast", 1, False, False),
    ("MORNING_SNACK", "Morning Snacks", 2, True, True),
    ("LUNCH", "Lunch", 3, False, False),
    ("EVENING_SNACK", "Evening Snacks", 4, True, True),
    ("DINNER", "Dinner", 5, False, False),
    ("SPECIAL_SNACK", "Special Snacks", 6, True, True),
)
ZERO = Decimal("0")


def _new_id() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(UTC)


def _f(value: Decimal | int | float | None) -> float:
    return float(value or 0)


def _json_safe(value: Any) -> Any:
    """Make request/ORM payloads safe for the audit JSON columns.

    Audit rows must never be the reason a business transaction fails, so dates,
    decimals and UUID-like values are normalised before they reach JSON.
    """

    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


def _scope_hostel(scope: str | None, requested: str | None) -> str | None:
    if scope and requested and scope != requested:
        raise ValueError("HOSTEL_SCOPE_DENIED")
    return scope or requested


def _scope_location(scope: str | None, requested: str | None) -> str | None:
    if scope and requested and requested != scope:
        raise ValueError("LOCATION_SCOPE_DENIED")
    return scope or requested


def _meal_count(member: HostelMember, meal: str) -> bool:
    flags = {
        "BREAKFAST": member.breakfast_enabled,
        "MORNING_SNACK": member.morning_snack_enabled,
        "LUNCH": member.lunch_enabled,
        "EVENING_SNACK": member.evening_snack_enabled,
        "DINNER": member.dinner_enabled,
        "SPECIAL_SNACK": member.special_snack_enabled,
    }
    # Unknown codes must not silently inherit another meal's eligibility.
    return bool(flags.get(meal, False))


def _session_dict(row: MealSession) -> dict:
    return {
        "id": row.id,
        "code": row.code,
        "label": row.label,
        "sort_order": row.sort_order,
        "is_snack": row.is_snack,
        "allow_multiple_items": row.allow_multiple_items,
        "is_active": row.is_active,
    }


async def _ensure_default_sessions(session, tenant_id: str) -> None:
    """Make the configurable catalogue self-healing for newly created tenants."""
    existing = set(
        (
            await session.execute(
                select(MealSession.code).where(MealSession.institution_id == tenant_id)
            )
        ).scalars().all()
    )
    for code, label, order, is_snack, multiple in DEFAULT_SESSIONS:
        if code not in existing:
            session.add(
                MealSession(
                    id=_new_id(),
                    institution_id=tenant_id,
                    code=code,
                    label=label,
                    sort_order=order,
                    is_snack=is_snack,
                    allow_multiple_items=multiple,
                    is_active=True,
                )
            )
    await session.flush()


async def _active_session_codes(session, tenant_id: str) -> list[str]:
    await _ensure_default_sessions(session, tenant_id)
    rows = (
        await session.execute(
            select(MealSession)
            .where(MealSession.institution_id == tenant_id, MealSession.is_active.is_(True))
            .order_by(MealSession.sort_order)
        )
    ).scalars().all()
    return [row.code for row in rows]


async def _audit(
    session,
    tenant_id: str,
    actor_id: str | None,
    action: str,
    entity_type: str,
    entity_id: str,
    before: dict | None = None,
    after: dict | None = None,
) -> None:
    session.add(
        KitchenAuditEvent(
            id=_new_id(),
            institution_id=tenant_id,
            actor_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            before_data=_json_safe(before) if before is not None else None,
            after_data=_json_safe(after) if after is not None else None,
            created_at=_now(),
        )
    )


async def _get_hostel(session, tenant_id: str, hostel_id: str) -> Hostel:
    row = (
        await session.execute(
            select(Hostel).where(Hostel.id == hostel_id, Hostel.institution_id == tenant_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise ValueError("HOSTEL_NOT_FOUND")
    return row


async def _get_location(session, tenant_id: str, location_id: str) -> StockLocation:
    row = (
        await session.execute(
            select(StockLocation).where(
                StockLocation.id == location_id,
                StockLocation.institution_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise ValueError("LOCATION_NOT_FOUND")
    return row


async def _get_ingredient(session, tenant_id: str, ingredient_id: str) -> Ingredient:
    row = (
        await session.execute(
            select(Ingredient).where(
                Ingredient.id == ingredient_id,
                Ingredient.institution_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise ValueError("INGREDIENT_NOT_FOUND")
    return row


async def _get_unit(session, tenant_id: str, unit_id: str) -> Unit:
    row = (
        await session.execute(
            select(Unit).where(Unit.id == unit_id, Unit.institution_id == tenant_id)
        )
    ).scalar_one_or_none()
    if row is None:
        raise ValueError("UNIT_NOT_FOUND")
    return row


def _location_dict(row: StockLocation) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "code": row.code,
        "description": row.description,
        "location_type": row.location_type,
        "is_active": row.is_active,
    }


def _unit_dict(row: Unit) -> dict:
    return {"id": row.id, "name": row.name, "code": row.code, "is_active": row.is_active}


def _supplier_dict(row: Supplier) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "code": row.code,
        "contact_person": row.contact_person,
        "phone": row.phone,
        "email": row.email,
        "address": row.address,
        "is_active": row.is_active,
    }


def _category_dict(row: IngredientCategory) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "code": row.code,
        "description": row.description,
        "is_active": row.is_active,
    }


def _ingredient_dict(row: Ingredient, category: IngredientCategory | None = None, unit: Unit | None = None) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "code": row.code,
        "category_id": row.category_id,
        "category_name": category.name if category else None,
        "base_unit_id": row.base_unit_id,
        "base_unit_code": unit.code if unit else None,
        "purchase_unit_id": row.purchase_unit_id,
        "description": row.description,
        "minimum_stock": _f(row.minimum_stock),
        "reorder_level": _f(row.reorder_level),
        "maximum_stock": _f(row.maximum_stock),
        "standard_cost": _f(row.standard_cost),
        "shelf_life_days": row.shelf_life_days,
        "is_active": row.is_active,
    }


def _member_dict(row: HostelMember, hostel: Hostel | None = None, room: HostelRoom | None = None) -> dict:
    return {
        "id": row.id,
        "hostel_id": row.hostel_id,
        "hostel_name": hostel.name if hostel else None,
        "user_id": row.user_id,
        "full_name": row.full_name,
        "member_code": row.member_code,
        "member_type": row.member_type,
        "room_id": row.room_id,
        "room_number": room.room_number if room else None,
        "seat_id": row.seat_id,
        "joined_on": row.joined_on.isoformat(),
        "left_on": row.left_on.isoformat() if row.left_on else None,
        "breakfast_enabled": row.breakfast_enabled,
        "morning_snack_enabled": row.morning_snack_enabled,
        "lunch_enabled": row.lunch_enabled,
        "evening_snack_enabled": row.evening_snack_enabled,
        "dinner_enabled": row.dinner_enabled,
        "special_snack_enabled": row.special_snack_enabled,
        "is_active": row.is_active,
        "notes": row.notes,
    }


def _count_dict(row: DailyMealCount) -> dict:
    return {
        "id": row.id,
        "hostel_id": row.hostel_id,
        "count_date": row.count_date.isoformat(),
        "meal_type": row.meal_type,
        "expected_count": row.expected_count,
        "confirmed_count": row.confirmed_count,
        "status": row.status,
        "notes": row.notes,
    }


def _menu_dict(row: Menu, items: list[dict] | None = None) -> dict:
    return {
        "id": row.id,
        "hostel_id": row.hostel_id,
        "name": row.name,
        "day_of_week": row.day_of_week,
        "meal_type": row.meal_type,
        "schedule_type": row.schedule_type,
        "menu_date": row.menu_date.isoformat() if row.menu_date else None,
        "notes": row.notes,
        "is_active": row.is_active,
        "items": items or [],
    }


def _version_dict(row: RecipeVersion) -> dict:
    return {
        "id": row.id,
        "recipe_id": row.recipe_id,
        "version_no": row.version_no,
        "effective_from": row.effective_from.isoformat(),
        "effective_to": row.effective_to.isoformat() if row.effective_to else None,
        "status": row.status,
        "notes": row.notes,
    }


def _recipe_dict(row: Recipe, version: RecipeVersion | None = None, ingredients: list[dict] | None = None) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "code": row.code,
        "description": row.description,
        "category": row.category,
        "instructions": row.instructions,
        "base_servings": _f(row.base_servings),
        "is_active": row.is_active,
        "current_version": _version_dict(version) if version else None,
        "ingredients": ingredients or [],
    }


def _plan_dict(
    row: MealPlan,
    items: list[dict] | None = None,
    requirements: list[dict] | None = None,
) -> dict:
    return {
        "id": row.id,
        "hostel_id": row.hostel_id,
        "stock_location_id": row.stock_location_id,
        "plan_date": row.plan_date.isoformat(),
        "meal_type": row.meal_type,
        "status": row.status,
        "expected_count": row.expected_count,
        "preparation_allowance_pct": _f(row.preparation_allowance_pct),
        "notes": row.notes,
        "approved_by": row.approved_by,
        "approved_at": row.approved_at.isoformat() if row.approved_at else None,
        "items": items or [],
        "requirements": requirements or [],
    }


def _requirement_dict(
    row: MealPlanRequirement,
    ingredient: Ingredient | None = None,
    unit: Unit | None = None,
) -> dict:
    return {
        "id": row.id,
        "meal_plan_id": row.meal_plan_id,
        "ingredient_id": row.ingredient_id,
        "ingredient_name": ingredient.name if ingredient else None,
        "ingredient_code": ingredient.code if ingredient else None,
        "unit_id": row.unit_id,
        "unit_code": unit.code if unit else None,
        "required_qty": _f(row.required_qty),
        "available_qty": _f(row.available_qty),
        "shortage_qty": _f(row.shortage_qty),
        "calculation": row.calculation,
    }


def _stock_dict(
    balance: KitchenStockBalance,
    batch: KitchenStockBatch,
    ingredient: Ingredient,
    location: StockLocation,
    unit: Unit | None,
) -> dict:
    return {
        "id": balance.id,
        "stock_location_id": balance.stock_location_id,
        "location_name": location.name,
        "location_type": location.location_type,
        "ingredient_id": balance.ingredient_id,
        "ingredient_name": ingredient.name,
        "ingredient_code": ingredient.code,
        "unit_id": ingredient.base_unit_id,
        "unit_code": unit.code if unit else None,
        "batch_id": batch.id,
        "batch_number": batch.batch_number,
        "expiry_date": batch.expiry_date.isoformat() if batch.expiry_date else None,
        "quantity": _f(balance.quantity),
        "average_cost": _f(balance.average_cost),
        "stock_value": _f(balance.quantity * balance.average_cost),
        "minimum_stock": _f(ingredient.minimum_stock),
        "reorder_level": _f(ingredient.reorder_level),
    }


def _ledger_dict(
    row: KitchenStockLedger,
    ingredient: Ingredient | None = None,
    location: StockLocation | None = None,
    unit: Unit | None = None,
) -> dict:
    return {
        "id": row.id,
        "stock_location_id": row.stock_location_id,
        "location_name": location.name if location else None,
        "ingredient_id": row.ingredient_id,
        "ingredient_name": ingredient.name if ingredient else None,
        "unit_code": unit.code if unit else None,
        "batch_id": row.batch_id,
        "movement_type": row.movement_type,
        "reference_type": row.reference_type,
        "reference_id": row.reference_id,
        "quantity": _f(row.quantity),
        "unit_cost": _f(row.unit_cost),
        "balance_after": _f(row.balance_after),
        "occurred_at": row.occurred_at.isoformat(),
        "actor_id": row.actor_id,
        "remarks": row.remarks,
    }


async def _factor(session, tenant_id: str, ingredient: Ingredient, from_unit_id: str, to_unit_id: str) -> Decimal:
    if from_unit_id == to_unit_id:
        return Decimal("1")
    direct = (
        await session.execute(
            select(IngredientUnitConversion).where(
                IngredientUnitConversion.institution_id == tenant_id,
                IngredientUnitConversion.ingredient_id == ingredient.id,
                IngredientUnitConversion.from_unit_id == from_unit_id,
                IngredientUnitConversion.to_unit_id == to_unit_id,
            )
        )
    ).scalar_one_or_none()
    if direct:
        return Decimal(direct.factor)
    inverse = (
        await session.execute(
            select(IngredientUnitConversion).where(
                IngredientUnitConversion.institution_id == tenant_id,
                IngredientUnitConversion.ingredient_id == ingredient.id,
                IngredientUnitConversion.from_unit_id == to_unit_id,
                IngredientUnitConversion.to_unit_id == from_unit_id,
            )
        )
    ).scalar_one_or_none()
    if inverse:
        return Decimal("1") / Decimal(inverse.factor)
    generic = (
        await session.execute(
            select(UnitConversion).where(
                UnitConversion.institution_id == tenant_id,
                UnitConversion.from_unit_id == from_unit_id,
                UnitConversion.to_unit_id == to_unit_id,
            )
        )
    ).scalar_one_or_none()
    if generic:
        return Decimal(generic.factor)
    generic_inverse = (
        await session.execute(
            select(UnitConversion).where(
                UnitConversion.institution_id == tenant_id,
                UnitConversion.from_unit_id == to_unit_id,
                UnitConversion.to_unit_id == from_unit_id,
            )
        )
    ).scalar_one_or_none()
    if generic_inverse:
        return Decimal("1") / Decimal(generic_inverse.factor)
    raise ValueError("UNIT_CONVERSION_NOT_FOUND")


async def _to_base(session, tenant_id: str, ingredient: Ingredient, quantity: Decimal, unit_id: str) -> Decimal:
    factor = await _factor(session, tenant_id, ingredient, unit_id, ingredient.base_unit_id)
    return Decimal(quantity) * factor


async def _available_qty(
    session,
    tenant_id: str,
    ingredient_id: str,
    location_id: str | None = None,
) -> Decimal:
    stmt = select(func.coalesce(func.sum(KitchenStockBalance.quantity), 0)).where(
        KitchenStockBalance.institution_id == tenant_id,
        KitchenStockBalance.ingredient_id == ingredient_id,
    )
    if location_id:
        stmt = stmt.where(KitchenStockBalance.stock_location_id == location_id)
    return Decimal((await session.execute(stmt)).scalar_one() or 0)


async def _get_or_create_batch(
    session,
    tenant_id: str,
    location_id: str,
    ingredient_id: str,
    batch_number: str,
    expiry_date: date | None = None,
) -> KitchenStockBatch:
    row = (
        await session.execute(
            select(KitchenStockBatch).where(
                KitchenStockBatch.institution_id == tenant_id,
                KitchenStockBatch.stock_location_id == location_id,
                KitchenStockBatch.ingredient_id == ingredient_id,
                KitchenStockBatch.batch_number == batch_number,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = KitchenStockBatch(
            id=_new_id(),
            institution_id=tenant_id,
            stock_location_id=location_id,
            ingredient_id=ingredient_id,
            batch_number=batch_number,
            expiry_date=expiry_date,
            is_active=True,
        )
        session.add(row)
        await session.flush()
    return row


async def _get_balance(
    session,
    tenant_id: str,
    location_id: str,
    ingredient_id: str,
    batch_id: str,
    *,
    lock: bool = False,
) -> KitchenStockBalance | None:
    stmt = select(KitchenStockBalance).where(
        KitchenStockBalance.institution_id == tenant_id,
        KitchenStockBalance.stock_location_id == location_id,
        KitchenStockBalance.ingredient_id == ingredient_id,
        KitchenStockBalance.batch_id == batch_id,
    )
    if lock:
        stmt = stmt.with_for_update()
    return (await session.execute(stmt)).scalar_one_or_none()


async def _apply_movement(
    session,
    tenant_id: str,
    location_id: str,
    ingredient: Ingredient,
    batch: KitchenStockBatch,
    delta: Decimal,
    movement_type: str,
    reference_type: str,
    reference_id: str,
    actor_id: str | None,
    *,
    unit_cost: Decimal = ZERO,
    remarks: str | None = None,
) -> KitchenStockBalance:
    if delta == 0:
        raise ValueError("ZERO_MOVEMENT")
    balance = await _get_balance(
        session, tenant_id, location_id, ingredient.id, batch.id, lock=True
    )
    if balance is None:
        if delta < 0:
            raise ValueError("INSUFFICIENT_STOCK")
        balance = KitchenStockBalance(
            id=_new_id(),
            institution_id=tenant_id,
            stock_location_id=location_id,
            ingredient_id=ingredient.id,
            batch_id=batch.id,
            quantity=ZERO,
            average_cost=unit_cost,
        )
        session.add(balance)
        await session.flush()
    old_qty = Decimal(balance.quantity)
    new_qty = old_qty + Decimal(delta)
    if new_qty < 0:
        raise ValueError("INSUFFICIENT_STOCK")
    if delta > 0 and new_qty > 0:
        old_value = old_qty * Decimal(balance.average_cost)
        balance.average_cost = (old_value + Decimal(delta) * Decimal(unit_cost)) / new_qty
    balance.quantity = new_qty
    balance.updated_at = _now()
    session.add(
        KitchenStockLedger(
            id=_new_id(),
            institution_id=tenant_id,
            stock_location_id=location_id,
            ingredient_id=ingredient.id,
            batch_id=batch.id,
            movement_type=movement_type,
            reference_type=reference_type,
            reference_id=reference_id,
            quantity=Decimal(delta),
            unit_cost=Decimal(unit_cost),
            balance_after=new_qty,
            occurred_at=_now(),
            actor_id=actor_id,
            remarks=remarks,
        )
    )
    return balance


async def _deduct(
    session,
    tenant_id: str,
    location_id: str,
    ingredient: Ingredient,
    quantity: Decimal,
    movement_type: str,
    reference_type: str,
    reference_id: str,
    actor_id: str | None,
    *,
    batch_id: str | None = None,
    remarks: str | None = None,
) -> None:
    remaining = Decimal(quantity)
    if remaining <= 0:
        raise ValueError("INVALID_QUANTITY")
    if batch_id:
        batch = (
            await session.execute(
                select(KitchenStockBatch).where(
                    KitchenStockBatch.id == batch_id,
                    KitchenStockBatch.institution_id == tenant_id,
                    KitchenStockBatch.stock_location_id == location_id,
                    KitchenStockBatch.ingredient_id == ingredient.id,
                )
            )
        ).scalar_one_or_none()
        if batch is None:
            raise ValueError("BATCH_NOT_FOUND")
        await _apply_movement(
            session,
            tenant_id,
            location_id,
            ingredient,
            batch,
            -remaining,
            movement_type,
            reference_type,
            reference_id,
            actor_id,
            remarks=remarks,
        )
        return

    rows = (
        await session.execute(
            select(KitchenStockBalance, KitchenStockBatch)
            .join(KitchenStockBatch, KitchenStockBatch.id == KitchenStockBalance.batch_id)
            .where(
                KitchenStockBalance.institution_id == tenant_id,
                KitchenStockBalance.stock_location_id == location_id,
                KitchenStockBalance.ingredient_id == ingredient.id,
                KitchenStockBalance.quantity > 0,
            )
            .order_by(
                KitchenStockBatch.expiry_date.is_(None),
                KitchenStockBatch.expiry_date,
                KitchenStockBatch.created_at,
            )
            .with_for_update()
        )
    ).all()
    for balance, batch in rows:
        if remaining <= 0:
            break
        take = min(remaining, Decimal(balance.quantity))
        if take <= 0:
            continue
        await _apply_movement(
            session,
            tenant_id,
            location_id,
            ingredient,
            batch,
            -take,
            movement_type,
            reference_type,
            reference_id,
            actor_id,
            remarks=remarks,
        )
        remaining -= take
    if remaining > 0:
        raise ValueError("INSUFFICIENT_STOCK")


async def _add(
    session,
    tenant_id: str,
    location_id: str,
    ingredient: Ingredient,
    quantity: Decimal,
    movement_type: str,
    reference_type: str,
    reference_id: str,
    actor_id: str | None,
    *,
    batch_number: str = "DEFAULT",
    expiry_date: date | None = None,
    unit_cost: Decimal = ZERO,
    remarks: str | None = None,
) -> None:
    if quantity <= 0:
        raise ValueError("INVALID_QUANTITY")
    batch = await _get_or_create_batch(
        session, tenant_id, location_id, ingredient.id, batch_number, expiry_date
    )
    await _apply_movement(
        session,
        tenant_id,
        location_id,
        ingredient,
        batch,
        Decimal(quantity),
        movement_type,
        reference_type,
        reference_id,
        actor_id,
        unit_cost=unit_cost,
        remarks=remarks,
    )


class KitchenService:
    # ── Configurable meal/session catalogue ────────────────────────────────

    @staticmethod
    async def list_meal_sessions(tenant_id: str) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            await _ensure_default_sessions(session, tenant_id)
            await session.commit()
            rows = (
                await session.execute(
                    select(MealSession)
                    .where(MealSession.institution_id == tenant_id)
                    .order_by(MealSession.sort_order, MealSession.code)
                )
            ).scalars().all()
            return [_session_dict(row) for row in rows]

    @staticmethod
    async def create_meal_session(tenant_id: str, data: dict) -> dict:
        """Configure an existing built-in session; arbitrary codes are rejected by schema/DB."""
        factory = get_session_factory()
        async with factory() as session:
            await _ensure_default_sessions(session, tenant_id)
            row = (
                await session.execute(
                    select(MealSession).where(
                        MealSession.institution_id == tenant_id,
                        MealSession.code == data["code"],
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("MEAL_SESSION_NOT_FOUND")
            for key in ("label", "sort_order", "is_snack", "allow_multiple_items", "is_active"):
                if key in data and data[key] is not None:
                    setattr(row, key, data[key])
            row.updated_at = _now()
            await session.commit()
            return _session_dict(row)

    @staticmethod
    async def update_meal_session(tenant_id: str, session_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(MealSession).where(
                        MealSession.id == session_id,
                        MealSession.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("MEAL_SESSION_NOT_FOUND")
            for key, value in data.items():
                if value is not None:
                    setattr(row, key, value)
            row.updated_at = _now()
            await session.commit()
            return _session_dict(row)

    # ── Locations and masters ───────────────────────────────────────────────

    @staticmethod
    async def list_locations(tenant_id: str, scope_location_id: str | None = None) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = select(StockLocation).where(
                StockLocation.institution_id == tenant_id,
                StockLocation.is_active.is_(True),
            )
            if scope_location_id:
                stmt = stmt.where(StockLocation.id == scope_location_id)
            rows = (await session.execute(stmt.order_by(StockLocation.location_type, StockLocation.name))).scalars().all()
            return [_location_dict(row) for row in rows]

    @staticmethod
    async def list_units(tenant_id: str) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(Unit)
                    .where(Unit.institution_id == tenant_id, Unit.is_active.is_(True))
                    .order_by(Unit.name)
                )
            ).scalars().all()
            return [_unit_dict(row) for row in rows]

    @staticmethod
    async def create_unit(tenant_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = Unit(id=_new_id(), institution_id=tenant_id, **data)
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ValueError("UNIT_CODE_EXISTS") from exc
            return _unit_dict(row)

    @staticmethod
    async def update_unit(tenant_id: str, unit_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(Unit).where(Unit.id == unit_id, Unit.institution_id == tenant_id)
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("UNIT_NOT_FOUND")
            for key, value in data.items():
                if value is not None:
                    setattr(row, key, value)
            row.updated_at = _now()
            await session.commit()
            return _unit_dict(row)

    @staticmethod
    async def delete_unit(tenant_id: str, unit_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(Unit).where(Unit.id == unit_id, Unit.institution_id == tenant_id)
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("UNIT_NOT_FOUND")
            await session.delete(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ValueError("MASTER_IN_USE") from exc

    @staticmethod
    async def list_conversions(tenant_id: str) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(UnitConversion, Unit)
                    .join(Unit, Unit.id == UnitConversion.from_unit_id)
                    .where(UnitConversion.institution_id == tenant_id)
                    .order_by(UnitConversion.created_at)
                )
            ).all()
            return [
                {
                    "id": conversion.id,
                    "from_unit_id": conversion.from_unit_id,
                    "from_unit_code": unit.code,
                    "to_unit_id": conversion.to_unit_id,
                    "factor": _f(conversion.factor),
                }
                for conversion, unit in rows
            ]

    @staticmethod
    async def create_conversion(tenant_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = UnitConversion(id=_new_id(), institution_id=tenant_id, **data)
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ValueError("CONVERSION_EXISTS") from exc
            return {
                "id": row.id,
                "from_unit_id": row.from_unit_id,
                "to_unit_id": row.to_unit_id,
                "factor": _f(row.factor),
            }

    @staticmethod
    async def delete_conversion(tenant_id: str, conversion_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(UnitConversion).where(
                        UnitConversion.id == conversion_id,
                        UnitConversion.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("CONVERSION_NOT_FOUND")
            await session.delete(row)
            await session.commit()

    @staticmethod
    async def list_suppliers(tenant_id: str) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(Supplier)
                    .where(Supplier.institution_id == tenant_id)
                    .order_by(Supplier.name)
                )
            ).scalars().all()
            return [_supplier_dict(row) for row in rows]

    @staticmethod
    async def create_supplier(tenant_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = Supplier(id=_new_id(), institution_id=tenant_id, **data)
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ValueError("SUPPLIER_CODE_EXISTS") from exc
            return _supplier_dict(row)

    @staticmethod
    async def update_supplier(tenant_id: str, supplier_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(Supplier).where(
                        Supplier.id == supplier_id, Supplier.institution_id == tenant_id
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("SUPPLIER_NOT_FOUND")
            for key, value in data.items():
                if value is not None:
                    setattr(row, key, value)
            row.updated_at = _now()
            await session.commit()
            return _supplier_dict(row)

    @staticmethod
    async def delete_supplier(tenant_id: str, supplier_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(Supplier).where(
                        Supplier.id == supplier_id, Supplier.institution_id == tenant_id
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("SUPPLIER_NOT_FOUND")
            await session.delete(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ValueError("MASTER_IN_USE") from exc

    @staticmethod
    async def create_location(tenant_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = StockLocation(id=_new_id(), institution_id=tenant_id, **data)
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ValueError("LOCATION_CODE_EXISTS") from exc
            return _location_dict(row)

    @staticmethod
    async def update_location(tenant_id: str, location_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(StockLocation).where(
                        StockLocation.id == location_id,
                        StockLocation.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("LOCATION_NOT_FOUND")
            for key, value in data.items():
                if value is not None:
                    setattr(row, key, value)
            row.updated_at = _now()
            await session.commit()
            return _location_dict(row)

    @staticmethod
    async def list_ingredient_categories(tenant_id: str) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(IngredientCategory)
                    .where(IngredientCategory.institution_id == tenant_id)
                    .order_by(IngredientCategory.name)
                )
            ).scalars().all()
            return [_category_dict(row) for row in rows]

    @staticmethod
    async def create_ingredient_category(tenant_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = IngredientCategory(id=_new_id(), institution_id=tenant_id, **data)
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ValueError("CATEGORY_CODE_EXISTS") from exc
            return _category_dict(row)

    @staticmethod
    async def update_ingredient_category(tenant_id: str, category_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(IngredientCategory).where(
                        IngredientCategory.id == category_id,
                        IngredientCategory.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("CATEGORY_NOT_FOUND")
            for key, value in data.items():
                if value is not None:
                    setattr(row, key, value)
            row.updated_at = _now()
            await session.commit()
            return _category_dict(row)

    @staticmethod
    async def delete_ingredient_category(tenant_id: str, category_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(IngredientCategory).where(
                        IngredientCategory.id == category_id,
                        IngredientCategory.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("CATEGORY_NOT_FOUND")
            await session.delete(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ValueError("MASTER_IN_USE") from exc

    @staticmethod
    async def list_ingredients(tenant_id: str) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(Ingredient, IngredientCategory, Unit)
                    .outerjoin(IngredientCategory, IngredientCategory.id == Ingredient.category_id)
                    .join(Unit, Unit.id == Ingredient.base_unit_id)
                    .where(Ingredient.institution_id == tenant_id)
                    .order_by(Ingredient.name)
                )
            ).all()
            return [_ingredient_dict(ingredient, category, unit) for ingredient, category, unit in rows]

    @staticmethod
    async def create_ingredient(tenant_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            if data.get("category_id"):
                category = (
                    await session.execute(
                        select(IngredientCategory).where(
                            IngredientCategory.id == data["category_id"],
                            IngredientCategory.institution_id == tenant_id,
                        )
                    )
                ).scalar_one_or_none()
                if category is None:
                    raise ValueError("CATEGORY_NOT_FOUND")
            await _get_unit(session, tenant_id, data["base_unit_id"])
            if data.get("purchase_unit_id"):
                await _get_unit(session, tenant_id, data["purchase_unit_id"])
            row = Ingredient(id=_new_id(), institution_id=tenant_id, **data)
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ValueError("INGREDIENT_CODE_EXISTS") from exc
            return _ingredient_dict(row)

    @staticmethod
    async def update_ingredient(tenant_id: str, ingredient_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_ingredient(session, tenant_id, ingredient_id)
            for key, value in data.items():
                if value is not None:
                    setattr(row, key, value)
            row.updated_at = _now()
            await session.commit()
            return _ingredient_dict(row)

    @staticmethod
    async def delete_ingredient(tenant_id: str, ingredient_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            row = await _get_ingredient(session, tenant_id, ingredient_id)
            await session.delete(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ValueError("MASTER_IN_USE") from exc

    @staticmethod
    async def list_ingredient_conversions(tenant_id: str) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(IngredientUnitConversion)
                    .where(IngredientUnitConversion.institution_id == tenant_id)
                    .order_by(IngredientUnitConversion.created_at)
                )
            ).scalars().all()
            return [
                {
                    "id": row.id,
                    "ingredient_id": row.ingredient_id,
                    "from_unit_id": row.from_unit_id,
                    "to_unit_id": row.to_unit_id,
                    "factor": _f(row.factor),
                }
                for row in rows
            ]

    @staticmethod
    async def create_ingredient_conversion(tenant_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            await _get_ingredient(session, tenant_id, data["ingredient_id"])
            row = IngredientUnitConversion(id=_new_id(), institution_id=tenant_id, **data)
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ValueError("CONVERSION_EXISTS") from exc
            return {
                "id": row.id,
                "ingredient_id": row.ingredient_id,
                "from_unit_id": row.from_unit_id,
                "to_unit_id": row.to_unit_id,
                "factor": _f(row.factor),
            }

    @staticmethod
    async def delete_ingredient_conversion(tenant_id: str, conversion_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(IngredientUnitConversion).where(
                        IngredientUnitConversion.id == conversion_id,
                        IngredientUnitConversion.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("CONVERSION_NOT_FOUND")
            await session.delete(row)
            await session.commit()

    # ── Members and daily meal counts ───────────────────────────────────────

    @staticmethod
    async def list_hostel_options(
        tenant_id: str, scope_hostel_id: str | None
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = select(Hostel).where(
                Hostel.institution_id == tenant_id,
                Hostel.is_active.is_(True),
            )
            if scope_hostel_id:
                stmt = stmt.where(Hostel.id == scope_hostel_id)
            rows = (await session.execute(stmt.order_by(Hostel.name))).scalars().all()
            return [{"id": row.id, "name": row.name, "code": row.code} for row in rows]

    @staticmethod
    async def list_room_options(
        tenant_id: str, scope_hostel_id: str | None, hostel_id: str | None = None
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            scoped_hostel = _scope_hostel(scope_hostel_id, hostel_id)
            stmt = select(HostelRoom).where(
                HostelRoom.institution_id == tenant_id,
                HostelRoom.is_active.is_(True),
            )
            if scoped_hostel:
                stmt = stmt.where(HostelRoom.hostel_id == scoped_hostel)
            rows = (
                await session.execute(stmt.order_by(HostelRoom.room_number))
            ).scalars().all()
            return [
                {
                    "id": row.id,
                    "hostel_id": row.hostel_id,
                    "room_number": row.room_number,
                    "capacity": row.capacity,
                }
                for row in rows
            ]

    @staticmethod
    async def list_members(
        tenant_id: str,
        scope_hostel_id: str | None,
        hostel_id: str | None = None,
        search: str | None = None,
        active_only: bool = True,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            scoped_hostel = _scope_hostel(scope_hostel_id, hostel_id)
            stmt = (
                select(HostelMember, Hostel, HostelRoom)
                .join(Hostel, Hostel.id == HostelMember.hostel_id)
                .outerjoin(HostelRoom, HostelRoom.id == HostelMember.room_id)
                .where(HostelMember.institution_id == tenant_id)
            )
            if scoped_hostel:
                stmt = stmt.where(HostelMember.hostel_id == scoped_hostel)
            if active_only:
                stmt = stmt.where(HostelMember.is_active.is_(True))
            term = (search or "").strip()
            if term:
                pattern = f"%{term}%"
                stmt = stmt.where(
                    or_(
                        HostelMember.full_name.ilike(pattern),
                        HostelMember.member_code.ilike(pattern),
                    )
                )
            rows = (await session.execute(stmt.order_by(HostelMember.full_name))).all()
            return [_member_dict(member, hostel, room) for member, hostel, room in rows]

    @staticmethod
    async def create_member(
        tenant_id: str, scope_hostel_id: str | None, data: dict
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            hostel_id = _scope_hostel(scope_hostel_id, data.get("hostel_id"))
            if not hostel_id:
                raise ValueError("HOSTEL_REQUIRED")
            await _get_hostel(session, tenant_id, hostel_id)
            if data.get("room_id"):
                room = (
                    await session.execute(
                        select(HostelRoom).where(
                            HostelRoom.id == data["room_id"],
                            HostelRoom.institution_id == tenant_id,
                            HostelRoom.hostel_id == hostel_id,
                        )
                    )
                ).scalar_one_or_none()
                if room is None:
                    raise ValueError("ROOM_NOT_FOUND")
            if data.get("seat_id"):
                seat = (
                    await session.execute(
                        select(HostelSeat).where(
                            HostelSeat.id == data["seat_id"],
                            HostelSeat.institution_id == tenant_id,
                            HostelSeat.hostel_id == hostel_id,
                        )
                    )
                ).scalar_one_or_none()
                if seat is None:
                    raise ValueError("SEAT_NOT_FOUND")
            payload = {**data, "hostel_id": hostel_id}
            row = HostelMember(id=_new_id(), institution_id=tenant_id, **payload)
            session.add(row)
            await _audit(session, tenant_id, None, "member.create", "hostel_member", row.id, after=payload)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ValueError("MEMBER_CODE_EXISTS") from exc
            return _member_dict(row)

    @staticmethod
    async def update_member(
        tenant_id: str, scope_hostel_id: str | None, member_id: str, data: dict
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(HostelMember).where(
                        HostelMember.id == member_id,
                        HostelMember.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("MEMBER_NOT_FOUND")
            _scope_hostel(scope_hostel_id, row.hostel_id)
            for key, value in data.items():
                if value is not None:
                    setattr(row, key, value)
            row.updated_at = _now()
            await _audit(session, tenant_id, None, "member.update", "hostel_member", row.id, after=data)
            await session.commit()
            return _member_dict(row)

    @staticmethod
    async def delete_member(tenant_id: str, scope_hostel_id: str | None, member_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(HostelMember).where(
                        HostelMember.id == member_id,
                        HostelMember.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("MEMBER_NOT_FOUND")
            _scope_hostel(scope_hostel_id, row.hostel_id)
            await session.delete(row)
            await session.commit()

    @staticmethod
    async def list_meal_counts(
        tenant_id: str,
        scope_hostel_id: str | None,
        date_from: date | None = None,
        date_to: date | None = None,
        hostel_id: str | None = None,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            scoped_hostel = _scope_hostel(scope_hostel_id, hostel_id)
            stmt = select(DailyMealCount).where(DailyMealCount.institution_id == tenant_id)
            if scoped_hostel:
                stmt = stmt.where(DailyMealCount.hostel_id == scoped_hostel)
            if date_from:
                stmt = stmt.where(DailyMealCount.count_date >= date_from)
            if date_to:
                stmt = stmt.where(DailyMealCount.count_date <= date_to)
            rows = (
                await session.execute(
                    stmt.order_by(DailyMealCount.count_date.desc(), DailyMealCount.meal_type)
                )
            ).scalars().all()
            return [_count_dict(row) for row in rows]

    @staticmethod
    async def generate_meal_counts(
        tenant_id: str, scope_hostel_id: str | None, data: dict
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            count_date = data["count_date"]
            hostel_id = _scope_hostel(scope_hostel_id, data.get("hostel_id"))
            if not hostel_id:
                raise ValueError("HOSTEL_REQUIRED")
            await _get_hostel(session, tenant_id, hostel_id)
            members = (
                await session.execute(
                    select(HostelMember).where(
                        HostelMember.institution_id == tenant_id,
                        HostelMember.hostel_id == hostel_id,
                        HostelMember.is_active.is_(True),
                        HostelMember.joined_on <= count_date,
                        or_(HostelMember.left_on.is_(None), HostelMember.left_on >= count_date),
                    )
                )
            ).scalars().all()
            result: list[dict] = []
            for meal in await _active_session_codes(session, tenant_id):
                expected = sum(1 for member in members if _meal_count(member, meal))
                row = (
                    await session.execute(
                        select(DailyMealCount).where(
                            DailyMealCount.institution_id == tenant_id,
                            DailyMealCount.hostel_id == hostel_id,
                            DailyMealCount.count_date == count_date,
                            DailyMealCount.meal_type == meal,
                        )
                    )
                ).scalar_one_or_none()
                if row is None:
                    row = DailyMealCount(
                        id=_new_id(),
                        institution_id=tenant_id,
                        hostel_id=hostel_id,
                        count_date=count_date,
                        meal_type=meal,
                        expected_count=expected,
                        status="DRAFT",
                    )
                    session.add(row)
                elif row.status != "CONFIRMED":
                    row.expected_count = expected
                    row.updated_at = _now()
                result.append(_count_dict(row))
            await session.commit()
            return result

    @staticmethod
    async def upsert_meal_count(
        tenant_id: str, scope_hostel_id: str | None, data: dict
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            hostel_id = _scope_hostel(scope_hostel_id, data.get("hostel_id"))
            if not hostel_id:
                raise ValueError("HOSTEL_REQUIRED")
            await _get_hostel(session, tenant_id, hostel_id)
            row = (
                await session.execute(
                    select(DailyMealCount).where(
                        DailyMealCount.institution_id == tenant_id,
                        DailyMealCount.hostel_id == hostel_id,
                        DailyMealCount.count_date == data["count_date"],
                        DailyMealCount.meal_type == data["meal_type"],
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                row = DailyMealCount(
                    id=_new_id(),
                    institution_id=tenant_id,
                    hostel_id=hostel_id,
                    count_date=data["count_date"],
                    meal_type=data["meal_type"],
                    expected_count=data["expected_count"],
                    confirmed_count=data.get("confirmed_count"),
                    status=data.get("status", "DRAFT"),
                    notes=data.get("notes"),
                )
                session.add(row)
            else:
                row.expected_count = data["expected_count"]
                row.confirmed_count = data.get("confirmed_count")
                row.status = data.get("status", row.status)
                row.notes = data.get("notes")
                row.updated_at = _now()
            await session.commit()
            return _count_dict(row)

    @staticmethod
    async def confirm_meal_count(tenant_id: str, scope_hostel_id: str | None, count_id: str) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(DailyMealCount).where(
                        DailyMealCount.id == count_id,
                        DailyMealCount.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("MEAL_COUNT_NOT_FOUND")
            _scope_hostel(scope_hostel_id, row.hostel_id)
            row.status = "CONFIRMED"
            if row.confirmed_count is None:
                row.confirmed_count = row.expected_count
            row.updated_at = _now()
            await session.commit()
            return _count_dict(row)

    # ── Menus ───────────────────────────────────────────────────────────────

    @staticmethod
    async def list_menus(tenant_id: str, scope_hostel_id: str | None, hostel_id: str | None = None) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            scoped_hostel = _scope_hostel(scope_hostel_id, hostel_id)
            stmt = select(Menu).where(Menu.institution_id == tenant_id)
            if scoped_hostel:
                stmt = stmt.where(or_(Menu.hostel_id == scoped_hostel, Menu.hostel_id.is_(None)))
            menus = (await session.execute(stmt.order_by(Menu.day_of_week, Menu.meal_type, Menu.name))).scalars().all()
            out = []
            for menu in menus:
                item_rows = (
                    await session.execute(
                        select(MenuItem, Recipe)  # audit-exempt: tenant scope enforced by hostel/store service context
                        .join(Recipe, Recipe.id == MenuItem.recipe_id)
                        .where(MenuItem.menu_id == menu.id)
                        .order_by(MenuItem.display_order)
                    )
                ).all()
                out.append(
                    _menu_dict(
                        menu,
                        [
                            {
                                "id": item.id,
                                "recipe_id": item.recipe_id,
                                "recipe_name": recipe.name,
                                "display_order": item.display_order,
                            }
                            for item, recipe in item_rows
                        ],
                    )
                )
            return out

    @staticmethod
    async def create_menu(tenant_id: str, scope_hostel_id: str | None, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            hostel_id = _scope_hostel(scope_hostel_id, data.get("hostel_id"))
            if hostel_id:
                await _get_hostel(session, tenant_id, hostel_id)
            row = Menu(id=_new_id(), institution_id=tenant_id, **{**data, "hostel_id": hostel_id})
            session.add(row)
            await session.commit()
            return _menu_dict(row)

    @staticmethod
    async def update_menu(
        tenant_id: str, scope_hostel_id: str | None, menu_id: str, data: dict
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(Menu).where(Menu.id == menu_id, Menu.institution_id == tenant_id)
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("MENU_NOT_FOUND")
            _scope_hostel(scope_hostel_id, row.hostel_id)
            for key, value in data.items():
                if value is not None:
                    setattr(row, key, value)
            row.updated_at = _now()
            await session.commit()
            return _menu_dict(row)

    @staticmethod
    async def delete_menu(tenant_id: str, scope_hostel_id: str | None, menu_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(Menu).where(Menu.id == menu_id, Menu.institution_id == tenant_id)
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("MENU_NOT_FOUND")
            _scope_hostel(scope_hostel_id, row.hostel_id)
            await session.delete(row)
            await session.commit()

    @staticmethod
    async def add_menu_item(
        tenant_id: str, scope_hostel_id: str | None, menu_id: str, data: dict
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            menu = (
                await session.execute(
                    select(Menu).where(Menu.id == menu_id, Menu.institution_id == tenant_id)
                )
            ).scalar_one_or_none()
            if menu is None:
                raise ValueError("MENU_NOT_FOUND")
            _scope_hostel(scope_hostel_id, menu.hostel_id)
            recipe = (
                await session.execute(
                    select(Recipe).where(
                        Recipe.id == data["recipe_id"], Recipe.institution_id == tenant_id
                    )
                )
            ).scalar_one_or_none()
            if recipe is None:
                raise ValueError("RECIPE_NOT_FOUND")
            row = MenuItem(
                id=_new_id(),
                institution_id=tenant_id,
                menu_id=menu_id,
                recipe_id=data["recipe_id"],
                display_order=data.get("display_order", 1),
            )
            session.add(row)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ValueError("MENU_ORDER_EXISTS") from exc
            return {
                "id": row.id,
                "menu_id": menu_id,
                "recipe_id": row.recipe_id,
                "recipe_name": recipe.name,
                "display_order": row.display_order,
            }

    @staticmethod
    async def delete_menu_item(tenant_id: str, menu_item_id: str) -> None:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(MenuItem).where(
                        MenuItem.id == menu_item_id, MenuItem.institution_id == tenant_id
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("MENU_ITEM_NOT_FOUND")
            await session.delete(row)
            await session.commit()

    # ── Recipes and immutable versions ──────────────────────────────────────

    @staticmethod
    async def list_recipes(tenant_id: str) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            recipes = (
                await session.execute(
                    select(Recipe)
                    .where(Recipe.institution_id == tenant_id)
                    .order_by(Recipe.name)
                )
            ).scalars().all()
            out = []
            for recipe in recipes:
                version = (
                    await session.execute(
                        select(RecipeVersion)  # audit-exempt: tenant scope enforced by hostel/store service context
                        .where(
                            RecipeVersion.recipe_id == recipe.id,
                            RecipeVersion.status == "PUBLISHED",
                        )
                        .order_by(RecipeVersion.effective_from.desc(), RecipeVersion.version_no.desc())
                        .limit(1)
                    )
                ).scalar_one_or_none()
                out.append(_recipe_dict(recipe, version))
            return out

    @staticmethod
    async def get_recipe(tenant_id: str, recipe_id: str) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            recipe = (
                await session.execute(
                    select(Recipe).where(Recipe.id == recipe_id, Recipe.institution_id == tenant_id)
                )
            ).scalar_one_or_none()
            if recipe is None:
                raise ValueError("RECIPE_NOT_FOUND")
            versions = (
                await session.execute(
                    select(RecipeVersion)  # audit-exempt: tenant scope enforced by hostel/store service context
                    .where(RecipeVersion.recipe_id == recipe_id)
                    .order_by(RecipeVersion.version_no.desc())
                )
            ).scalars().all()
            current = next((v for v in versions if v.status == "PUBLISHED"), versions[0] if versions else None)
            ingredients = []
            if current:
                ingredients = await KitchenService._version_ingredients(session, tenant_id, current.id)
            return {
                **_recipe_dict(recipe, current, ingredients),
                "versions": [_version_dict(v) for v in versions],
            }

    @staticmethod
    async def _version_ingredients(session, tenant_id: str, version_id: str) -> list[dict]:
        rows = (
            await session.execute(
                select(RecipeIngredient, Ingredient, Unit)
                .join(Ingredient, Ingredient.id == RecipeIngredient.ingredient_id)
                .join(Unit, Unit.id == RecipeIngredient.unit_id)
                .where(
                    RecipeIngredient.recipe_version_id == version_id,
                    RecipeIngredient.institution_id == tenant_id,
                )
                .order_by(Ingredient.name)
            )
        ).all()
        return [
            {
                "id": item.id,
                "ingredient_id": item.ingredient_id,
                "ingredient_name": ingredient.name,
                "unit_id": item.unit_id,
                "unit_code": unit.code,
                "quantity": _f(item.quantity),
                "preparation_notes": item.preparation_notes,
            }
            for item, ingredient, unit in rows
        ]

    @staticmethod
    async def create_recipe(tenant_id: str, actor_id: str | None, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            payload = dict(data)
            ingredients = payload.pop("ingredients", [])
            effective_from = payload.pop("effective_from", None) or tenant_today()
            recipe = Recipe(id=_new_id(), institution_id=tenant_id, **payload)
            session.add(recipe)
            await session.flush()
            version = RecipeVersion(
                id=_new_id(),
                institution_id=tenant_id,
                recipe_id=recipe.id,
                version_no=1,
                effective_from=effective_from,
                status="PUBLISHED",
                created_by=actor_id,
            )
            session.add(version)
            await session.flush()
            await KitchenService._replace_version_ingredients(
                session, tenant_id, version.id, ingredients
            )
            await _audit(session, tenant_id, actor_id, "recipe.create", "recipe", recipe.id)
            await session.commit()
            return _recipe_dict(recipe, version, await KitchenService._version_ingredients(session, tenant_id, version.id))

    @staticmethod
    async def _replace_version_ingredients(
        session, tenant_id: str, version_id: str, ingredients: list[dict]
    ) -> None:
        await session.execute(
            delete(RecipeIngredient).where(
                RecipeIngredient.recipe_version_id == version_id,
                RecipeIngredient.institution_id == tenant_id,
            )
        )
        for line in ingredients:
            ingredient = await _get_ingredient(session, tenant_id, line["ingredient_id"])
            await _get_unit(session, tenant_id, line["unit_id"])
            session.add(
                RecipeIngredient(
                    id=_new_id(),
                    institution_id=tenant_id,
                    recipe_version_id=version_id,
                    ingredient_id=ingredient.id,
                    quantity=Decimal(line["quantity"]),
                    unit_id=line["unit_id"],
                    preparation_notes=line.get("preparation_notes"),
                )
            )

    @staticmethod
    async def update_recipe(tenant_id: str, actor_id: str | None, recipe_id: str, data: dict) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            recipe = (
                await session.execute(
                    select(Recipe).where(Recipe.id == recipe_id, Recipe.institution_id == tenant_id)
                )
            ).scalar_one_or_none()
            if recipe is None:
                raise ValueError("RECIPE_NOT_FOUND")
            for key, value in data.items():
                if value is not None and key != "ingredients":
                    setattr(recipe, key, value)
            recipe.updated_at = _now()
            await _audit(session, tenant_id, actor_id, "recipe.update", "recipe", recipe.id)
            await session.commit()
            return _recipe_dict(recipe)

    @staticmethod
    async def create_recipe_version(
        tenant_id: str, actor_id: str | None, recipe_id: str, data: dict
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            recipe = (
                await session.execute(
                    select(Recipe).where(Recipe.id == recipe_id, Recipe.institution_id == tenant_id)
                )
            ).scalar_one_or_none()
            if recipe is None:
                raise ValueError("RECIPE_NOT_FOUND")
            ingredients = data.get("ingredients", [])
            publish = bool(data.get("publish", False))
            effective_from = data.get("effective_from") or tenant_today()
            max_no = (
                await session.execute(
                    select(func.max(RecipeVersion.version_no)).where(
                        RecipeVersion.recipe_id == recipe_id
                    )
                )
            ).scalar_one() or 0
            version = RecipeVersion(
                id=_new_id(),
                institution_id=tenant_id,
                recipe_id=recipe_id,
                version_no=max_no + 1,
                effective_from=effective_from,
                status="PUBLISHED" if publish else "DRAFT",
                notes=data.get("notes"),
                created_by=actor_id,
            )
            session.add(version)
            await session.flush()
            await KitchenService._replace_version_ingredients(
                session, tenant_id, version.id, ingredients
            )
            if publish:
                await KitchenService._publish_version(session, tenant_id, version)
            await _audit(session, tenant_id, actor_id, "recipe.version.create", "recipe_version", version.id)
            await session.commit()
            return _version_dict(version)

    @staticmethod
    async def _publish_version(session, tenant_id: str, version: RecipeVersion) -> None:
        previous = (
            await session.execute(
                select(RecipeVersion)  # audit-exempt: tenant scope enforced by hostel/store service context
                .where(
                    RecipeVersion.recipe_id == version.recipe_id,
                    RecipeVersion.status == "PUBLISHED",
                    RecipeVersion.id != version.id,
                )
                .order_by(RecipeVersion.effective_from.desc())
            )
        ).scalars().all()
        for row in previous:
            if row.effective_from < version.effective_from:
                row.effective_to = version.effective_from - timedelta(days=1)
            else:
                row.effective_to = version.effective_from
            row.status = "RETIRED"
        version.status = "PUBLISHED"
        version.effective_to = None

    @staticmethod
    async def publish_recipe_version(
        tenant_id: str, actor_id: str | None, recipe_id: str, version_id: str
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            version = (
                await session.execute(
                    select(RecipeVersion).where(
                        RecipeVersion.id == version_id,
                        RecipeVersion.recipe_id == recipe_id,
                        RecipeVersion.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if version is None:
                raise ValueError("VERSION_NOT_FOUND")
            if version.status != "DRAFT":
                raise ValueError("VERSION_NOT_DRAFT")
            await KitchenService._publish_version(session, tenant_id, version)
            await _audit(session, tenant_id, actor_id, "recipe.version.publish", "recipe_version", version.id)
            await session.commit()
            return _version_dict(version)

    # ── Meal planning and frozen requirements ───────────────────────────────

    @staticmethod
    async def _resolve_version(
        session,
        tenant_id: str,
        recipe_id: str,
        version_id: str | None,
        plan_date: date,
    ) -> tuple[Recipe, RecipeVersion]:
        recipe = (
            await session.execute(
                select(Recipe).where(Recipe.id == recipe_id, Recipe.institution_id == tenant_id)
            )
        ).scalar_one_or_none()
        if recipe is None:
            raise ValueError("RECIPE_NOT_FOUND")
        if version_id:
            version = (
                await session.execute(
                    select(RecipeVersion).where(
                        RecipeVersion.id == version_id,
                        RecipeVersion.recipe_id == recipe_id,
                        RecipeVersion.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
        else:
            version = (
                await session.execute(
                    select(RecipeVersion)
                    .where(
                        RecipeVersion.recipe_id == recipe_id,
                        RecipeVersion.institution_id == tenant_id,
                        RecipeVersion.status == "PUBLISHED",
                        RecipeVersion.effective_from <= plan_date,
                        or_(
                            RecipeVersion.effective_to.is_(None),
                            RecipeVersion.effective_to >= plan_date,
                        ),
                    )
                    .order_by(RecipeVersion.effective_from.desc(), RecipeVersion.version_no.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()
        if version is None:
            raise ValueError("RECIPE_VERSION_NOT_FOUND")
        if version.status != "PUBLISHED":
            raise ValueError("RECIPE_VERSION_NOT_PUBLISHED")
        return recipe, version

    @staticmethod
    async def _plan_items(session, tenant_id: str, plan_id: str) -> list[dict]:
        rows = (
            await session.execute(
                select(MealPlanItem, Recipe, RecipeVersion)
                .join(Recipe, Recipe.id == MealPlanItem.recipe_id)
                .join(RecipeVersion, RecipeVersion.id == MealPlanItem.recipe_version_id)
                .where(
                    MealPlanItem.meal_plan_id == plan_id,
                    MealPlanItem.institution_id == tenant_id,
                )
                .order_by(MealPlanItem.display_order)
            )
        ).all()
        return [
            {
                "id": item.id,
                "recipe_id": item.recipe_id,
                "recipe_name": recipe.name,
                "recipe_version_id": item.recipe_version_id,
                "version_no": version.version_no,
                "servings_override": _f(item.servings_override) if item.servings_override else None,
                "display_order": item.display_order,
            }
            for item, recipe, version in rows
        ]

    @staticmethod
    async def _plan_requirements(session, tenant_id: str, plan_id: str) -> list[dict]:
        rows = (
            await session.execute(
                select(MealPlanRequirement, Ingredient, Unit)
                .join(Ingredient, Ingredient.id == MealPlanRequirement.ingredient_id)
                .join(Unit, Unit.id == MealPlanRequirement.unit_id)
                .where(
                    MealPlanRequirement.meal_plan_id == plan_id,
                    MealPlanRequirement.institution_id == tenant_id,
                )
                .order_by(Ingredient.name)
            )
        ).all()
        return [_requirement_dict(req, ingredient, unit) for req, ingredient, unit in rows]

    @staticmethod
    async def list_meal_plans(
        tenant_id: str,
        scope_hostel_id: str | None,
        date_from: date | None = None,
        date_to: date | None = None,
        hostel_id: str | None = None,
        scope_location_id: str | None = None,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            scoped_hostel = _scope_hostel(scope_hostel_id, hostel_id)
            stmt = select(MealPlan).where(MealPlan.institution_id == tenant_id)
            if scoped_hostel:
                stmt = stmt.where(MealPlan.hostel_id == scoped_hostel)
            if scope_location_id:
                stmt = stmt.where(MealPlan.stock_location_id == scope_location_id)
            if date_from:
                stmt = stmt.where(MealPlan.plan_date >= date_from)
            if date_to:
                stmt = stmt.where(MealPlan.plan_date <= date_to)
            rows = (
                await session.execute(
                    stmt.order_by(MealPlan.plan_date.desc(), MealPlan.meal_type)
                )
            ).scalars().all()
            return [
                _plan_dict(
                    row,
                    await KitchenService._plan_items(session, tenant_id, row.id),
                    await KitchenService._plan_requirements(session, tenant_id, row.id),
                )
                for row in rows
            ]

    @staticmethod
    async def get_meal_plan(tenant_id: str, plan_id: str) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(MealPlan).where(
                        MealPlan.id == plan_id, MealPlan.institution_id == tenant_id
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("PLAN_NOT_FOUND")
            return _plan_dict(
                row,
                await KitchenService._plan_items(session, tenant_id, row.id),
                await KitchenService._plan_requirements(session, tenant_id, row.id),
            )

    @staticmethod
    async def _default_kitchen_location(session, tenant_id: str) -> str | None:
        row = (
            await session.execute(
                select(StockLocation)
                .where(
                    StockLocation.institution_id == tenant_id,
                    StockLocation.location_type == "KITCHEN",
                    StockLocation.is_active.is_(True),
                )
                .order_by(StockLocation.code)
                .limit(1)
            )
        ).scalar_one_or_none()
        return row.id if row else None

    @staticmethod
    async def create_meal_plan(
        tenant_id: str,
        scope_hostel_id: str | None,
        scope_location_id: str | None,
        actor_id: str | None,
        data: dict,
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            hostel_id = _scope_hostel(scope_hostel_id, data.get("hostel_id"))
            if not hostel_id:
                raise ValueError("HOSTEL_REQUIRED")
            await _get_hostel(session, tenant_id, hostel_id)
            plan_date = data["plan_date"]
            meal_type = data["meal_type"]
            expected = data.get("expected_count")
            if expected is None:
                count = (
                    await session.execute(
                        select(DailyMealCount).where(
                            DailyMealCount.institution_id == tenant_id,
                            DailyMealCount.hostel_id == hostel_id,
                            DailyMealCount.count_date == plan_date,
                            DailyMealCount.meal_type == meal_type,
                        )
                    )
                ).scalar_one_or_none()
                if count:
                    expected = count.confirmed_count if count.confirmed_count is not None else count.expected_count
                else:
                    members = (
                        await session.execute(
                            select(HostelMember).where(
                                HostelMember.institution_id == tenant_id,
                                HostelMember.hostel_id == hostel_id,
                                HostelMember.is_active.is_(True),
                                HostelMember.joined_on <= plan_date,
                                or_(
                                    HostelMember.left_on.is_(None),
                                    HostelMember.left_on >= plan_date,
                                ),
                            )
                        )
                    ).scalars().all()
                    expected = sum(1 for member in members if _meal_count(member, meal_type))
            location_id = _scope_location(
                scope_location_id, data.get("stock_location_id")
            ) or await KitchenService._default_kitchen_location(session, tenant_id)
            plan = MealPlan(
                id=_new_id(),
                institution_id=tenant_id,
                hostel_id=hostel_id,
                stock_location_id=location_id,
                plan_date=plan_date,
                meal_type=meal_type,
                status="DRAFT",
                expected_count=int(expected or 0),
                preparation_allowance_pct=Decimal(data.get("preparation_allowance_pct", "5")),
                notes=data.get("notes"),
                created_by=actor_id,
            )
            session.add(plan)
            await session.flush()
            for index, line in enumerate(data.get("items", []), start=1):
                recipe, version = await KitchenService._resolve_version(
                    session,
                    tenant_id,
                    line["recipe_id"],
                    line.get("recipe_version_id"),
                    plan_date,
                )
                session.add(
                    MealPlanItem(
                        id=_new_id(),
                        institution_id=tenant_id,
                        meal_plan_id=plan.id,
                        recipe_id=recipe.id,
                        recipe_version_id=version.id,
                        servings_override=line.get("servings_override"),
                        display_order=line.get("display_order", index),
                    )
                )
            await _audit(session, tenant_id, actor_id, "meal_plan.create", "meal_plan", plan.id)
            await session.commit()
            return _plan_dict(
                plan,
                await KitchenService._plan_items(session, tenant_id, plan.id),
            )

    @staticmethod
    async def update_meal_plan(
        tenant_id: str,
        scope_hostel_id: str | None,
        actor_id: str | None,
        plan_id: str,
        data: dict,
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            plan = (
                await session.execute(
                    select(MealPlan).where(
                        MealPlan.id == plan_id, MealPlan.institution_id == tenant_id
                    )
                )
            ).scalar_one_or_none()
            if plan is None:
                raise ValueError("PLAN_NOT_FOUND")
            _scope_hostel(scope_hostel_id, plan.hostel_id)
            if plan.status != "DRAFT":
                raise ValueError("PLAN_LOCKED")
            for key in ("expected_count", "preparation_allowance_pct", "notes", "stock_location_id"):
                if key in data and data[key] is not None:
                    setattr(plan, key, data[key])
            plan.updated_at = _now()
            if "items" in data:
                await session.execute(
                    delete(MealPlanItem).where(MealPlanItem.meal_plan_id == plan.id)
                )
                await session.execute(
                    delete(MealPlanRequirement).where(MealPlanRequirement.meal_plan_id == plan.id)
                )
                for index, line in enumerate(data["items"], start=1):
                    recipe, version = await KitchenService._resolve_version(
                        session,
                        tenant_id,
                        line["recipe_id"],
                        line.get("recipe_version_id"),
                        plan.plan_date,
                    )
                    session.add(
                        MealPlanItem(
                            id=_new_id(),
                            institution_id=tenant_id,
                            meal_plan_id=plan.id,
                            recipe_id=recipe.id,
                            recipe_version_id=version.id,
                            servings_override=line.get("servings_override"),
                            display_order=line.get("display_order", index),
                        )
                    )
            await _audit(session, tenant_id, actor_id, "meal_plan.update", "meal_plan", plan.id)
            await session.commit()
            return _plan_dict(
                plan,
                await KitchenService._plan_items(session, tenant_id, plan.id),
                await KitchenService._plan_requirements(session, tenant_id, plan.id),
            )

    @staticmethod
    async def apply_menu_to_plan(
        tenant_id: str, scope_hostel_id: str | None, actor_id: str | None, plan_id: str
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            plan = (
                await session.execute(
                    select(MealPlan).where(
                        MealPlan.id == plan_id, MealPlan.institution_id == tenant_id
                    )
                )
            ).scalar_one_or_none()
            if plan is None:
                raise ValueError("PLAN_NOT_FOUND")
            _scope_hostel(scope_hostel_id, plan.hostel_id)
            if plan.status != "DRAFT":
                raise ValueError("PLAN_LOCKED")
            # A dated menu overrides the weekly template for that day. This
            # lets snack menus be scheduled independently, including history.
            menu = (
                await session.execute(
                    select(Menu)
                    .where(
                        Menu.institution_id == tenant_id,
                        Menu.is_active.is_(True),
                        Menu.meal_type == plan.meal_type,
                        Menu.schedule_type == "DATED",
                        Menu.menu_date == plan.plan_date,
                        or_(Menu.hostel_id == plan.hostel_id, Menu.hostel_id.is_(None)),
                    )
                    .order_by(Menu.hostel_id.is_(None))
                    .limit(1)
                )
            ).scalar_one_or_none()
            if menu is None:
                # Menu day_of_week uses the UI convention Sunday=0 .. Saturday=6;
                # Python's weekday() is Monday=0, so shift it before lookup.
                day_of_week = (plan.plan_date.weekday() + 1) % 7
                menu = (
                    await session.execute(
                        select(Menu)
                        .where(
                            Menu.institution_id == tenant_id,
                            Menu.is_active.is_(True),
                            Menu.schedule_type == "WEEKLY",
                            Menu.day_of_week == day_of_week,
                            Menu.meal_type == plan.meal_type,
                            or_(Menu.hostel_id == plan.hostel_id, Menu.hostel_id.is_(None)),
                        )
                        .order_by(Menu.hostel_id.is_(None))
                        .limit(1)
                    )
                ).scalar_one_or_none()
            if menu is None:
                raise ValueError("MENU_NOT_FOUND")
            items = (
                await session.execute(
                    select(MenuItem)  # audit-exempt: tenant scope enforced by hostel/store service context
                    .where(MenuItem.menu_id == menu.id)
                    .order_by(MenuItem.display_order)
                )
            ).scalars().all()
            if not items:
                raise ValueError("MENU_EMPTY")
            await session.execute(delete(MealPlanItem).where(MealPlanItem.meal_plan_id == plan.id))
            await session.execute(
                delete(MealPlanRequirement).where(MealPlanRequirement.meal_plan_id == plan.id)
            )
            for item in items:
                recipe, version = await KitchenService._resolve_version(
                    session, tenant_id, item.recipe_id, None, plan.plan_date
                )
                session.add(
                    MealPlanItem(
                        id=_new_id(),
                        institution_id=tenant_id,
                        meal_plan_id=plan.id,
                        recipe_id=recipe.id,
                        recipe_version_id=version.id,
                        display_order=item.display_order,
                    )
                )
            await _audit(session, tenant_id, actor_id, "meal_plan.apply_menu", "meal_plan", plan.id)
            await session.commit()
            return _plan_dict(
                plan,
                await KitchenService._plan_items(session, tenant_id, plan.id),
            )

    @staticmethod
    async def generate_requirements(
        tenant_id: str, scope_hostel_id: str | None, actor_id: str | None, plan_id: str
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            plan = (
                await session.execute(
                    select(MealPlan).where(
                        MealPlan.id == plan_id, MealPlan.institution_id == tenant_id
                    )
                )
            ).scalar_one_or_none()
            if plan is None:
                raise ValueError("PLAN_NOT_FOUND")
            _scope_hostel(scope_hostel_id, plan.hostel_id)
            if plan.status != "DRAFT":
                raise ValueError("PLAN_LOCKED")
            items = (
                await session.execute(
                    select(MealPlanItem).where(MealPlanItem.meal_plan_id == plan.id)  # audit-exempt: tenant scope enforced by hostel/store service context
                )
            ).scalars().all()
            if not items:
                raise ValueError("PLAN_HAS_NO_ITEMS")
            expected = plan.expected_count
            if expected <= 0:
                count = (
                    await session.execute(
                        select(DailyMealCount).where(
                            DailyMealCount.institution_id == tenant_id,
                            DailyMealCount.hostel_id == plan.hostel_id,
                            DailyMealCount.count_date == plan.plan_date,
                            DailyMealCount.meal_type == plan.meal_type,
                        )
                    )
                ).scalar_one_or_none()
                if count:
                    expected = count.confirmed_count if count.confirmed_count is not None else count.expected_count
                    plan.expected_count = expected
            if expected <= 0:
                raise ValueError("EXPECTED_COUNT_REQUIRED")
            allowance = Decimal(plan.preparation_allowance_pct or 0)
            factor = Decimal("1") + allowance / Decimal("100")
            location_id = plan.stock_location_id or await KitchenService._default_kitchen_location(
                session, tenant_id
            )
            aggregated: dict[str, dict] = {}
            for item in items:
                recipe = (
                    await session.execute(
                        select(Recipe).where(
                            Recipe.id == item.recipe_id, Recipe.institution_id == tenant_id
                        )
                    )
                ).scalar_one_or_none()
                version = (
                    await session.execute(
                        select(RecipeVersion).where(
                            RecipeVersion.id == item.recipe_version_id,
                            RecipeVersion.institution_id == tenant_id,
                        )
                    )
                ).scalar_one_or_none()
                if recipe is None or version is None:
                    raise ValueError("RECIPE_VERSION_NOT_FOUND")
                servings = Decimal(item.servings_override or expected)
                ingredients = (
                    await session.execute(
                        select(RecipeIngredient, Ingredient)
                        .join(Ingredient, Ingredient.id == RecipeIngredient.ingredient_id)
                        .where(
                            RecipeIngredient.recipe_version_id == version.id,
                            RecipeIngredient.institution_id == tenant_id,
                        )
                    )
                ).all()
                for line, ingredient in ingredients:
                    base_qty = await _to_base(
                        session, tenant_id, ingredient, Decimal(line.quantity), line.unit_id
                    )
                    required = (
                        base_qty / Decimal(recipe.base_servings) * servings * factor
                    )
                    bucket = aggregated.setdefault(
                        ingredient.id,
                        {
                            "ingredient": ingredient,
                            "required": ZERO,
                            "sources": [],
                        },
                    )
                    bucket["required"] += required
                    bucket["sources"].append(
                        {
                            "recipe_id": recipe.id,
                            "recipe_name": recipe.name,
                            "recipe_version_id": version.id,
                            "version_no": version.version_no,
                            "servings": _f(servings),
                            "base_servings": _f(recipe.base_servings),
                            "quantity_in_base_unit": _f(base_qty),
                        }
                    )
            await session.execute(
                delete(MealPlanRequirement).where(MealPlanRequirement.meal_plan_id == plan.id)
            )
            for ingredient_id, bucket in aggregated.items():
                ingredient = bucket["ingredient"]
                available = await _available_qty(
                    session, tenant_id, ingredient_id, location_id
                )
                required = Decimal(bucket["required"])
                shortage = max(ZERO, required - available)
                session.add(
                    MealPlanRequirement(
                        id=_new_id(),
                        institution_id=tenant_id,
                        meal_plan_id=plan.id,
                        ingredient_id=ingredient_id,
                        unit_id=ingredient.base_unit_id,
                        required_qty=required,
                        available_qty=available,
                        shortage_qty=shortage,
                        calculation={
                            "formula": "(recipe_qty / base_servings) * servings * (1 + allowance)",
                            "servings": _f(expected),
                            "preparation_allowance_pct": _f(allowance),
                            "sources": bucket["sources"],
                        },
                    )
                )
            await _audit(
                session, tenant_id, actor_id, "meal_plan.generate_requirements", "meal_plan", plan.id
            )
            await session.commit()
            return await KitchenService._plan_requirements(session, tenant_id, plan.id)

    @staticmethod
    async def approve_meal_plan(
        tenant_id: str, scope_hostel_id: str | None, actor_id: str | None, plan_id: str
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            plan = (
                await session.execute(
                    select(MealPlan).where(
                        MealPlan.id == plan_id, MealPlan.institution_id == tenant_id
                    )
                )
            ).scalar_one_or_none()
            if plan is None:
                raise ValueError("PLAN_NOT_FOUND")
            _scope_hostel(scope_hostel_id, plan.hostel_id)
            if plan.status != "DRAFT":
                raise ValueError("PLAN_ALREADY_APPROVED")
            count = (
                await session.execute(
                    select(func.count(MealPlanRequirement.id)).where(
                        MealPlanRequirement.meal_plan_id == plan.id
                    )
                )
            ).scalar_one()
            if not count:
                await KitchenService.generate_requirements(
                    tenant_id, scope_hostel_id, actor_id, plan_id
                )
            plan.status = "APPROVED"
            plan.approved_by = actor_id
            plan.approved_at = _now()
            await _audit(session, tenant_id, actor_id, "meal_plan.approve", "meal_plan", plan.id)
            await session.commit()
            return _plan_dict(
                plan,
                await KitchenService._plan_items(session, tenant_id, plan.id),
                await KitchenService._plan_requirements(session, tenant_id, plan.id),
            )

    @staticmethod
    async def lock_meal_plan(
        tenant_id: str, scope_hostel_id: str | None, actor_id: str | None, plan_id: str
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            plan = (
                await session.execute(
                    select(MealPlan).where(
                        MealPlan.id == plan_id, MealPlan.institution_id == tenant_id
                    )
                )
            ).scalar_one_or_none()
            if plan is None:
                raise ValueError("PLAN_NOT_FOUND")
            _scope_hostel(scope_hostel_id, plan.hostel_id)
            if plan.status != "APPROVED":
                raise ValueError("PLAN_NOT_APPROVED")
            plan.status = "LOCKED"
            await _audit(session, tenant_id, actor_id, "meal_plan.lock", "meal_plan", plan.id)
            await session.commit()
            return _plan_dict(plan)

    # ── Stock, ledger and shortages ─────────────────────────────────────────

    @staticmethod
    async def list_stock(
        tenant_id: str,
        scope_location_id: str | None,
        location_id: str | None = None,
        ingredient_id: str | None = None,
        low_stock_only: bool = False,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            scoped_location = _scope_location(scope_location_id, location_id)
            stmt = (
                select(
                    KitchenStockBalance,
                    KitchenStockBatch,
                    Ingredient,
                    StockLocation,
                    Unit,
                )
                .join(KitchenStockBatch, KitchenStockBatch.id == KitchenStockBalance.batch_id)
                .join(Ingredient, Ingredient.id == KitchenStockBalance.ingredient_id)
                .join(StockLocation, StockLocation.id == KitchenStockBalance.stock_location_id)
                .outerjoin(Unit, Unit.id == Ingredient.base_unit_id)
                .where(
                    KitchenStockBalance.institution_id == tenant_id,
                    KitchenStockBalance.quantity > 0,
                )
            )
            if scoped_location:
                stmt = stmt.where(KitchenStockBalance.stock_location_id == scoped_location)
            if ingredient_id:
                stmt = stmt.where(KitchenStockBalance.ingredient_id == ingredient_id)
            if low_stock_only:
                stmt = stmt.where(KitchenStockBalance.quantity <= Ingredient.reorder_level)
            rows = (
                await session.execute(
                    stmt.order_by(StockLocation.name, Ingredient.name, KitchenStockBatch.expiry_date)
                )
            ).all()
            return [
                _stock_dict(balance, batch, ingredient, location, unit)
                for balance, batch, ingredient, location, unit in rows
            ]

    @staticmethod
    async def list_stock_ledger(
        tenant_id: str,
        scope_location_id: str | None,
        location_id: str | None = None,
        ingredient_id: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            scoped_location = _scope_location(scope_location_id, location_id)
            stmt = (
                select(KitchenStockLedger, Ingredient, StockLocation, Unit)
                .join(Ingredient, Ingredient.id == KitchenStockLedger.ingredient_id)
                .join(StockLocation, StockLocation.id == KitchenStockLedger.stock_location_id)
                .outerjoin(Unit, Unit.id == Ingredient.base_unit_id)
                .where(KitchenStockLedger.institution_id == tenant_id)
            )
            if scoped_location:
                stmt = stmt.where(KitchenStockLedger.stock_location_id == scoped_location)
            if ingredient_id:
                stmt = stmt.where(KitchenStockLedger.ingredient_id == ingredient_id)
            if date_from:
                stmt = stmt.where(func.date(KitchenStockLedger.occurred_at) >= date_from)
            if date_to:
                stmt = stmt.where(func.date(KitchenStockLedger.occurred_at) <= date_to)
            rows = (
                await session.execute(
                    stmt.order_by(KitchenStockLedger.occurred_at.desc()).limit(500)
                )
            ).all()
            return [
                _ledger_dict(ledger, ingredient, location, unit)
                for ledger, ingredient, location, unit in rows
            ]

    @staticmethod
    async def shortage_report(
        tenant_id: str,
        scope_hostel_id: str | None,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                select(
                    MealPlanRequirement,
                    MealPlan,
                    Ingredient,
                    Unit,
                )
                .join(MealPlan, MealPlan.id == MealPlanRequirement.meal_plan_id)
                .join(Ingredient, Ingredient.id == MealPlanRequirement.ingredient_id)
                .join(Unit, Unit.id == MealPlanRequirement.unit_id)
                .where(
                    MealPlanRequirement.institution_id == tenant_id,
                    MealPlanRequirement.shortage_qty > 0,
                )
            )
            if scope_hostel_id:
                stmt = stmt.where(MealPlan.hostel_id == scope_hostel_id)
            if date_from:
                stmt = stmt.where(MealPlan.plan_date >= date_from)
            if date_to:
                stmt = stmt.where(MealPlan.plan_date <= date_to)
            rows = (
                await session.execute(
                    stmt.order_by(MealPlan.plan_date, Ingredient.name)
                )
            ).all()
            return [
                {
                    "plan_id": plan.id,
                    "plan_date": plan.plan_date.isoformat(),
                    "meal_type": plan.meal_type,
                    "status": plan.status,
                    "ingredient_id": ingredient.id,
                    "ingredient_name": ingredient.name,
                    "unit_code": unit.code,
                    "required_qty": _f(req.required_qty),
                    "available_qty": _f(req.available_qty),
                    "shortage_qty": _f(req.shortage_qty),
                }
                for req, plan, ingredient, unit in rows
            ]

    # ── Purchase plans and approved receipts ────────────────────────────────

    @staticmethod
    async def _purchase_plan_dict(session, tenant_id: str, plan: PurchasePlan) -> dict:
        rows = (
            await session.execute(
                select(PurchasePlanItem, Ingredient, Unit)  # audit-exempt: tenant scope enforced by hostel/store service context
                .join(Ingredient, Ingredient.id == PurchasePlanItem.ingredient_id)
                .join(Unit, Unit.id == PurchasePlanItem.unit_id)
                .where(PurchasePlanItem.purchase_plan_id == plan.id)
                .order_by(Ingredient.name)
            )
        ).all()
        return {
            "id": plan.id,
            "hostel_id": plan.hostel_id,
            "plan_date": plan.plan_date.isoformat(),
            "status": plan.status,
            "notes": plan.notes,
            "requested_by": plan.requested_by,
            "approved_by": plan.approved_by,
            "approved_at": plan.approved_at.isoformat() if plan.approved_at else None,
            "items": [
                {
                    "id": item.id,
                    "ingredient_id": item.ingredient_id,
                    "ingredient_name": ingredient.name,
                    "unit_id": item.unit_id,
                    "unit_code": unit.code,
                    "requested_qty": _f(item.requested_qty),
                    "approved_qty": _f(item.approved_qty) if item.approved_qty is not None else None,
                    "estimated_unit_cost": _f(item.estimated_unit_cost),
                    "supplier_id": item.supplier_id,
                    "notes": item.notes,
                }
                for item, ingredient, unit in rows
            ],
        }

    @staticmethod
    async def list_purchase_plans(tenant_id: str, scope_hostel_id: str | None) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = select(PurchasePlan).where(PurchasePlan.institution_id == tenant_id)
            if scope_hostel_id:
                stmt = stmt.where(PurchasePlan.hostel_id == scope_hostel_id)
            plans = (
                await session.execute(
                    stmt.order_by(PurchasePlan.plan_date.desc(), PurchasePlan.created_at.desc())
                )
            ).scalars().all()
            return [
                await KitchenService._purchase_plan_dict(session, tenant_id, plan)
                for plan in plans
            ]

    @staticmethod
    async def create_purchase_plan(
        tenant_id: str,
        scope_hostel_id: str | None,
        actor_id: str | None,
        data: dict,
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            hostel_id = _scope_hostel(scope_hostel_id, data.get("hostel_id"))
            plan = PurchasePlan(
                id=_new_id(),
                institution_id=tenant_id,
                hostel_id=hostel_id,
                plan_date=data["plan_date"],
                status="DRAFT",
                notes=data.get("notes"),
                requested_by=actor_id,
            )
            session.add(plan)
            await session.flush()
            for line in data.get("items", []):
                await _get_ingredient(session, tenant_id, line["ingredient_id"])
                await _get_unit(session, tenant_id, line["unit_id"])
                session.add(
                    PurchasePlanItem(
                        id=_new_id(),
                        institution_id=tenant_id,
                        purchase_plan_id=plan.id,
                        ingredient_id=line["ingredient_id"],
                        unit_id=line["unit_id"],
                        requested_qty=Decimal(line["requested_qty"]),
                        estimated_unit_cost=Decimal(line.get("estimated_unit_cost", 0)),
                        supplier_id=line.get("supplier_id"),
                        notes=line.get("notes"),
                    )
                )
            await _audit(session, tenant_id, actor_id, "purchase_plan.create", "purchase_plan", plan.id)
            await session.commit()
            return await KitchenService._purchase_plan_dict(session, tenant_id, plan)

    @staticmethod
    async def create_purchase_plan_from_shortages(
        tenant_id: str,
        scope_hostel_id: str | None,
        actor_id: str | None,
        data: dict,
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                select(MealPlanRequirement, MealPlan, Ingredient)
                .join(MealPlan, MealPlan.id == MealPlanRequirement.meal_plan_id)
                .join(Ingredient, Ingredient.id == MealPlanRequirement.ingredient_id)
                .where(
                    MealPlanRequirement.institution_id == tenant_id,
                    MealPlanRequirement.shortage_qty > 0,
                )
            )
            if data.get("meal_plan_id"):
                stmt = stmt.where(MealPlan.id == data["meal_plan_id"])
            if data.get("plan_date"):
                stmt = stmt.where(MealPlan.plan_date == data["plan_date"])
            if scope_hostel_id:
                stmt = stmt.where(MealPlan.hostel_id == scope_hostel_id)
            rows = (await session.execute(stmt)).all()
            if not rows:
                raise ValueError("NO_SHORTAGES")
            hostel_id = rows[0][1].hostel_id
            plan = PurchasePlan(
                id=_new_id(),
                institution_id=tenant_id,
                hostel_id=hostel_id,
                plan_date=data.get("plan_date") or tenant_today(),
                status="DRAFT",
                notes="Generated from meal-plan shortages",
                requested_by=actor_id,
            )
            session.add(plan)
            await session.flush()
            aggregated: dict[str, dict] = {}
            for req, _meal_plan, ingredient in rows:
                bucket = aggregated.setdefault(
                    ingredient.id,
                    {"ingredient": ingredient, "qty": ZERO},
                )
                bucket["qty"] += Decimal(req.shortage_qty)
            for bucket in aggregated.values():
                ingredient = bucket["ingredient"]
                session.add(
                    PurchasePlanItem(
                        id=_new_id(),
                        institution_id=tenant_id,
                        purchase_plan_id=plan.id,
                        ingredient_id=ingredient.id,
                        unit_id=ingredient.base_unit_id,
                        requested_qty=bucket["qty"],
                        estimated_unit_cost=ingredient.standard_cost,
                    )
                )
            await _audit(
                session,
                tenant_id,
                actor_id,
                "purchase_plan.from_shortages",
                "purchase_plan",
                plan.id,
            )
            await session.commit()
            return await KitchenService._purchase_plan_dict(session, tenant_id, plan)

    @staticmethod
    async def approve_purchase_plan(
        tenant_id: str,
        actor_id: str | None,
        plan_id: str,
        data: dict,
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            plan = (
                await session.execute(
                    select(PurchasePlan).where(
                        PurchasePlan.id == plan_id,
                        PurchasePlan.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if plan is None:
                raise ValueError("PURCHASE_PLAN_NOT_FOUND")
            if plan.status not in ("DRAFT", "SUBMITTED"):
                raise ValueError("PURCHASE_PLAN_LOCKED")
            approved = {item["id"]: item for item in data.get("approved_items", [])}
            items = (
                await session.execute(
                    select(PurchasePlanItem).where(  # audit-exempt: tenant scope enforced by hostel/store service context
                        PurchasePlanItem.purchase_plan_id == plan.id
                    )
                )
            ).scalars().all()
            for item in items:
                if item.id in approved:
                    item.approved_qty = Decimal(approved[item.id]["approved_qty"])
                else:
                    item.approved_qty = item.requested_qty
            plan.status = "APPROVED"
            plan.approved_by = actor_id
            plan.approved_at = _now()
            plan.notes = data.get("notes") or plan.notes
            await _audit(session, tenant_id, actor_id, "purchase_plan.approve", "purchase_plan", plan.id)
            await session.commit()
            return await KitchenService._purchase_plan_dict(session, tenant_id, plan)

    @staticmethod
    async def reject_purchase_plan(
        tenant_id: str, actor_id: str | None, plan_id: str, data: dict
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            plan = (
                await session.execute(
                    select(PurchasePlan).where(
                        PurchasePlan.id == plan_id,
                        PurchasePlan.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if plan is None:
                raise ValueError("PURCHASE_PLAN_NOT_FOUND")
            plan.status = "REJECTED"
            plan.notes = data.get("notes") or plan.notes
            await _audit(session, tenant_id, actor_id, "purchase_plan.reject", "purchase_plan", plan.id)
            await session.commit()
            return await KitchenService._purchase_plan_dict(session, tenant_id, plan)

    @staticmethod
    async def list_receipts(
        tenant_id: str, scope_location_id: str | None
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = select(PurchaseReceipt).where(
                PurchaseReceipt.institution_id == tenant_id
            )
            if scope_location_id:
                stmt = stmt.where(PurchaseReceipt.stock_location_id == scope_location_id)
            receipts = (
                await session.execute(
                    stmt.order_by(PurchaseReceipt.receipt_date.desc(), PurchaseReceipt.created_at.desc())
                )
            ).scalars().all()
            out = []
            for receipt in receipts:
                items = (
                    await session.execute(
                        select(PurchaseReceiptItem, Ingredient, Unit)  # audit-exempt: tenant scope enforced by hostel/store service context
                        .join(Ingredient, Ingredient.id == PurchaseReceiptItem.ingredient_id)
                        .join(Unit, Unit.id == PurchaseReceiptItem.unit_id)
                        .where(PurchaseReceiptItem.purchase_receipt_id == receipt.id)
                    )
                ).all()
                out.append(
                    {
                        "id": receipt.id,
                        "stock_location_id": receipt.stock_location_id,
                        "supplier_id": receipt.supplier_id,
                        "purchase_plan_id": receipt.purchase_plan_id,
                        "receipt_number": receipt.receipt_number,
                        "receipt_date": receipt.receipt_date.isoformat(),
                        "invoice_number": receipt.invoice_number,
                        "status": receipt.status,
                        "notes": receipt.notes,
                        "items": [
                            {
                                "id": item.id,
                                "ingredient_id": item.ingredient_id,
                                "ingredient_name": ingredient.name,
                                "unit_id": item.unit_id,
                                "unit_code": unit.code,
                                "batch_number": item.batch_number,
                                "expiry_date": item.expiry_date.isoformat() if item.expiry_date else None,
                                "quantity": _f(item.quantity),
                                "unit_cost": _f(item.unit_cost),
                            }
                            for item, ingredient, unit in items
                        ],
                    }
                )
            return out

    @staticmethod
    async def create_receipt(
        tenant_id: str,
        scope_location_id: str | None,
        actor_id: str | None,
        data: dict,
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            location_id = _scope_location(scope_location_id, data.get("stock_location_id"))
            if not location_id:
                raise ValueError("LOCATION_REQUIRED")
            await _get_location(session, tenant_id, location_id)
            supplier = (
                await session.execute(
                    select(Supplier).where(
                        Supplier.id == data["supplier_id"],
                        Supplier.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if supplier is None:
                raise ValueError("SUPPLIER_NOT_FOUND")
            receipt_number = data.get("receipt_number") or f"PR-{datetime.now(UTC):%Y%m%d}-{uuid.uuid4().hex[:6].upper()}"
            receipt = PurchaseReceipt(
                id=_new_id(),
                institution_id=tenant_id,
                stock_location_id=location_id,
                supplier_id=supplier.id,
                purchase_plan_id=data.get("purchase_plan_id"),
                receipt_number=receipt_number,
                receipt_date=data["receipt_date"],
                invoice_number=data.get("invoice_number"),
                status="DRAFT",
                notes=data.get("notes"),
                created_by=actor_id,
            )
            session.add(receipt)
            await session.flush()
            for line in data["items"]:
                await _get_ingredient(session, tenant_id, line["ingredient_id"])
                await _get_unit(session, tenant_id, line["unit_id"])
                session.add(
                    PurchaseReceiptItem(
                        id=_new_id(),
                        institution_id=tenant_id,
                        purchase_receipt_id=receipt.id,
                        ingredient_id=line["ingredient_id"],
                        unit_id=line["unit_id"],
                        batch_number=line.get("batch_number") or "DEFAULT",
                        expiry_date=line.get("expiry_date"),
                        quantity=Decimal(line["quantity"]),
                        unit_cost=Decimal(line.get("unit_cost", 0)),
                    )
                )
            await _audit(session, tenant_id, actor_id, "purchase_receipt.create", "purchase_receipt", receipt.id)
            try:
                await session.commit()
            except IntegrityError as exc:
                await session.rollback()
                raise ValueError("RECEIPT_NUMBER_EXISTS") from exc
            rows = await KitchenService.list_receipts(tenant_id, scope_location_id)
            return next(row for row in rows if row["id"] == receipt.id)

    @staticmethod
    async def approve_receipt(
        tenant_id: str,
        scope_location_id: str | None,
        actor_id: str | None,
        receipt_id: str,
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            receipt = (
                await session.execute(
                    select(PurchaseReceipt).where(
                        PurchaseReceipt.id == receipt_id,
                        PurchaseReceipt.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if receipt is None:
                raise ValueError("RECEIPT_NOT_FOUND")
            _scope_location(scope_location_id, receipt.stock_location_id)
            if receipt.status != "DRAFT":
                raise ValueError("RECEIPT_ALREADY_APPROVED")
            items = (
                await session.execute(
                    select(PurchaseReceiptItem).where(  # audit-exempt: tenant scope enforced by hostel/store service context
                        PurchaseReceiptItem.purchase_receipt_id == receipt.id
                    )
                )
            ).scalars().all()
            if not items:
                raise ValueError("RECEIPT_HAS_NO_ITEMS")
            for item in items:
                ingredient = await _get_ingredient(session, tenant_id, item.ingredient_id)
                base_qty = await _to_base(
                    session, tenant_id, ingredient, Decimal(item.quantity), item.unit_id
                )
                await _add(
                    session,
                    tenant_id,
                    receipt.stock_location_id,
                    ingredient,
                    base_qty,
                    "PURCHASE_RECEIPT",
                    "purchase_receipt",
                    receipt.id,
                    actor_id,
                    batch_number=item.batch_number,
                    expiry_date=item.expiry_date,
                    unit_cost=Decimal(item.unit_cost),
                    remarks=receipt.receipt_number,
                )
            receipt.status = "APPROVED"
            receipt.approved_by = actor_id
            receipt.approved_at = _now()
            await _audit(
                session,
                tenant_id,
                actor_id,
                "purchase_receipt.approve",
                "purchase_receipt",
                receipt.id,
            )
            await session.commit()
            rows = await KitchenService.list_receipts(tenant_id, scope_location_id)
            return next(row for row in rows if row["id"] == receipt.id)

    # ── Kitchen issues ──────────────────────────────────────────────────────

    @staticmethod
    async def _issue_dict(session, tenant_id: str, issue: KitchenIssue) -> dict:
        rows = (
            await session.execute(
                select(KitchenIssueItem, Ingredient, Unit)  # audit-exempt: tenant scope enforced by hostel/store service context
                .join(Ingredient, Ingredient.id == KitchenIssueItem.ingredient_id)
                .join(Unit, Unit.id == KitchenIssueItem.unit_id)
                .where(KitchenIssueItem.kitchen_issue_id == issue.id)
            )
        ).all()
        return {
            "id": issue.id,
            "hostel_id": issue.hostel_id,
            "issue_date": issue.issue_date.isoformat(),
            "meal_type": issue.meal_type,
            "from_location_id": issue.from_location_id,
            "to_location_id": issue.to_location_id,
            "status": issue.status,
            "notes": issue.notes,
            "posted_at": issue.posted_at.isoformat() if issue.posted_at else None,
            "items": [
                {
                    "id": item.id,
                    "ingredient_id": item.ingredient_id,
                    "ingredient_name": ingredient.name,
                    "unit_id": item.unit_id,
                    "unit_code": unit.code,
                    "batch_id": item.batch_id,
                    "quantity": _f(item.quantity),
                    "remarks": item.remarks,
                }
                for item, ingredient, unit in rows
            ],
        }

    @staticmethod
    async def list_issues(
        tenant_id: str, scope_location_id: str | None, scope_hostel_id: str | None
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = select(KitchenIssue).where(KitchenIssue.institution_id == tenant_id)
            if scope_location_id:
                stmt = stmt.where(
                    or_(
                        KitchenIssue.from_location_id == scope_location_id,
                        KitchenIssue.to_location_id == scope_location_id,
                    )
                )
            if scope_hostel_id:
                stmt = stmt.where(KitchenIssue.hostel_id == scope_hostel_id)
            issues = (
                await session.execute(
                    stmt.order_by(KitchenIssue.issue_date.desc(), KitchenIssue.created_at.desc())
                )
            ).scalars().all()
            return [await KitchenService._issue_dict(session, tenant_id, issue) for issue in issues]

    @staticmethod
    async def create_issue(
        tenant_id: str,
        scope_location_id: str | None,
        scope_hostel_id: str | None,
        actor_id: str | None,
        data: dict,
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            from_location = _scope_location(scope_location_id, data["from_location_id"])
            if not from_location:
                raise ValueError("LOCATION_REQUIRED")
            await _get_location(session, tenant_id, from_location)
            await _get_location(session, tenant_id, data["to_location_id"])
            if from_location == data["to_location_id"]:
                raise ValueError("SAME_LOCATION")
            hostel_id = _scope_hostel(scope_hostel_id, data.get("hostel_id"))
            issue = KitchenIssue(
                id=_new_id(),
                institution_id=tenant_id,
                hostel_id=hostel_id,
                issue_date=data["issue_date"],
                meal_type=data.get("meal_type"),
                from_location_id=from_location,
                to_location_id=data["to_location_id"],
                status="DRAFT",
                notes=data.get("notes"),
                created_by=actor_id,
            )
            session.add(issue)
            await session.flush()
            for line in data["items"]:
                await _get_ingredient(session, tenant_id, line["ingredient_id"])
                await _get_unit(session, tenant_id, line["unit_id"])
                session.add(
                    KitchenIssueItem(
                        id=_new_id(),
                        institution_id=tenant_id,
                        kitchen_issue_id=issue.id,
                        ingredient_id=line["ingredient_id"],
                        batch_id=line.get("batch_id"),
                        unit_id=line["unit_id"],
                        quantity=Decimal(line["quantity"]),
                        remarks=line.get("remarks"),
                    )
                )
            await _audit(session, tenant_id, actor_id, "kitchen_issue.create", "kitchen_issue", issue.id)
            await session.commit()
            return await KitchenService._issue_dict(session, tenant_id, issue)

    @staticmethod
    async def post_issue(
        tenant_id: str,
        scope_location_id: str | None,
        actor_id: str | None,
        issue_id: str,
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            issue = (
                await session.execute(
                    select(KitchenIssue).where(
                        KitchenIssue.id == issue_id,
                        KitchenIssue.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if issue is None:
                raise ValueError("ISSUE_NOT_FOUND")
            _scope_location(scope_location_id, issue.from_location_id)
            if issue.status != "DRAFT":
                raise ValueError("ISSUE_ALREADY_POSTED")
            items = (
                await session.execute(
                    select(KitchenIssueItem).where(  # audit-exempt: tenant scope enforced by hostel/store service context
                        KitchenIssueItem.kitchen_issue_id == issue.id
                    )
                )
            ).scalars().all()
            if not items:
                raise ValueError("ISSUE_HAS_NO_ITEMS")
            for item in items:
                ingredient = await _get_ingredient(session, tenant_id, item.ingredient_id)
                base_qty = await _to_base(
                    session, tenant_id, ingredient, Decimal(item.quantity), item.unit_id
                )
                source_batch_number = "DEFAULT"
                if item.batch_id:
                    batch = (
                        await session.execute(
                            select(KitchenStockBatch).where(
                                KitchenStockBatch.id == item.batch_id,
                                KitchenStockBatch.institution_id == tenant_id,
                                KitchenStockBatch.stock_location_id == issue.from_location_id,
                            )
                        )
                    ).scalar_one_or_none()
                    if batch is None:
                        raise ValueError("BATCH_NOT_FOUND")
                    source_batch_number = batch.batch_number
                await _deduct(
                    session,
                    tenant_id,
                    issue.from_location_id,
                    ingredient,
                    base_qty,
                    "ISSUE_OUT",
                    "kitchen_issue",
                    issue.id,
                    actor_id,
                    batch_id=item.batch_id,
                    remarks=issue.notes,
                )
                await _add(
                    session,
                    tenant_id,
                    issue.to_location_id,
                    ingredient,
                    base_qty,
                    "ISSUE_IN",
                    "kitchen_issue",
                    issue.id,
                    actor_id,
                    batch_number=source_batch_number,
                    remarks=issue.notes,
                )
            issue.status = "POSTED"
            issue.posted_by = actor_id
            issue.posted_at = _now()
            await _audit(session, tenant_id, actor_id, "kitchen_issue.post", "kitchen_issue", issue.id)
            await session.commit()
            return await KitchenService._issue_dict(session, tenant_id, issue)

    # ── Consumption and wastage ─────────────────────────────────────────────

    @staticmethod
    async def _consumption_dict(session, tenant_id: str, row: KitchenConsumption) -> dict:
        items = (
            await session.execute(
                select(KitchenConsumptionItem, Ingredient, Unit)  # audit-exempt: tenant scope enforced by hostel/store service context
                .join(Ingredient, Ingredient.id == KitchenConsumptionItem.ingredient_id)
                .join(Unit, Unit.id == KitchenConsumptionItem.unit_id)
                .where(KitchenConsumptionItem.kitchen_consumption_id == row.id)
            )
        ).all()
        return {
            "id": row.id,
            "hostel_id": row.hostel_id,
            "consumption_date": row.consumption_date.isoformat(),
            "meal_type": row.meal_type,
            "stock_location_id": row.stock_location_id,
            "status": row.status,
            "notes": row.notes,
            "posted_at": row.posted_at.isoformat() if row.posted_at else None,
            "items": [
                {
                    "id": item.id,
                    "ingredient_id": item.ingredient_id,
                    "ingredient_name": ingredient.name,
                    "unit_id": item.unit_id,
                    "unit_code": unit.code,
                    "batch_id": item.batch_id,
                    "quantity": _f(item.quantity),
                }
                for item, ingredient, unit in items
            ],
        }

    @staticmethod
    async def list_consumption(
        tenant_id: str, scope_location_id: str | None, scope_hostel_id: str | None
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = select(KitchenConsumption).where(
                KitchenConsumption.institution_id == tenant_id
            )
            if scope_location_id:
                stmt = stmt.where(KitchenConsumption.stock_location_id == scope_location_id)
            if scope_hostel_id:
                stmt = stmt.where(KitchenConsumption.hostel_id == scope_hostel_id)
            rows = (
                await session.execute(
                    stmt.order_by(
                        KitchenConsumption.consumption_date.desc(),
                        KitchenConsumption.created_at.desc(),
                    )
                )
            ).scalars().all()
            return [await KitchenService._consumption_dict(session, tenant_id, row) for row in rows]

    @staticmethod
    async def create_consumption(
        tenant_id: str,
        scope_location_id: str | None,
        scope_hostel_id: str | None,
        actor_id: str | None,
        data: dict,
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            location_id = _scope_location(
                scope_location_id, data.get("stock_location_id")
            ) or await KitchenService._default_kitchen_location(session, tenant_id)
            if not location_id:
                raise ValueError("LOCATION_REQUIRED")
            await _get_location(session, tenant_id, location_id)
            hostel_id = _scope_hostel(scope_hostel_id, data.get("hostel_id"))
            row = KitchenConsumption(
                id=_new_id(),
                institution_id=tenant_id,
                hostel_id=hostel_id,
                consumption_date=data["consumption_date"],
                meal_type=data["meal_type"],
                stock_location_id=location_id,
                status="DRAFT",
                notes=data.get("notes"),
                created_by=actor_id,
            )
            session.add(row)
            await session.flush()
            for line in data["items"]:
                await _get_ingredient(session, tenant_id, line["ingredient_id"])
                await _get_unit(session, tenant_id, line["unit_id"])
                session.add(
                    KitchenConsumptionItem(
                        id=_new_id(),
                        institution_id=tenant_id,
                        kitchen_consumption_id=row.id,
                        ingredient_id=line["ingredient_id"],
                        batch_id=line.get("batch_id"),
                        unit_id=line["unit_id"],
                        quantity=Decimal(line["quantity"]),
                    )
                )
            await _audit(session, tenant_id, actor_id, "consumption.create", "kitchen_consumption", row.id)
            await session.commit()
            return await KitchenService._consumption_dict(session, tenant_id, row)

    @staticmethod
    async def post_consumption(
        tenant_id: str,
        scope_location_id: str | None,
        actor_id: str | None,
        consumption_id: str,
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(KitchenConsumption).where(
                        KitchenConsumption.id == consumption_id,
                        KitchenConsumption.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("CONSUMPTION_NOT_FOUND")
            _scope_location(scope_location_id, row.stock_location_id)
            if row.status != "DRAFT":
                raise ValueError("CONSUMPTION_ALREADY_POSTED")
            items = (
                await session.execute(
                    select(KitchenConsumptionItem).where(  # audit-exempt: tenant scope enforced by hostel/store service context
                        KitchenConsumptionItem.kitchen_consumption_id == row.id
                    )
                )
            ).scalars().all()
            if not items:
                raise ValueError("CONSUMPTION_HAS_NO_ITEMS")
            for item in items:
                ingredient = await _get_ingredient(session, tenant_id, item.ingredient_id)
                base_qty = await _to_base(
                    session, tenant_id, ingredient, Decimal(item.quantity), item.unit_id
                )
                await _deduct(
                    session,
                    tenant_id,
                    row.stock_location_id,
                    ingredient,
                    base_qty,
                    "CONSUMPTION",
                    "kitchen_consumption",
                    row.id,
                    actor_id,
                    batch_id=item.batch_id,
                    remarks=row.notes,
                )
            row.status = "POSTED"
            row.posted_by = actor_id
            row.posted_at = _now()
            await _audit(
                session, tenant_id, actor_id, "consumption.post", "kitchen_consumption", row.id
            )
            await session.commit()
            return await KitchenService._consumption_dict(session, tenant_id, row)

    @staticmethod
    async def _wastage_dict(session, tenant_id: str, row: KitchenWastage) -> dict:
        items = (
            await session.execute(
                select(KitchenWastageItem, Ingredient, Unit)  # audit-exempt: tenant scope enforced by hostel/store service context
                .join(Ingredient, Ingredient.id == KitchenWastageItem.ingredient_id)
                .join(Unit, Unit.id == KitchenWastageItem.unit_id)
                .where(KitchenWastageItem.kitchen_wastage_id == row.id)
            )
        ).all()
        return {
            "id": row.id,
            "hostel_id": row.hostel_id,
            "wastage_date": row.wastage_date.isoformat(),
            "meal_type": row.meal_type,
            "stock_location_id": row.stock_location_id,
            "consumption_id": row.consumption_id,
            "status": row.status,
            "reason": row.reason,
            "notes": row.notes,
            "posted_at": row.posted_at.isoformat() if row.posted_at else None,
            "items": [
                {
                    "id": item.id,
                    "ingredient_id": item.ingredient_id,
                    "ingredient_name": ingredient.name,
                    "unit_id": item.unit_id,
                    "unit_code": unit.code,
                    "batch_id": item.batch_id,
                    "quantity": _f(item.quantity),
                }
                for item, ingredient, unit in items
            ],
        }

    @staticmethod
    async def list_wastage(
        tenant_id: str, scope_location_id: str | None, scope_hostel_id: str | None
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = select(KitchenWastage).where(KitchenWastage.institution_id == tenant_id)
            if scope_location_id:
                stmt = stmt.where(KitchenWastage.stock_location_id == scope_location_id)
            if scope_hostel_id:
                stmt = stmt.where(KitchenWastage.hostel_id == scope_hostel_id)
            rows = (
                await session.execute(
                    stmt.order_by(KitchenWastage.wastage_date.desc(), KitchenWastage.created_at.desc())
                )
            ).scalars().all()
            return [await KitchenService._wastage_dict(session, tenant_id, row) for row in rows]

    @staticmethod
    async def create_wastage(
        tenant_id: str,
        scope_location_id: str | None,
        scope_hostel_id: str | None,
        actor_id: str | None,
        data: dict,
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            location_id = _scope_location(
                scope_location_id, data.get("stock_location_id")
            ) or await KitchenService._default_kitchen_location(session, tenant_id)
            if not location_id:
                raise ValueError("LOCATION_REQUIRED")
            await _get_location(session, tenant_id, location_id)
            hostel_id = _scope_hostel(scope_hostel_id, data.get("hostel_id"))
            consumption_id = data.get("consumption_id")
            if consumption_id:
                consumption = (
                    await session.execute(
                        select(KitchenConsumption).where(
                            KitchenConsumption.id == consumption_id,
                            KitchenConsumption.institution_id == tenant_id,
                        )
                    )
                ).scalar_one_or_none()
                if consumption is None:
                    raise ValueError("CONSUMPTION_NOT_FOUND")
                # The consumption posting already deducted the full consumed
                # quantity. A linked wastage row is therefore recorded as
                # posted without a second stock movement.
                status = "POSTED"
                posted_at = _now()
            else:
                status = "DRAFT"
                posted_at = None
            row = KitchenWastage(
                id=_new_id(),
                institution_id=tenant_id,
                hostel_id=hostel_id,
                wastage_date=data["wastage_date"],
                meal_type=data["meal_type"],
                stock_location_id=location_id,
                consumption_id=consumption_id,
                status=status,
                reason=data.get("reason", "PREPARATION"),
                notes=data.get("notes"),
                created_by=actor_id,
                posted_by=actor_id if consumption_id else None,
                posted_at=posted_at,
            )
            session.add(row)
            await session.flush()
            for line in data["items"]:
                await _get_ingredient(session, tenant_id, line["ingredient_id"])
                await _get_unit(session, tenant_id, line["unit_id"])
                session.add(
                    KitchenWastageItem(
                        id=_new_id(),
                        institution_id=tenant_id,
                        kitchen_wastage_id=row.id,
                        ingredient_id=line["ingredient_id"],
                        batch_id=line.get("batch_id"),
                        unit_id=line["unit_id"],
                        quantity=Decimal(line["quantity"]),
                    )
                )
            await _audit(session, tenant_id, actor_id, "wastage.create", "kitchen_wastage", row.id)
            await session.commit()
            return await KitchenService._wastage_dict(session, tenant_id, row)

    @staticmethod
    async def post_wastage(
        tenant_id: str,
        scope_location_id: str | None,
        actor_id: str | None,
        wastage_id: str,
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            row = (
                await session.execute(
                    select(KitchenWastage).where(
                        KitchenWastage.id == wastage_id,
                        KitchenWastage.institution_id == tenant_id,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                raise ValueError("WASTAGE_NOT_FOUND")
            _scope_location(scope_location_id, row.stock_location_id)
            if row.consumption_id:
                raise ValueError("LINKED_WASTAGE_ALREADY_POSTED")
            if row.status == "POSTED":
                raise ValueError("WASTAGE_ALREADY_POSTED")
            items = (
                await session.execute(
                    select(KitchenWastageItem).where(  # audit-exempt: tenant scope enforced by hostel/store service context
                        KitchenWastageItem.kitchen_wastage_id == row.id
                    )
                )
            ).scalars().all()
            if not items:
                raise ValueError("WASTAGE_HAS_NO_ITEMS")
            for item in items:
                ingredient = await _get_ingredient(session, tenant_id, item.ingredient_id)
                base_qty = await _to_base(
                    session, tenant_id, ingredient, Decimal(item.quantity), item.unit_id
                )
                await _deduct(
                    session,
                    tenant_id,
                    row.stock_location_id,
                    ingredient,
                    base_qty,
                    "WASTAGE",
                    "kitchen_wastage",
                    row.id,
                    actor_id,
                    batch_id=item.batch_id,
                    remarks=row.reason,
                )
            row.status = "POSTED"
            row.posted_by = actor_id
            row.posted_at = _now()
            await _audit(session, tenant_id, actor_id, "wastage.post", "kitchen_wastage", row.id)
            await session.commit()
            return await KitchenService._wastage_dict(session, tenant_id, row)

    # ── Whole-day snack planning and reports ───────────────────────────────

    @staticmethod
    async def plan_day(
        tenant_id: str,
        scope_hostel_id: str | None,
        scope_location_id: str | None,
        actor_id: str | None,
        data: dict,
    ) -> dict:
        """Create/update plans for every requested session on one date."""
        factory = get_session_factory()
        hostel_id = _scope_hostel(scope_hostel_id, data.get("hostel_id"))
        if not hostel_id:
            raise ValueError("HOSTEL_REQUIRED")

        async with factory() as session:
            await _get_hostel(session, tenant_id, hostel_id)
            active = await _active_session_codes(session, tenant_id)
            await session.commit()
            requested = [code for code in data.get("sessions", []) if code]
            sessions = requested or active
            unknown = [code for code in sessions if code not in active]
            if unknown:
                raise ValueError("MEAL_SESSION_NOT_FOUND")
        await session.close()

        expected_counts: dict[str, int] = data.get("expected_counts", {})
        for code, value in expected_counts.items():
            if value is None:
                continue
            await KitchenService.upsert_meal_count(
                tenant_id,
                scope_hostel_id,
                {
                    "hostel_id": hostel_id,
                    "count_date": data["plan_date"],
                    "meal_type": code,
                    "expected_count": int(value),
                    "status": "DRAFT",
                    "notes": "Set from daily kitchen planning",
                },
            )

        existing = await KitchenService.list_meal_plans(
            tenant_id, scope_hostel_id, data["plan_date"], data["plan_date"], hostel_id, scope_location_id
        )
        by_meal = {row["meal_type"]: row for row in existing}
        results: list[dict] = []
        for code in sessions:
            plan = by_meal.get(code)
            if plan is None:
                plan = await KitchenService.create_meal_plan(
                    tenant_id,
                    scope_hostel_id,
                    scope_location_id,
                    actor_id,
                    {
                        "hostel_id": hostel_id,
                        "stock_location_id": data.get("stock_location_id"),
                        "plan_date": data["plan_date"],
                        "meal_type": code,
                        "expected_count": expected_counts.get(code),
                    },
                )
            elif code in expected_counts and plan["status"] == "DRAFT":
                plan = await KitchenService.update_meal_plan(
                    tenant_id, scope_hostel_id, actor_id, plan["id"],
                    {"expected_count": int(expected_counts[code])},
                )

            if data.get("apply_menus", True) and plan["status"] == "DRAFT" and not plan.get("items"):
                try:
                    plan = await KitchenService.apply_menu_to_plan(
                        tenant_id, scope_hostel_id, actor_id, plan["id"]
                    )
                except ValueError as exc:
                    if str(exc) not in ("MENU_NOT_FOUND", "MENU_EMPTY"):
                        raise
            if data.get("generate_requirements", True) and plan["status"] == "DRAFT":
                try:
                    await KitchenService.generate_requirements(
                        tenant_id, scope_hostel_id, actor_id, plan["id"]
                    )
                except ValueError as exc:
                    if str(exc) not in ("PLAN_HAS_NO_ITEMS", "EXPECTED_COUNT_REQUIRED"):
                        raise
            results.append(await KitchenService.get_meal_plan(tenant_id, plan["id"]))
        return {
            "plan_date": data["plan_date"].isoformat(),
            "hostel_id": hostel_id,
            "plans": results,
        }

    @staticmethod
    def _report_period(value: date, granularity: str) -> str:
        if granularity == "weekly":
            iso = value.isocalendar()
            return f"{iso.year}-W{iso.week:02d}"
        if granularity == "monthly":
            return value.strftime("%Y-%m")
        return value.isoformat()

    @staticmethod
    async def snack_report(
        tenant_id: str,
        scope_hostel_id: str | None,
        date_from: date,
        date_to: date,
        granularity: str = "daily",
        session: str | None = None,
        snack_item: str | None = None,
    ) -> list[dict]:
        """Snack requirements, consumption, wastage and cost from real records."""
        if date_from > date_to:
            raise ValueError("INVALID_DATE_RANGE")
        factory = get_session_factory()
        buckets: dict[tuple, dict] = {}

        def bucket(period: str, code: str, item: str, ingredient_id: str, ingredient_name: str, unit_code: str) -> dict:
            key = (period, code, item, ingredient_id)
            return buckets.setdefault(
                key,
                {
                    "period": period,
                    "meal_type": code,
                    "snack_item": item,
                    "ingredient_id": ingredient_id,
                    "ingredient_name": ingredient_name,
                    "unit_code": unit_code,
                    "expected_count": 0,
                    "confirmed_count": 0,
                    "required_qty": 0.0,
                    "shortage_qty": 0.0,
                    "consumed_qty": 0.0,
                    "wastage_qty": 0.0,
                    "estimated_cost": 0.0,
                    "plan_status": "DRAFT",
                },
            )

        async with factory() as session_db:
            plan_stmt = (
                select(MealPlan)
                .where(
                    MealPlan.institution_id == tenant_id,
                    MealPlan.meal_type.in_(SNACK_MEAL_TYPES),
                    MealPlan.plan_date >= date_from,
                    MealPlan.plan_date <= date_to,
                )
            )
            if scope_hostel_id:
                plan_stmt = plan_stmt.where(MealPlan.hostel_id == scope_hostel_id)
            plans = (await session_db.execute(plan_stmt)).scalars().all()

            for plan in plans:
                period = KitchenService._report_period(plan.plan_date, granularity)
                items = await KitchenService._plan_items(session_db, tenant_id, plan.id)
                requirements = await KitchenService._plan_requirements(session_db, tenant_id, plan.id)
                count = (
                    await session_db.execute(
                        select(DailyMealCount).where(
                            DailyMealCount.institution_id == tenant_id,
                            DailyMealCount.hostel_id == plan.hostel_id,
                            DailyMealCount.count_date == plan.plan_date,
                            DailyMealCount.meal_type == plan.meal_type,
                        )
                    )
                ).scalar_one_or_none()
                counts = {
                    "expected": count.confirmed_count if count and count.confirmed_count is not None else (count.expected_count if count else plan.expected_count),
                    "confirmed": count.confirmed_count if count else None,
                }
                for item in items:
                    item_name = item.get("recipe_name") or "Snack"
                    if session and session != plan.meal_type:
                        continue
                    if snack_item and snack_item.lower() not in item_name.lower():
                        continue
                    # Every snack row carries the session headcount so the
                    # expected-versus-actual report is meaningful per snack.
                    for requirement in requirements:
                        calculation = requirement.get("calculation") or {}
                        sources = [
                            source for source in calculation.get("sources", [])
                            if source.get("recipe_id") == item.get("recipe_id")
                        ]
                        if not sources:
                            continue
                        total_servings = sum(float(s.get("servings") or 0) for s in sources)
                        weight = float(sources[0].get("servings") or 0) / total_servings if total_servings else 1.0
                        row = bucket(
                            period, plan.meal_type, item_name,
                            requirement["ingredient_id"],
                            requirement.get("ingredient_name") or requirement["ingredient_id"],
                            requirement.get("unit_code") or "",
                        )
                        row["expected_count"] = int(counts["expected"] or 0)
                        row["confirmed_count"] = int(counts["confirmed"] or 0)
                        row["required_qty"] += float(requirement["required_qty"]) * weight
                        row["shortage_qty"] += float(requirement["shortage_qty"]) * weight
                        row["plan_status"] = plan.status

            # Consumption and wastage are session-level documents. Attribute
            # them to snack items by each item's planned serving weight.
            for model, item_model, item_fk, date_field, target in (
                (
                    KitchenConsumption,
                    KitchenConsumptionItem,
                    KitchenConsumptionItem.kitchen_consumption_id,
                    KitchenConsumption.consumption_date,
                    "consumed_qty",
                ),
                (
                    KitchenWastage,
                    KitchenWastageItem,
                    KitchenWastageItem.kitchen_wastage_id,
                    KitchenWastage.wastage_date,
                    "wastage_qty",
                ),
            ):
                stmt = (
                    select(model, item_model, Ingredient, Unit)
                    .join(item_model, item_fk == model.id)
                    .join(Ingredient, Ingredient.id == item_model.ingredient_id)
                    .join(Unit, Unit.id == item_model.unit_id)
                    .where(
                        model.institution_id == tenant_id,
                        model.meal_type.in_(SNACK_MEAL_TYPES),
                        model.status == "POSTED",
                        date_field >= date_from,
                        date_field <= date_to,
                    )
                )
                if scope_hostel_id:
                    stmt = stmt.where(model.hostel_id == scope_hostel_id)
                rows = (await session_db.execute(stmt)).all()
                for document, line, ingredient, unit in rows:
                    if session and session != document.meal_type:
                        continue
                    doc_date = document.consumption_date if model is KitchenConsumption else document.wastage_date
                    period = KitchenService._report_period(doc_date, granularity)
                    matching = [
                        (key, value) for key, value in buckets.items()
                        if key[0] == period and key[1] == document.meal_type and key[3] == line.ingredient_id
                    ]
                    if not matching:
                        matching = [((period, document.meal_type, "Unplanned snack", line.ingredient_id), None)]
                    weight = 1.0 / len(matching)
                    for key, _ in matching:
                        row = bucket(
                            key[0], key[1], key[2], line.ingredient_id, ingredient.name, unit.code
                        )
                        row[target] += float(line.quantity) * weight

            cost_rows = await session_db.execute(
                select(Ingredient.id, Ingredient.standard_cost).where(
                    Ingredient.institution_id == tenant_id
                )
            )
            costs = {row[0]: float(row[1] or 0) for row in cost_rows.all()}

        for row in buckets.values():
            row["estimated_cost"] = round(row["required_qty"] * costs.get(row["ingredient_id"], 0.0), 4)
            for key in ("required_qty", "shortage_qty", "consumed_qty", "wastage_qty"):
                row[key] = round(row[key], 4)
        return sorted(
            buckets.values(),
            key=lambda row: (row["period"], row["meal_type"], row["snack_item"], row["ingredient_name"]),
        )

    # ── Dashboard and reports ───────────────────────────────────────────────

    @staticmethod
    async def dashboard(
        tenant_id: str, scope_hostel_id: str | None, scope_location_id: str | None
    ) -> dict:
        factory = get_session_factory()
        async with factory() as session:
            today = tenant_today()
            member_stmt = select(func.count(HostelMember.id)).where(
                HostelMember.institution_id == tenant_id,
                HostelMember.is_active.is_(True),
            )
            if scope_hostel_id:
                member_stmt = member_stmt.where(HostelMember.hostel_id == scope_hostel_id)
            active_members = (await session.execute(member_stmt)).scalar_one()

            count_stmt = select(DailyMealCount).where(
                DailyMealCount.institution_id == tenant_id,
                DailyMealCount.count_date == today,
            )
            if scope_hostel_id:
                count_stmt = count_stmt.where(DailyMealCount.hostel_id == scope_hostel_id)
            counts = (await session.execute(count_stmt)).scalars().all()

            plan_stmt = select(func.count(MealPlan.id)).where(
                MealPlan.institution_id == tenant_id, MealPlan.plan_date == today
            )
            if scope_hostel_id:
                plan_stmt = plan_stmt.where(MealPlan.hostel_id == scope_hostel_id)
            plans_today = (await session.execute(plan_stmt)).scalar_one()

            pending_stmt = select(func.count(PurchasePlan.id)).where(
                PurchasePlan.institution_id == tenant_id,
                PurchasePlan.status.in_(("DRAFT", "SUBMITTED")),
            )
            if scope_hostel_id:
                pending_stmt = pending_stmt.where(PurchasePlan.hostel_id == scope_hostel_id)
            pending_purchase_plans = (await session.execute(pending_stmt)).scalar_one()

            value_stmt = select(
                func.coalesce(func.sum(KitchenStockBalance.quantity * KitchenStockBalance.average_cost), 0)
            ).where(KitchenStockBalance.institution_id == tenant_id)
            if scope_location_id:
                value_stmt = value_stmt.where(
                    KitchenStockBalance.stock_location_id == scope_location_id
                )
            stock_value = (await session.execute(value_stmt)).scalar_one()

            shortage_stmt = select(func.count(MealPlanRequirement.id)).where(
                MealPlanRequirement.institution_id == tenant_id,
                MealPlanRequirement.shortage_qty > 0,
            )
            if scope_hostel_id:
                shortage_stmt = (
                    select(func.count(MealPlanRequirement.id))
                    .join(MealPlan, MealPlan.id == MealPlanRequirement.meal_plan_id)
                    .where(
                        MealPlanRequirement.institution_id == tenant_id,
                        MealPlanRequirement.shortage_qty > 0,
                        MealPlan.hostel_id == scope_hostel_id,
                    )
                )
            shortages = (await session.execute(shortage_stmt)).scalar_one()

            consumption_stmt = select(
                func.coalesce(func.sum(KitchenConsumptionItem.quantity), 0)
            ).join(
                KitchenConsumption,
                KitchenConsumption.id == KitchenConsumptionItem.kitchen_consumption_id,
            ).where(
                KitchenConsumption.institution_id == tenant_id,
                KitchenConsumption.consumption_date == today,
                KitchenConsumption.status == "POSTED",
            )
            if scope_location_id:
                consumption_stmt = consumption_stmt.where(
                    KitchenConsumption.stock_location_id == scope_location_id
                )
            consumed_today = (await session.execute(consumption_stmt)).scalar_one()

            wastage_stmt = select(
                func.coalesce(func.sum(KitchenWastageItem.quantity), 0)
            ).join(
                KitchenWastage,
                KitchenWastage.id == KitchenWastageItem.kitchen_wastage_id,
            ).where(
                KitchenWastage.institution_id == tenant_id,
                KitchenWastage.wastage_date == today,
                KitchenWastage.status == "POSTED",
            )
            if scope_location_id:
                wastage_stmt = wastage_stmt.where(
                    KitchenWastage.stock_location_id == scope_location_id
                )
            wasted_today = (await session.execute(wastage_stmt)).scalar_one()

            # Snack-specific dashboard data. All of it comes from the same
            # counts, plans, requirements and consumption documents as meals.
            tomorrow = today + timedelta(days=1)
            snack_sessions: list[dict] = []
            for code in await _active_session_codes(session, tenant_id):
                if code not in SNACK_MEAL_TYPES:
                    continue
                count_row = next((row for row in counts if row.meal_type == code), None)
                plan_row = (
                    await session.execute(
                        select(MealPlan).where(
                            MealPlan.institution_id == tenant_id,
                            MealPlan.plan_date == today,
                            MealPlan.meal_type == code,
                            *([MealPlan.hostel_id == scope_hostel_id] if scope_hostel_id else []),
                        )
                    )
                ).scalar_one_or_none()
                snack_sessions.append({
                    "meal_type": code,
                    "expected_count": count_row.expected_count if count_row else (plan_row.expected_count if plan_row else 0),
                    "confirmed_count": (
                        count_row.confirmed_count
                        if count_row and count_row.confirmed_count is not None
                        else (plan_row.expected_count if plan_row else 0)
                    ),
                    "plan_status": plan_row.status if plan_row else None,
                })

            async def _snack_menu(for_date: date) -> list[dict]:
                stmt = (
                    select(MealPlan, MealPlanItem, Recipe)
                    .join(MealPlanItem, MealPlanItem.meal_plan_id == MealPlan.id)
                    .join(Recipe, Recipe.id == MealPlanItem.recipe_id)
                    .where(
                        MealPlan.institution_id == tenant_id,
                        MealPlan.plan_date == for_date,
                        MealPlan.meal_type.in_(SNACK_MEAL_TYPES),
                    )
                )
                if scope_hostel_id:
                    stmt = stmt.where(MealPlan.hostel_id == scope_hostel_id)
                rows = (await session.execute(stmt.order_by(MealPlan.meal_type, MealPlanItem.display_order))).all()
                return [
                    {
                        "meal_type": plan.meal_type,
                        "recipe_id": recipe.id,
                        "snack_item": recipe.name,
                        "servings_override": _f(item.servings_override) if item.servings_override else None,
                    }
                    for plan, item, recipe in rows
                ]

            req_stmt = (
                select(MealPlanRequirement, Ingredient, Unit, MealPlan)
                .join(Ingredient, Ingredient.id == MealPlanRequirement.ingredient_id)
                .join(Unit, Unit.id == MealPlanRequirement.unit_id)
                .join(MealPlan, MealPlan.id == MealPlanRequirement.meal_plan_id)
                .where(
                    MealPlanRequirement.institution_id == tenant_id,
                    MealPlan.plan_date == today,
                    MealPlan.meal_type.in_(SNACK_MEAL_TYPES),
                )
            )
            if scope_hostel_id:
                req_stmt = req_stmt.where(MealPlan.hostel_id == scope_hostel_id)
            req_rows = (await session.execute(req_stmt)).all()
            snack_requirements = [
                {
                    "meal_type": plan.meal_type,
                    "ingredient_id": ingredient.id,
                    "ingredient_name": ingredient.name,
                    "unit_code": unit.code,
                    "required_qty": _f(requirement.required_qty),
                    "available_qty": _f(requirement.available_qty),
                    "shortage_qty": _f(requirement.shortage_qty),
                }
                for requirement, ingredient, unit, plan in req_rows
            ]

            snack_consumption_stmt = select(
                func.coalesce(func.sum(KitchenConsumptionItem.quantity), 0)
            ).join(
                KitchenConsumption,
                KitchenConsumption.id == KitchenConsumptionItem.kitchen_consumption_id,
            ).where(
                KitchenConsumption.institution_id == tenant_id,
                KitchenConsumption.consumption_date == today,
                KitchenConsumption.meal_type.in_(SNACK_MEAL_TYPES),
                KitchenConsumption.status == "POSTED",
            )
            if scope_hostel_id:
                snack_consumption_stmt = snack_consumption_stmt.where(
                    KitchenConsumption.hostel_id == scope_hostel_id
                )
            if scope_location_id:
                snack_consumption_stmt = snack_consumption_stmt.where(
                    KitchenConsumption.stock_location_id == scope_location_id
                )
            snack_consumed = (await session.execute(snack_consumption_stmt)).scalar_one()

            return {
                "active_members": active_members,
                "meal_counts_today": [_count_dict(row) for row in counts],
                "plans_today": plans_today,
                "pending_purchase_plans": pending_purchase_plans,
                "stock_value": _f(stock_value),
                "shortage_lines": shortages,
                "consumed_today_qty": _f(consumed_today),
                "wasted_today_qty": _f(wasted_today),
                "snack_sessions": snack_sessions,
                "todays_snack_menu": await _snack_menu(today),
                "tomorrows_snack_menu": await _snack_menu(tomorrow),
                "snack_requirements": snack_requirements,
                "snack_consumption_today_qty": _f(snack_consumed),
            }

    @staticmethod
    async def consumption_report(
        tenant_id: str,
        scope_hostel_id: str | None,
        date_from: date,
        date_to: date,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                select(
                    KitchenConsumption.consumption_date,
                    KitchenConsumption.meal_type,
                    Ingredient.id,
                    Ingredient.name,
                    Unit.code,
                    func.sum(KitchenConsumptionItem.quantity),
                )
                .join(
                    KitchenConsumptionItem,
                    KitchenConsumptionItem.kitchen_consumption_id == KitchenConsumption.id,
                )
                .join(Ingredient, Ingredient.id == KitchenConsumptionItem.ingredient_id)
                .join(Unit, Unit.id == KitchenConsumptionItem.unit_id)
                .where(
                    KitchenConsumption.institution_id == tenant_id,
                    KitchenConsumption.status == "POSTED",
                    KitchenConsumption.consumption_date >= date_from,
                    KitchenConsumption.consumption_date <= date_to,
                )
            )
            if scope_hostel_id:
                stmt = stmt.where(KitchenConsumption.hostel_id == scope_hostel_id)
            rows = (
                await session.execute(
                    stmt.group_by(
                        KitchenConsumption.consumption_date,
                        KitchenConsumption.meal_type,
                        Ingredient.id,
                        Ingredient.name,
                        Unit.code,
                    ).order_by(
                        KitchenConsumption.consumption_date,
                        KitchenConsumption.meal_type,
                        Ingredient.name,
                    )
                )
            ).all()
            return [
                {
                    "date": row[0].isoformat(),
                    "meal_type": row[1],
                    "ingredient_id": row[2],
                    "ingredient_name": row[3],
                    "unit_code": row[4],
                    "quantity": _f(row[5]),
                }
                for row in rows
            ]

    @staticmethod
    async def wastage_report(
        tenant_id: str,
        scope_hostel_id: str | None,
        date_from: date,
        date_to: date,
    ) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            stmt = (
                select(
                    KitchenWastage.wastage_date,
                    KitchenWastage.meal_type,
                    KitchenWastage.reason,
                    Ingredient.id,
                    Ingredient.name,
                    Unit.code,
                    func.sum(KitchenWastageItem.quantity),
                )
                .join(KitchenWastageItem, KitchenWastageItem.kitchen_wastage_id == KitchenWastage.id)
                .join(Ingredient, Ingredient.id == KitchenWastageItem.ingredient_id)
                .join(Unit, Unit.id == KitchenWastageItem.unit_id)
                .where(
                    KitchenWastage.institution_id == tenant_id,
                    KitchenWastage.status == "POSTED",
                    KitchenWastage.wastage_date >= date_from,
                    KitchenWastage.wastage_date <= date_to,
                )
            )
            if scope_hostel_id:
                stmt = stmt.where(KitchenWastage.hostel_id == scope_hostel_id)
            rows = (
                await session.execute(
                    stmt.group_by(
                        KitchenWastage.wastage_date,
                        KitchenWastage.meal_type,
                        KitchenWastage.reason,
                        Ingredient.id,
                        Ingredient.name,
                        Unit.code,
                    ).order_by(KitchenWastage.wastage_date, Ingredient.name)
                )
            ).all()
            return [
                {
                    "date": row[0].isoformat(),
                    "meal_type": row[1],
                    "reason": row[2],
                    "ingredient_id": row[3],
                    "ingredient_name": row[4],
                    "unit_code": row[5],
                    "quantity": _f(row[6]),
                }
                for row in rows
            ]

    @staticmethod
    async def stock_report(
        tenant_id: str, scope_location_id: str | None
    ) -> list[dict]:
        rows = await KitchenService.list_stock(tenant_id, scope_location_id)
        summary: dict[str, dict] = {}
        for row in rows:
            key = row["ingredient_id"]
            bucket = summary.setdefault(
                key,
                {
                    "ingredient_id": row["ingredient_id"],
                    "ingredient_name": row["ingredient_name"],
                    "unit_code": row["unit_code"],
                    "quantity": 0.0,
                    "value": 0.0,
                    "reorder_level": row["reorder_level"],
                },
            )
            bucket["quantity"] += row["quantity"]
            bucket["value"] += row["stock_value"]
        return list(summary.values())

    @staticmethod
    async def list_audit_events(tenant_id: str, limit: int = 100) -> list[dict]:
        factory = get_session_factory()
        async with factory() as session:
            rows = (
                await session.execute(
                    select(KitchenAuditEvent)
                    .where(KitchenAuditEvent.institution_id == tenant_id)
                    .order_by(KitchenAuditEvent.created_at.desc())
                    .limit(limit)
                )
            ).scalars().all()
            return [
                {
                    "id": row.id,
                    "action": row.action,
                    "entity_type": row.entity_type,
                    "entity_id": row.entity_id,
                    "actor_id": row.actor_id,
                    "before_data": row.before_data,
                    "after_data": row.after_data,
                    "created_at": row.created_at.isoformat(),
                }
                for row in rows
            ]

