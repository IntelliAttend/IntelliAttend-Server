"""Part 2 governance: zero-optional provisioning, module gates, and P0/P1 fixes."""

from __future__ import annotations

import pytest
from fastapi import Depends, FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import main
from app.core.authorization import AuthContext
from app.core.constants import UserRole
from app.core.rbac.permissions import Permission
from app.core.rbac.policies import ROLE_PERMISSIONS
from app.core.tenancy.context import (
    TenantContext,
    clear_tenant_context,
    set_tenant_context,
)
from app.core.tenancy.errors import ModuleNotEnabledError, TenancyError
from app.core.tenant_lifecycle import ONBOARDING_STEPS
from app.models.base import Base
from app.models.institution import Institution
from app.models.institution_domain import InstitutionDomain
from app.models.institution_module import InstitutionModule
from app.models.institution_setting import InstitutionSetting
from app.models.user import User
from app.modules.institution_settings.router import (
    IdentityUpdate,
    update_institution_identity,
)
from app.modules.me.router import (
    NAVIGATION,
    ROUTE_MODULES,
    _nav_permitted,
    my_context,
)
from app.modules.platform import service as platform_service
from app.modules.platform.router import CreateOrgInstitutionBody
from app.modules.platform.schemas import CreateInstitutionRequest
from app.services.planning.grid_service import GridInput, PlanningGridService
from app.services.tenant_lifecycle_service import transition
from app.services.tenant_readiness import evaluate


async def _fresh_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    return engine, factory


def _ctx(**overrides) -> AuthContext:
    base = {
        "uid": "uid-1",
        "user_id": "usr-1",
        "email": "admin@x.test",
        "name": "Admin",
        "role": "admin",
        "institution_id": "inst-x",
    }
    base.update(overrides)
    return AuthContext(**base)


# ── 1. Zero-optional-by-default provisioning ──────────────────────────────


def test_provisioning_schemas_default_to_no_plan():
    assert CreateInstitutionRequest(name="School", slug="school", reason="reason").plan is None
    assert CreateOrgInstitutionBody(name="School", slug="school").plan is None


async def test_create_institution_seeds_only_admin_console_by_default():
    engine, factory = await _fresh_session()
    try:
        async with factory() as session:
            out = await platform_service.create_institution(
                session, name="Garden School", slug="garden",
                timezone="Asia/Kolkata", actor_id="ops1", actor_email="ops@x.com",
            )
            assert out["state"] == "provisioning"
            rows = (
                await session.execute(
                    select(
                        InstitutionModule.module_code,
                        InstitutionModule.enabled,
                        InstitutionModule.access_mode,
                        InstitutionModule.plan_code,
                    ).where(InstitutionModule.institution_id == "garden")
                )
            ).all()
            assert rows == [("admin_console", True, "active", None)]
            inst = await session.get(Institution, "garden")
            assert inst.status == "provisioning"
            domain = await session.scalar(
                select(InstitutionDomain).where(InstitutionDomain.institution_id == "garden")
            )
            assert domain is not None and domain.is_primary
    finally:
        await engine.dispose()


async def test_create_institution_honors_explicit_plan_or_modules():
    engine, factory = await _fresh_session()
    try:
        async with factory() as session:
            await platform_service.create_institution(
                session, name="Planned School", slug="planned",
                timezone="Asia/Kolkata", plan="campus_core",
                actor_id="ops1", actor_email="ops@x.com",
            )
            planned = set(
                (await session.execute(
                    select(InstitutionModule.module_code).where(
                        InstitutionModule.institution_id == "planned",
                        InstitutionModule.enabled.is_(True),
                    )
                )).scalars().all()
            )
            assert {"admin_console", "attendance_core", "fees"} <= planned
            assert "smartboard" not in planned

            await platform_service.create_institution(
                session, name="Selected School", slug="selected",
                timezone="Asia/Kolkata", modules=["id_cards"],
                actor_id="ops1", actor_email="ops@x.com",
            )
            selected = set(
                (await session.execute(
                    select(InstitutionModule.module_code).where(
                        InstitutionModule.institution_id == "selected",
                        InstitutionModule.enabled.is_(True),
                    )
                )).scalars().all()
            )
            assert {"admin_console", "id_cards"} <= selected
            assert "attendance_core" not in selected
            assert "fees" not in selected
            assert "smartboard" not in selected
    finally:
        await engine.dispose()


# ── 2. Module-gating holes fail closed with 403 MODULE_NOT_ENABLED ─────────


def _main_dependencies(router):
    for entry in main.app.routes:
        include = getattr(entry, "include_context", None)
        if include is not None and include.included_router is router:
            return list(include.dependencies or [])
    raise AssertionError(f"{router} is not included in main.app")


@pytest.mark.parametrize(
    ("router_name", "expected_module"),
    [
        ("board_security_router", "smartboard"),
        ("employees_router", "employees"),
        ("student_expenses_portal_users_router", "student_expenses"),
        ("id_cards_router", "id_cards"),
    ],
)
async def test_disabled_module_routes_return_403_module_not_enabled(
    router_name: str, expected_module: str
):
    router = getattr(main, router_name)
    deps = _main_dependencies(router)
    assert deps, f"{router_name} has no router-level dependencies"
    app = FastAPI()
    app.add_exception_handler(TenancyError, main.tenancy_error_handler)
    for dep in deps:
        async def _gate(call=dep.dependency):
            return await call(_ctx())

        app.include_router(router, dependencies=[Depends(_gate)])

    set_tenant_context(TenantContext(tenant_id="inst-x", slug="x", role="admin", modules=frozenset()))
    try:
        get_route = next(
            r for r in router.routes
            if "GET" in (getattr(r, "methods", None) or set()) and "{" not in r.path
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get(get_route.path)
        assert response.status_code == 403
        body = response.json()
        assert body["error_code"] == "MODULE_NOT_ENABLED"
        assert expected_module in body["message"]
    finally:
        clear_tenant_context()


async def test_id_cards_set_config_never_self_activates(db_session):
    from app.modules.id_cards.service import set_config

    db_session.add(Institution(id="inst-cards", name="Cards", slug="cards", status="active"))
    await db_session.flush()
    with pytest.raises(ModuleNotEnabledError) as exc:
        await set_config(db_session, "inst-cards", {})
    assert exc.value.code == "MODULE_NOT_ENABLED"
    assert await db_session.scalar(
        select(InstitutionModule).where(
            InstitutionModule.institution_id == "inst-cards",
            InstitutionModule.module_code == "id_cards",
        )
    ) is None

    db_session.add(
        InstitutionModule(
            institution_id="inst-cards", module_code="id_cards",
            enabled=True, access_mode="active",
        )
    )
    await db_session.flush()
    config = await set_config(db_session, "inst-cards", {})
    assert config is not None


# ── 3. /me/context fail-closed navigation and route_modules ────────────────


def _nav_item(module: str | None) -> dict:
    return {
        "module": module, "capability": None, "axes": ["academic"],
        "perms": [], "any_of_perms": [],
    }


def test_nav_permitted_fails_closed_when_modules_empty():
    assert _nav_permitted(_nav_item("admin_console"), modules=set(),
                          permissions=set(), capability_denied=set(), axis="academic") is False
    assert _nav_permitted(_nav_item("admin_console"), modules={"admin_console"},
                          permissions=set(), capability_denied=set(), axis="academic") is True
    assert _nav_permitted(_nav_item(None), modules=set(),
                          permissions=set(), capability_denied=set(), axis="academic") is True


def test_route_modules_matches_navigation_and_infra_academic_dead_ends_are_gone():
    expected = {n["route"]: n["module"] for n in NAVIGATION if n.get("module")}
    assert ROUTE_MODULES == expected
    for dead_end in (
        "/dashboard/infrastructure/timetable",
        "/dashboard/infrastructure/calendar",
        "/dashboard/infrastructure/exam-sessions",
        "/dashboard/infrastructure/exam-series",
        "/dashboard/infrastructure/slot-definitions",
        "/dashboard/infrastructure/planning-grids",
    ):
        assert dead_end not in {n["route"] for n in NAVIGATION}


async def test_super_admin_context_includes_route_modules():
    ctx = AuthContext(
        uid="uid-sa", user_id="sa", email="sa@x.test", name="SA",
        role="super_admin", institution_id=None,
    )
    body = await my_context(auth=("user", ctx))
    assert body["role"] == "super_admin"
    assert body["route_modules"] == ROUTE_MODULES


# ── 4. Governance P0/P1 ────────────────────────────────────────────────────


async def test_super_admin_activation_needs_only_platform_readiness(db_session):
    db_session.add(
        Institution(id="inst-lean", name="Lean School", slug="lean", status="configuring")
    )
    db_session.add(
        InstitutionDomain(
            id="dom-lean", institution_id="inst-lean", domain="lean.intelliattend.app",
            is_primary=True, tls_status="issued",
        )
    )
    db_session.add(
        InstitutionModule(
            institution_id="inst-lean", module_code="admin_console",
            enabled=True, access_mode="active",
        )
    )
    db_session.add(
        InstitutionSetting(
            institution_id="inst-lean", key="tenant_archetype",
            value="k12_school", scope_type="institution",
        )
    )
    db_session.add(
        User(
            id="usr-lean-admin", institution_id="inst-lean", name="Admin",
            email="admin@lean.test", role="admin", auth_status="active", is_active=True,
            firebase_uid="fb-lean-admin",
        )
    )
    await db_session.flush()

    gate = await evaluate(db_session, "inst-lean")
    assert gate.ready is True, gate.as_dict()["blockers"]
    assert gate.as_dict()["blockers"] == []
    progress = {s.key: s for s in gate.steps}
    for key in ("structure", "time", "people", "timetable", "smoke"):
        assert progress[key].mandatory is False
    for key in ("structure", "time", "timetable", "smoke"):
        assert progress[key].passed is False
    assert all(step.mandatory for step in ONBOARDING_STEPS if step.key in {
        "identity", "modules", "admin_assigned"
    })

    out = await transition(
        db_session, institution_id="inst-lean", action="activate", actor_id="super-admin",
    )
    await db_session.flush()
    assert out["to_state"] == "active"


def test_institution_admin_has_institutional_setup_permissions():
    admin_perms = ROLE_PERMISSIONS[UserRole.ADMIN]
    inst_admin_perms = ROLE_PERMISSIONS[UserRole.INSTITUTION_ADMIN]
    assert inst_admin_perms == admin_perms
    assert Permission.CONFIG_UPDATE in inst_admin_perms
    for platform_only in (Permission.TENANT_CREATE, Permission.TENANT_UPDATE, Permission.TENANT_VIEW):
        assert platform_only not in inst_admin_perms


@pytest.mark.parametrize("role", ["institution_admin", "org_admin", "admin"])
def test_planning_grid_require_admin_is_permission_based(role: str):
    from app.modules.planning.router import _require_admin

    _require_admin(_ctx(role=role, permissions=[Permission.CONFIG_UPDATE.value]))
    with pytest.raises(HTTPException) as exc:
        _require_admin(_ctx(role=role, permissions=[]))
    assert exc.value.status_code == 403


async def test_updating_default_planning_grid_clears_other_defaults(db_session):
    db_session.add(Institution(id="inst-grids", name="Grids", slug="grids", status="active"))
    await db_session.flush()
    svc = PlanningGridService(db_session)
    first = await svc.create_grid("inst-grids", GridInput(code="g1", name="Grid 1", is_default=True))
    second = await svc.create_grid("inst-grids", GridInput(code="g2", name="Grid 2", is_default=False))
    assert first["is_default"] is True

    updated = await svc.update_grid(
        "inst-grids", second["id"], GridInput(code="g2", name="Grid 2", is_default=True)
    )
    assert updated["is_default"] is True
    grids = {g["id"]: g for g in await svc.list_grids("inst-grids")}
    assert grids[first["id"]]["is_default"] is False
    assert grids[second["id"]]["is_default"] is True


class _SessionFactory:
    def __init__(self, session):
        self._session = session

    def __call__(self):
        return self

    async def __aenter__(self):
        return self._session

    async def __aexit__(self, *exc):
        return None


async def test_identity_type_changes_while_configuring_and_locks_once_active(
    db_session, monkeypatch
):
    monkeypatch.setattr(
        "app.modules.institution_settings.router.get_session_factory",
        _SessionFactory(db_session),
    )
    db_session.add(
        Institution(
            id="inst-ident", name="Identity", slug="ident",
            status="configuring", institution_type="k12",
        )
    )
    await db_session.flush()
    ctx = _ctx(institution_id="inst-ident", permissions=[Permission.CONFIG_UPDATE.value])

    set_tenant_context(TenantContext(tenant_id="inst-ident", slug="ident", role="admin"))
    try:
        changed = await update_institution_identity(
            IdentityUpdate(institution_type="college", institution_subtype="engineering"), ctx
        )
        assert changed["institution_type"] == "college"

        inst = await db_session.get(Institution, "inst-ident")
        inst.status = "active"
        await db_session.flush()

        with pytest.raises(HTTPException) as exc:
            await update_institution_identity(IdentityUpdate(institution_type="k12"), ctx)
        assert exc.value.status_code == 409
        assert exc.value.detail == {"error_code": "INSTITUTION_TYPE_LOCKED", "message": "institution_type cannot be changed after activation"}

    finally:
        clear_tenant_context()

    # Platform override path stays intact even for an active tenant.
    await platform_service.update_profile(
        db_session, institution_id="inst-ident",
        fields={"name": "Renamed University"},
        actor_id="super-admin", actor_email="sa@x.test",
    )
    await db_session.flush()
    assert (await db_session.get(Institution, "inst-ident")).name == "Renamed University"
