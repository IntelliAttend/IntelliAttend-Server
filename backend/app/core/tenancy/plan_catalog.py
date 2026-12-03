"""Effective, editable plan definitions.

A plan definition is the single commercial answer to:

* which modules a tenant may activate;
* which resource quotas apply;
* which feature flags are available.

Database rows override the built-in presets. Missing rows fall back to the
preset, so an operator can edit one plan without disturbing the others.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy.entitlements import CATALOG, PLAN_MODULES, Plan
from app.core.tenancy.quotas import PLAN_QUOTAS

DEFAULT_FEATURE_FLAGS: dict[str, bool] = {
    "multi_campus": False,
    "exam_automation": False,
    "custom_roles": False,
    "seat_licensing": False,
}

PLAN_LABELS: dict[str, str] = {
    "campus_core": "Campus Core",
    "smart_campus": "Smart Campus",
    "campus_enterprise": "Campus Enterprise",
}


def builtin_plan(code: str) -> dict[str, Any]:
    """The shipped preset for a canonical plan code."""
    try:
        plan = Plan(code)
    except ValueError:
        return {
            "code": code, "name": PLAN_LABELS.get(code, code), "description": None,
            "modules": [], "quotas": {}, "feature_flags": dict(DEFAULT_FEATURE_FLAGS),
            "is_active": True, "source": "builtin",
        }
    modules = sorted(m.value for m in PLAN_MODULES[plan])
    flags = dict(DEFAULT_FEATURE_FLAGS)
    if plan is Plan.SMART_CAMPUS:
        flags["exam_automation"] = True
    if plan is Plan.CAMPUS_ENTERPRISE:
        flags.update({"multi_campus": True, "exam_automation": True, "custom_roles": True})
    return {
        "code": code,
        "name": PLAN_LABELS[code],
        "description": None,
        "modules": modules,
        "quotas": dict(PLAN_QUOTAS.get(code, {})),
        "feature_flags": flags,
        "is_active": True,
        "source": "builtin",
    }


async def effective_plan(session: AsyncSession, code: str) -> dict[str, Any]:
    """DB definition merged over the built-in preset."""
    from app.models.plan_definition import PlanDefinition

    base = builtin_plan(code)
    row = (
        await session.execute(
            select(PlanDefinition).where(PlanDefinition.code == code)
        )
    ).scalar_one_or_none()
    if row is None:
        return base
    try:
        modules = json.loads(row.modules_json)
    except Exception:
        modules = base["modules"]
    try:
        quotas = json.loads(row.quotas_json)
    except Exception:
        quotas = base["quotas"]
    try:
        flags = json.loads(row.feature_flags_json)
    except Exception:
        flags = base["feature_flags"]
    return {
        **base,
        "name": row.name or base["name"],
        "description": row.description,
        "modules": sorted(set(modules)),
        "quotas": {**base["quotas"], **quotas},
        "feature_flags": {**base["feature_flags"], **flags},
        "is_active": bool(row.is_active),
        "source": "database",
    }


async def all_effective_plans(session: AsyncSession) -> list[dict[str, Any]]:
    return [await effective_plan(session, code.value) for code in Plan]


__all__ = [
    "DEFAULT_FEATURE_FLAGS",
    "all_effective_plans",
    "builtin_plan",
    "effective_plan",
]
