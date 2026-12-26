#!/usr/bin/env python
"""Seed idempotent demo data for Hostel Joining Plans.

Creates the four suggested plans, their items and initial stock for every
active hostel in one institution. Existing rows are never overwritten, so the
script is safe to re-run and safe after an administrator edits a plan.

Usage (run from backend/):
    python -m scripts.seed_hostel_plans --institution mrcet
    python -m scripts.seed_hostel_plans --institution mrcet --verify-only
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from decimal import Decimal

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from sqlalchemy import func, select  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.models.hostel import (  # noqa: E402
    Hostel,
    HostelItem,
    HostelItemInventory,
    HostelPlan,
    HostelPlanItem,
    HostelPlanPurchase,
)

MARKER = "[DEMO-HOSTEL-PLANS]"

# code -> (name, category, unit, initial stock, reorder level)
ITEMS = {
    "BED": ("Bed allocation", "ESSENTIAL", "UNIT", 20, 5),
    "HYGIENE_KIT": ("Basic hygiene kit", "ESSENTIAL", "KIT", 80, 20),
    "HOSTEL_KIT": ("Hostel necessity kit", "ESSENTIAL", "KIT", 80, 20),
    "PILLOW": ("Pillow", "BEDDING", "PIECE", 100, 25),
    "BEDSHEET": ("Bedsheet", "BEDDING", "PIECE", 150, 30),
    "PILLOW_COVER": ("Pillow cover", "BEDDING", "PIECE", 120, 30),
    "SOAP": ("Soap", "PERSONAL_CARE", "PIECE", 300, 50),
    "SHAMPOO": ("Shampoo", "PERSONAL_CARE", "BOTTLE", 200, 40),
    "TOOTHBRUSH": ("Toothbrush", "PERSONAL_CARE", "PIECE", 250, 50),
    "TOOTHPASTE": ("Toothpaste", "PERSONAL_CARE", "TUBE", 250, 50),
}

# code -> (name, description, price, sort_order, {item_code: quantity})
PLANS = {
    "PLAN1": (
        "Complete Hostel Essentials",
        f"{MARKER} Bed allocation, soap and basic personal hygiene items for joining.",
        "499.00",
        1,
        {"BED": 1, "SOAP": 2, "HYGIENE_KIT": 1},
    ),
    "PLAN2": (
        "Bedding Package",
        f"{MARKER} Pillow, bedsheets, pillow covers and bedding accessories.",
        "899.00",
        2,
        {"PILLOW": 1, "BEDSHEET": 2, "PILLOW_COVER": 2},
    ),
    "PLAN3": (
        "Personal Care Package",
        f"{MARKER} Soap, shampoo, toothbrush, toothpaste and personal care essentials.",
        "349.00",
        3,
        {"SOAP": 2, "SHAMPOO": 1, "TOOTHBRUSH": 1, "TOOTHPASTE": 1},
    ),
    "PLAN4": (
        "Complete Hostel Premium Package",
        f"{MARKER} Bedding, personal care and basic hostel necessities in one package.",
        "1499.00",
        4,
        {
            "PILLOW": 1,
            "BEDSHEET": 2,
            "PILLOW_COVER": 2,
            "SOAP": 2,
            "SHAMPOO": 1,
            "TOOTHBRUSH": 1,
            "TOOTHPASTE": 1,
            "HYGIENE_KIT": 1,
            "HOSTEL_KIT": 1,
        },
    ),
}


async def _hostels(institution: str) -> list[Hostel]:
    factory = get_session_factory()
    async with factory() as session:
        rows = (
            await session.execute(
                select(Hostel).where(
                    Hostel.institution_id == institution, Hostel.is_active.is_(True)
                ).order_by(Hostel.name)
            )
        ).scalars().all()
        return list(rows)


async def seed(institution: str) -> dict:
    factory = get_session_factory()
    created = {"items": 0, "inventory": 0, "plans": 0, "plan_items": 0}
    for hostel in await _hostels(institution):
        async with factory() as session:
            item_ids: dict[str, str] = {}
            for code, (name, category, unit, stock, reorder) in ITEMS.items():
                item = (
                    await session.execute(
                        select(HostelItem).where(
                            HostelItem.institution_id == institution,
                            HostelItem.hostel_id == hostel.id,
                            HostelItem.code == code,
                        )
                    )
                ).scalar_one_or_none()
                if item is None:
                    item = HostelItem(
                        institution_id=institution,
                        hostel_id=hostel.id,
                        name=name,
                        code=code,
                        category=category,
                        unit=unit,
                        description=MARKER,
                    )
                    session.add(item)
                    await session.flush()
                    created["items"] += 1
                item_ids[code] = item.id

                inv = (
                    await session.execute(
                        select(HostelItemInventory).where(
                            HostelItemInventory.institution_id == institution,
                            HostelItemInventory.hostel_id == hostel.id,
                            HostelItemInventory.item_id == item.id,
                        )
                    )
                ).scalar_one_or_none()
                if inv is None:
                    session.add(
                        HostelItemInventory(
                            institution_id=institution,
                            hostel_id=hostel.id,
                            item_id=item.id,
                            quantity_on_hand=stock,
                            reorder_level=reorder,
                        )
                    )
                    created["inventory"] += 1

            for code, (name, description, price, sort_order, quantities) in PLANS.items():
                plan = (
                    await session.execute(
                        select(HostelPlan).where(
                            HostelPlan.institution_id == institution,
                            HostelPlan.hostel_id == hostel.id,
                            HostelPlan.code == code,
                        )
                    )
                ).scalar_one_or_none()
                if plan is None:
                    plan = HostelPlan(
                        institution_id=institution,
                        hostel_id=hostel.id,
                        name=name,
                        code=code,
                        description=description,
                        price=Decimal(price),
                        sort_order=sort_order,
                        is_active=True,
                    )
                    session.add(plan)
                    await session.flush()
                    created["plans"] += 1
                    for item_code, quantity in quantities.items():
                        session.add(
                            HostelPlanItem(
                                institution_id=institution,
                                hostel_id=hostel.id,
                                plan_id=plan.id,
                                item_id=item_ids[item_code],
                                quantity=quantity,
                            )
                        )
                        created["plan_items"] += 1
            await session.commit()
    return created


async def verify(institution: str) -> dict:
    factory = get_session_factory()
    async with factory() as session:
        counts = {}
        for table, label in (
            (HostelItem, "items"),
            (HostelItemInventory, "inventory"),
            (HostelPlan, "plans"),
            (HostelPlanItem, "plan_items"),
            (HostelPlanPurchase, "purchases"),
        ):
            counts[label] = (
                await session.execute(
                    select(func.count()).select_from(table).where(table.institution_id == institution)
                )
            ).scalar_one()
        counts["hostels"] = (
            await session.execute(
                select(func.count()).select_from(Hostel).where(Hostel.institution_id == institution)
            )
        ).scalar_one()
        return counts


async def main_async(institution: str, verify_only: bool) -> None:
    if verify_only:
        print(json.dumps({"institution": institution, "totals": await verify(institution)}, indent=2))
        return
    created = await seed(institution)
    print(
        json.dumps(
            {"institution": institution, "created_this_run": created, "totals": await verify(institution)},
            indent=2,
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--institution", default="mrcet")
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    asyncio.run(main_async(args.institution, args.verify_only))


if __name__ == "__main__":
    main()
