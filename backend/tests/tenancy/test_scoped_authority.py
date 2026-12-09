"""Scoped, composable authority — the engine behind the two-plane model.

Covers the critical cases from the architecture spec:

* cross-tenant node ids deny;
* top-down inheritance, no upward/sibling inheritance;
* deny by default and the subscription ceiling;
* one person, two bindings, two different scopes;
* delegation ceiling and onboarding presets.
"""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import select

from app.core.tenancy.scoped import (
    can_grant,
    effective_capabilities,
    scoped_can,
    subtree,
    unit_chain,
)

pytestmark = pytest.mark.asyncio


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


async def _institution(session, slug: str) -> str:
    from app.models.institution import Institution

    session.add(Institution(id=slug, slug=slug, name=f"Test {slug}", timezone="UTC", status="active"))
    await session.flush()
    return slug


async def _user(session, institution_id: str) -> str:
    from app.models.user import User

    uid = _id("usr")
    session.add(
        User(
            id=uid, institution_id=institution_id, email=f"{uid}@example.com",
            name=uid, role="faculty", auth_status="active", is_active=True,
            firebase_uid=uid,
        )
    )
    await session.flush()
    return uid


async def _unit(session, institution_id: str, code: str, parent_id: str | None = None) -> str:
    from app.models.org_structure import ScopeNode

    uid = _id("sn")
    session.add(
        ScopeNode(
            id=uid, institution_id=institution_id, parent_id=parent_id,
            code=code, name=code, kind="node",
        )
    )
    await session.flush()
    return uid


async def _bundle(session, institution_id: str, code: str, caps: list[str]) -> str:
    from app.models.org_structure import RoleBundle

    bid = _id("rb")
    session.add(
        RoleBundle(
            id=bid, institution_id=institution_id, code=code, name=code,
            capabilities_json=json.dumps(caps), is_system=False,
        )
    )
    await session.flush()
    return bid


async def _assign(session, institution_id: str, user_id: str, unit_id: str, bundle_id: str, inherit: bool = True) -> None:
    from app.models.org_structure import ScopeAssignment

    session.add(
        ScopeAssignment(
            id=_id("sa"), institution_id=institution_id, user_id=user_id,
            scope_node_id=unit_id, bundle_id=bundle_id, inherit=inherit,
        )
    )
    await session.flush()


async def _buy_all_modules(session, institution_id: str) -> None:
    from datetime import UTC, datetime

    from app.core.tenancy.entitlements import CATALOG
    from app.models.institution_module import InstitutionModule

    for module in CATALOG:
        session.add(
            InstitutionModule(
                institution_id=institution_id,
                module_code=module.value, enabled=True,
                expires_at=None,
            )
        )
    await session.flush()


async def test_unknown_or_foreign_node_denies(db_session):
    inst = await _institution(db_session, "inst-a")
    await _institution(db_session, "inst-b")
    foreign = await _unit(db_session, "inst-b", "foreign")

    assert await unit_chain(db_session, inst, foreign) == []
    assert await subtree(db_session, inst, foreign) == []
    assert await effective_capabilities(
        db_session, institution_id=inst, user_id="nobody", unit_id=foreign
    ) == frozenset()


async def test_deny_by_default(db_session):
    inst = await _institution(db_session, "inst-deny")
    await _buy_all_modules(db_session, inst)
    user = await _user(db_session, inst)
    root = await _unit(db_session, inst, "root")

    assert await scoped_can(
        db_session, institution_id=inst, user_id=user,
        unit_id=root, capability="report.view",
    ) is False


async def test_top_down_inheritance_and_no_upward(db_session):
    inst = await _institution(db_session, "inst-tree")
    await _buy_all_modules(db_session, inst)
    user = await _user(db_session, inst)
    root = await _unit(db_session, inst, "root")
    cs = await _unit(db_session, inst, "cs", root)
    lab = await _unit(db_session, inst, "cs-lab", cs)
    commerce = await _unit(db_session, inst, "commerce", root)

    bundle = await _bundle(db_session, inst, "hod", ["timetable.publish", "report.view"])
    await _assign(db_session, inst, user, cs, bundle)

    assert await scoped_can(db_session, institution_id=inst, user_id=user, unit_id=cs, capability="timetable.publish")
    assert await scoped_can(db_session, institution_id=inst, user_id=user, unit_id=lab, capability="timetable.publish")
    assert not await scoped_can(db_session, institution_id=inst, user_id=user, unit_id=commerce, capability="timetable.publish")
    assert not await scoped_can(db_session, institution_id=inst, user_id=user, unit_id=root, capability="timetable.publish")


async def test_non_inheriting_binding_stays_at_its_node(db_session):
    inst = await _institution(db_session, "inst-local")
    await _buy_all_modules(db_session, inst)
    user = await _user(db_session, inst)
    root = await _unit(db_session, inst, "root")
    wing = await _unit(db_session, inst, "exam", root)
    child = await _unit(db_session, inst, "exam-desk", wing)

    bundle = await _bundle(db_session, inst, "exam-only", ["exams.schedule"])
    await _assign(db_session, inst, user, wing, bundle, inherit=False)

    assert await scoped_can(db_session, institution_id=inst, user_id=user, unit_id=wing, capability="exams.schedule")
    assert not await scoped_can(db_session, institution_id=inst, user_id=user, unit_id=child, capability="exams.schedule")


async def test_subscription_ceiling_applies_at_scope(db_session):
    inst = await _institution(db_session, "inst-plan")
    from datetime import UTC, datetime

    from app.models.institution_module import InstitutionModule

    session = db_session
    session.add_all(
        [
            InstitutionModule(
                institution_id=inst, module_code="admin_console",
                enabled=True, expires_at=None,
            ),
            InstitutionModule(
                institution_id=inst, module_code="attendance_core",
                enabled=True, expires_at=None,
            ),
        ]
    )
    await session.flush()
    user = await _user(db_session, inst)
    root = await _unit(db_session, inst, "root")
    bundle = await _bundle(db_session, inst, "all", ["report.view", "fees.view"])
    await _assign(db_session, inst, user, root, bundle)

    assert await scoped_can(db_session, institution_id=inst, user_id=user, unit_id=root, capability="report.view")
    assert not await scoped_can(db_session, institution_id=inst, user_id=user, unit_id=root, capability="fees.view")


async def test_multi_membership_context_switch(db_session):
    inst = await _institution(db_session, "inst-multi")
    await _buy_all_modules(db_session, inst)
    user = await _user(db_session, inst)
    root = await _unit(db_session, inst, "root")
    cs = await _unit(db_session, inst, "cs", root)
    commerce = await _unit(db_session, inst, "commerce", root)

    cs_bundle = await _bundle(db_session, inst, "cs-hod", ["timetable.publish"])
    com_bundle = await _bundle(db_session, inst, "com-hod", ["fees.view"])
    await _assign(db_session, inst, user, cs, cs_bundle)
    await _assign(db_session, inst, user, commerce, com_bundle)

    assert await scoped_can(db_session, institution_id=inst, user_id=user, unit_id=cs, capability="timetable.publish")
    assert not await scoped_can(db_session, institution_id=inst, user_id=user, unit_id=cs, capability="fees.view")
    assert await scoped_can(db_session, institution_id=inst, user_id=user, unit_id=commerce, capability="fees.view")
    assert not await scoped_can(db_session, institution_id=inst, user_id=user, unit_id=commerce, capability="timetable.publish")


async def test_delegation_ceiling(db_session):
    inst = await _institution(db_session, "inst-delegate")
    await _buy_all_modules(db_session, inst)
    grantor = await _user(db_session, inst)
    root = await _unit(db_session, inst, "root")
    limited = await _bundle(db_session, inst, "limited", ["report.view"])
    await _assign(db_session, inst, grantor, root, limited)

    assert await can_grant(db_session, institution_id=inst, grantor_id=grantor, target_unit_id=root, capability="report.view")
    assert not await can_grant(db_session, institution_id=inst, grantor_id=grantor, target_unit_id=root, capability="user.manage")


async def test_quota_denies_one_past_the_limit(db_session):
    from fastapi import HTTPException

    from app.core.tenancy.quotas import check_quota
    from app.models.institution_module import InstitutionModule

    inst = await _institution(db_session, "inst-quota")
    session = db_session
    session.add(
        InstitutionModule(
            institution_id=inst, module_code="campus_core_plan",
            enabled=True, expires_at=None,
        )
    )
    from app.models.plan_definition import PlanDefinition

    # An operator-edited quota of one seat must be enforced.
    session.add(
        PlanDefinition(
            code="campus_core", name="Core",
            modules_json="[]", quotas_json='{"staff_seats": 1}',
            feature_flags_json="{}",
        )
    )
    await session.flush()
    await _user(db_session, inst)
    with pytest.raises(HTTPException) as exc:
        await check_quota(session, inst, "staff_seats")
    assert exc.value.detail["error_code"] == "QUOTA_EXCEEDED"


async def test_scope_node_delete_refuses_when_children_exist(db_session):
    from fastapi import HTTPException

    from app.modules.platform.service import delete_scope_node

    inst = await _institution(db_session, "inst-orphan")
    root = await _unit(db_session, inst, "root")
    child = await _unit(db_session, inst, "child", root)
    with pytest.raises(HTTPException) as exc:
        await delete_scope_node(
            db_session, institution_id=inst, unit_id=root,
            actor_id="actor", actor_email=None,
        )
    assert exc.value.status_code in (404, 409)

    # The empty leaf can be deleted safely.
    out = await delete_scope_node(
        db_session, institution_id=inst, unit_id=child,
        actor_id="actor", actor_email=None,
    )
    assert out["deleted"] is True


async def test_resource_scope_follows_the_active_node(db_session):
    from app.core.tenancy.scoped import scoped_resources
    from app.models.org_structure import ScopeNode

    inst = await _institution(db_session, "inst-resource")
    # Real department rows so the typed FKs can be satisfied.
    from app.models.department import Department
    for dept_id in ("dept-cs", "dept-commerce"):
        db_session.add(Department(id=dept_id, institution_id=inst, name=dept_id))
    await db_session.flush()
    root = await _unit(db_session, inst, "root")
    cs = await _unit(db_session, inst, "cs", root)
    commerce = await _unit(db_session, inst, "commerce", root)
    cs_row = await db_session.get(ScopeNode, cs)
    commerce_row = await db_session.get(ScopeNode, commerce)
    cs_row.department_id = "dept-cs"
    commerce_row.department_id = "dept-commerce"

    user = await _user(db_session, inst)
    bundle = await _bundle(db_session, inst, "hod", ["faculty.view"])
    await _assign(db_session, inst, user, cs, bundle)
    await db_session.flush()

    unrestricted, resources = await scoped_resources(db_session, inst, user, cs)
    assert unrestricted is False
    assert resources == {"dept-cs"}
    assert "dept-commerce" not in resources

    # A root binding makes the whole institution visible.
    await _assign(db_session, inst, user, root, bundle)
    await db_session.flush()
    unrestricted, _ = await scoped_resources(db_session, inst, user, commerce)
    assert unrestricted is True


async def test_plan_definitions_are_editable(db_session):
    from app.modules.platform.service import list_plans, save_plan

    plans = await list_plans(db_session)
    assert len(plans) == 3
    assert all(p["source"] == "builtin" for p in plans)

    out = await save_plan(
        db_session, code="campus_core", name="Core Custom",
        description="Operator edited", modules=["attendance_core", "fees"],
        quotas={"staff_seats": 7}, feature_flags={"exam_automation": True},
        is_active=True, actor_id="actor", actor_email=None,
    )
    assert out["modules"] == ["attendance_core", "fees"]
    assert out["feature_flags"]["exam_automation"] is True

    plans2 = {p["code"]: p for p in await list_plans(db_session)}
    assert plans2["campus_core"]["source"] == "database"
    assert plans2["campus_core"]["name"] == "Core Custom"
    assert plans2["campus_core"]["quotas"]["staff_seats"] == 7
    assert plans2["campus_core"]["shipping"] == ["attendance_core", "fees"]


async def test_presets_small_school_vs_college(db_session):
    from app.services.scope_preset_service import apply_preset

    inst = await _institution(db_session, "inst-presets")
    await _buy_all_modules(db_session, inst)
    principal = await _user(db_session, inst)

    small = await apply_preset(
        db_session, institution_id=inst, preset="single_admin_school",
        root_admin_user_id=principal,
    )
    assert small["units"] == 1
    root = (await db_session.execute(select(__import__("app.models.org_structure", fromlist=["ScopeNode"]).ScopeNode))).scalars().first()

    assert await scoped_can(
        db_session, institution_id=inst, user_id=principal,
        unit_id=root.id, capability="fees.view",
    )

    college = await apply_preset(
        db_session, institution_id=inst, preset="departmental_college",
        root_admin_user_id=principal,
    )
    assert college["units"] == 4

