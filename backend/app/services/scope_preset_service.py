"""Onboarding presets for the organizational engine.

A preset is a seed, never a code path: it creates a starter tree, composable
bundles and a root assignment. The engine that enforces them is identical for
every institution — only the seeded shape differs. Re-applying a preset is
idempotent and never deletes existing units or bundles.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy.capabilities import ALL_CAPABILITIES

PRESETS: dict[str, dict[str, Any]] = {
    "single_admin_school": {
        "label": "Single-Admin School",
        "units": [("root", "Institution", "root", None)],
        "bundles": {
            "root_administrator": ("Root Administrator", [c.value for c in ALL_CAPABILITIES]),
        },
        "root_bundle": "root_administrator",
    },
    "departmental_college": {
        "label": "Departmental College",
        "units": [
            ("root", "Institution", "root", None),
            ("cs", "Computer Science Department", "department", "root"),
            ("commerce", "Commerce Department", "department", "root"),
            ("exam", "Examination Branch", "wing", "root"),
        ],
        "bundles": {
            "root_administrator": ("Root Administrator", [c.value for c in ALL_CAPABILITIES]),
            "department_head": (
                "Department Head",
                [
                    "timetable.publish", "timetable.view", "attendance.view",
                    "faculty.view", "student.view", "report.view", "leave.approve",
                    "session.create",
                ],
            ),
            "exam_controller": (
                "Exam Controller",
                ["exams.schedule", "exams.view", "report.export", "report.view"],
            ),
        },
        "root_bundle": "root_administrator",
        "extra_assignments": [
            ("cs", "department_head"),
            ("commerce", "department_head"),
            ("exam", "exam_controller"),
        ],
    },
    "multi_campus_university": {
        "label": "Multi-Campus University",
        "units": [
            ("root", "University Group", "root", None),
            ("eng_campus", "Engineering Campus", "campus", "root"),
            ("eng_cs", "Computer Science Department", "department", "eng_campus"),
            ("pharm_campus", "Pharmacy Campus", "campus", "root"),
            ("exam", "Central Examination Branch", "wing", "root"),
        ],
        "bundles": {
            "root_administrator": ("Root Administrator", [c.value for c in ALL_CAPABILITIES]),
            "campus_director": (
                "Campus Director",
                [
                    "attendance.view", "faculty.view", "student.view", "report.view",
                    "timetable.view", "leave.approve",
                ],
            ),
            "department_head": (
                "Department Head",
                [
                    "timetable.publish", "timetable.view", "attendance.view",
                    "faculty.view", "student.view", "report.view", "leave.approve",
                ],
            ),
            "exam_controller": (
                "Exam Controller",
                ["exams.schedule", "exams.view", "report.export"],
            ),
        },
        "root_bundle": "root_administrator",
        "extra_assignments": [
            ("eng_campus", "campus_director"),
            ("eng_cs", "department_head"),
            ("pharm_campus", "campus_director"),
            ("exam", "exam_controller"),
        ],
    },
}


def list_presets() -> list[dict[str, Any]]:
    return [{"code": code, "label": spec["label"]} for code, spec in PRESETS.items()]


async def apply_preset(
    session: AsyncSession,
    *,
    institution_id: str,
    preset: str,
    root_admin_user_id: str,
) -> dict[str, Any]:
    """Seed the tree, bundles and root binding. Idempotent."""
    from app.models.org_structure import ScopeAssignment, ScopeNode, RoleBundle

    spec = PRESETS.get(preset)
    if spec is None:
        raise ValueError(f"unknown preset: {preset}")

    unit_ids: dict[str, str] = {}
    for code, name, kind, parent_code in spec["units"]:
        existing = (
            await session.execute(
                select(ScopeNode).where(
                    ScopeNode.institution_id == institution_id, ScopeNode.code == code
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            existing = ScopeNode(
                id=f"ou_{uuid.uuid4().hex[:20]}",
                institution_id=institution_id,
                parent_id=unit_ids.get(parent_code) if parent_code else None,
                code=code,
                name=name,
                kind=kind,
            )
            session.add(existing)
        unit_ids[code] = existing.id

    bundle_ids: dict[str, str] = {}
    for code, (name, capabilities) in spec["bundles"].items():
        existing = (
            await session.execute(
                select(RoleBundle).where(
                    RoleBundle.institution_id == institution_id, RoleBundle.code == code
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            existing = RoleBundle(
                id=f"rb_{uuid.uuid4().hex[:20]}",
                institution_id=institution_id,
                code=code,
                name=name,
                capabilities_json=json.dumps(capabilities),
                is_system=True,
            )
            session.add(existing)
        bundle_ids[code] = existing.id

    assignments: list[tuple[str, str]] = [("root", spec["root_bundle"])]
    assignments.extend(spec.get("extra_assignments", []))
    for unit_code, bundle_code in assignments:
        existing = (
            await session.execute(
                select(ScopeAssignment).where(
                    ScopeAssignment.institution_id == institution_id,
                    ScopeAssignment.scope_node_id == unit_ids[unit_code],
                    ScopeAssignment.bundle_id == bundle_ids[bundle_code],
                    ScopeAssignment.user_id == root_admin_user_id,
                )
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                ScopeAssignment(
                    id=f"oa_{uuid.uuid4().hex[:20]}",
                    institution_id=institution_id,
                    user_id=root_admin_user_id,
                    scope_node_id=unit_ids[unit_code],
                    bundle_id=bundle_ids[bundle_code],
                    inherit=True,
                )
            )
    await session.flush()
    return {
        "institution_id": institution_id,
        "preset": preset,
        "units": len(unit_ids),
        "bundles": len(bundle_ids),
        "root_admin_user_id": root_admin_user_id,
    }


__all__ = ["PRESETS", "apply_preset", "list_presets"]
