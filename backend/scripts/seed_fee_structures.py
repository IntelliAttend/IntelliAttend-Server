"""Idempotent dev/test seed for fee structures used by Admissions BPT.

Run from the repo root:

    cd backend
    ../.venv/bin/python -m scripts.seed_fee_structures

It creates (or skips) a small fee catalogue and three named structures for
tenant ``mrcet``. It is safe to run repeatedly and is NOT an Alembic
migration; no schema changes are made.
"""

from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy import select

from app.core.config import settings
from app.core.database import get_session_factory
from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context
from app.models.fee import FeeFirm, FeeHead, FeeStructure
from app.services.fee_service import FeeService, FeeStateError

TENANT = "mrcet"
FIRM = {"code": "QA-TUI", "name": "QA Tuition", "description": "Disposable QA fee firm"}
HEADS = [
    {"firm_code": FIRM["code"], "code": "QA-TUITION", "name": "QA Tuition Fee", "recurrence": "term"},
    {"firm_code": FIRM["code"], "code": "QA-LAB", "name": "QA Laboratory Fee", "recurrence": "term"},
    {"firm_code": FIRM["code"], "code": "QA-LIBRARY", "name": "QA Library Fee", "recurrence": "once"},
]
STRUCTURES = [
    {
        "code": "QA-2026-UG-STD",
        "name": "QA 2026-27 UG Standard",
        "academic_year": "2026-27",
        "lines": [
            {"head_code": "QA-TUITION", "amount": 30000.0},
            {"head_code": "QA-LAB", "amount": 5000.0},
            {"head_code": "QA-LIBRARY", "amount": 1000.0},
        ],
    },
    {
        "code": "QA-2026-UG-HON",
        "name": "QA 2026-27 UG Honours",
        "academic_year": "2026-27",
        "lines": [
            {"head_code": "QA-TUITION", "amount": 35000.0},
            {"head_code": "QA-LAB", "amount": 7500.0},
            {"head_code": "QA-LIBRARY", "amount": 1000.0},
        ],
    },
    {
        "code": "QA-2026-PG-STD",
        "name": "QA 2026-27 PG Standard",
        "academic_year": "2026-27",
        "lines": [
            {"head_code": "QA-TUITION", "amount": 40000.0},
            {"head_code": "QA-LAB", "amount": 6000.0},
            {"head_code": "QA-LIBRARY", "amount": 1500.0},
        ],
    },
]


async def _exists(session: Any, model: Any, code: str) -> bool:
    return (
        await session.execute(select(model.id).where(model.code == code))
    ).scalar_one_or_none() is not None


async def main() -> None:
    set_tenant_context(TenantContext(tenant_id=TENANT, user_id="qa-seed", role="admin"))
    try:
        factory = get_session_factory()
        async with factory() as session:
            if not await _exists(session, FeeFirm, FIRM["code"]):
                await FeeService._create_firm_in(session, **FIRM)
                print(f"created firm {FIRM['code']}")
            for head in HEADS:
                if not await _exists(session, FeeHead, head["code"]):
                    await FeeService._create_head_in(
                        session,
                        firm_code=head["firm_code"],
                        code=head["code"],
                        name=head["name"],
                        recurrence=head["recurrence"],
                        is_mandatory=True,
                    )
                    print(f"created head {head['code']}")
            for structure in STRUCTURES:
                if await _exists(session, FeeStructure, structure["code"]):
                    print(f"exists structure {structure['code']}")
                    continue
                await FeeService._create_structure_in(
                    session,
                    code=structure["code"],
                    name=structure["name"],
                    lines=structure["lines"],
                    programme_id=None,
                    campus_id=None,
                    academic_year=structure["academic_year"],
                )
                print(f"created structure {structure['code']}")
            await session.commit()
    finally:
        clear_tenant_context()
    print(f"fee structure seed complete for {TENANT}")


if __name__ == "__main__":
    asyncio.run(main())
