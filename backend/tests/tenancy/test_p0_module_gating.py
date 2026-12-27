"""P0 zero-optional-by-default provisioning and fail-closed module gates."""

from datetime import UTC, datetime

import pytest

from app.core.tenancy.entitlements import (
    Module,
    assert_module,
    effective_modules,
    spec,
)
from app.core.tenancy.errors import ModuleNotEnabledError
from app.models.institution_module import InstitutionModule
from app.modules.me.router import NAVIGATION, _nav_permitted
from app.modules.platform import organization_service, service


@pytest.mark.asyncio
async def test_default_provisioning_enables_only_admin_console():
    from tests.tenancy.test_platform import _session

    _, factory = await _session()
    async with factory() as session:
        await service.create_institution(
            session, name="Zero Default School", slug="zero-default",
            timezone="Asia/Kolkata", actor_id="ops", actor_email="ops@x.com",
        )
        rows = (
            await session.execute(
                service.select(InstitutionModule).where(
                    InstitutionModule.institution_id == "zero-default"
                )
            )
        ).scalars().all()
        assert {r.module_code for r in rows} == {"admin_console"}
        assert {r.module_code for r in rows if r.enabled} == {"admin_console"}

        # The fail-closed guard returns 403 MODULE_NOT_ENABLED on paid modules.
        assert effective_modules(
            [(r.module_code, r.enabled, r.expires_at, r.access_mode) for r in rows],
            now=datetime.now(UTC),
        ) == frozenset({Module.ADMIN_CONSOLE})
        for paid in (
            Module.FEES, Module.ADMISSIONS, Module.EXAMINATIONS,
            Module.ACCOUNTS, Module.STORES, Module.EMPLOYEES,
            Module.HOSTEL_SEATS, Module.KITCHEN_INVENTORY, Module.TRANSPORT,
            Module.SMARTBOARD, Module.STUDENT_EXPENSES,
        ):
            with pytest.raises(ModuleNotEnabledError):
                assert_module(frozenset({Module.ADMIN_CONSOLE}), paid)


@pytest.mark.asyncio
async def test_org_unit_defaults_to_admin_console_only():
    from app.models.organization import Organization
    from tests.tenancy.test_platform import _session

    _, factory = await _session()
    async with factory() as session:
        session.add(
            Organization(id="org_zero", name="Zero Group", slug="zero-group", status="active")
        )
        await session.flush()
        result = await organization_service.create_institution_under_organization(
            session, organization_id="org_zero", name="Zero Wing", slug="zero-wing",
            timezone="Asia/Kolkata", plan=None, modules=None,
            unit_type="academic", institution_type="k12",
            actor_id="ops", actor_email="ops@x.com",
        )
        assert result["unit_type"] == "academic"
        rows = (
            await session.execute(
                service.select(InstitutionModule).where(
                    InstitutionModule.institution_id == "zero-wing"
                )
            )
        ).scalars().all()
        assert {r.module_code for r in rows if r.enabled} == {"admin_console"}


@pytest.mark.asyncio
async def test_set_module_flips_guard_403_to_allowed_and_back():
    from tests.tenancy.test_platform import _session

    _, factory = await _session()
    async with factory() as session:
        await service.create_institution(
            session, name="Toggle School", slug="toggle-school",
            timezone="Asia/Kolkata", actor_id="ops", actor_email="ops@x.com",
        )
        # Explicit plan honoured when Super Admin asks for one.
        await service.set_module(
            session, institution_id="toggle-school", module_code="fees",
            enabled=True, with_dependencies=True,
            actor_id="ops", actor_email="ops@x.com",
        )
        await session.commit()

        async def _granted():
            rows = (
                await session.execute(
                    service.select(
                        InstitutionModule.module_code,
                        InstitutionModule.enabled,
                        InstitutionModule.expires_at,
                        InstitutionModule.access_mode,
                    ).where(InstitutionModule.institution_id == "toggle-school")
                )
            ).all()
            return effective_modules(rows, now=datetime.now(UTC))

        assert_module(await _granted(), Module.FEES)
        await service.set_module(
            session, institution_id="toggle-school", module_code="fees",
            enabled=False, actor_id="ops", actor_email="ops@x.com",
        )
        await session.commit()
        with pytest.raises(ModuleNotEnabledError):
            assert_module(await _granted(), Module.FEES)


def test_nav_permitted_fails_closed_with_empty_modules():
    for entry in NAVIGATION:
        if entry.get("module"):
            assert _nav_permitted(
                entry, modules=set(), permissions=set(),
                capability_denied=set(), axis="academic",
            ) is False, entry["route"]
    core = {"routes": ["/dashboard/academic", "/dashboard/academic/access"]}
    assert all(n.get("module") is None for n in NAVIGATION if n["route"] in core["routes"])


def test_paid_navigation_entries_carry_their_module_key():
    paid = {
        "/dashboard/academic/employees": "employees",
        "/dashboard/academic/exam-sessions": "examinations",
        "/dashboard/academic/transport": "transport",
        "/dashboard/hostel": "hostel_seats",
        "/dashboard/kitchen": "kitchen_inventory",
    }
    by_route = {n["route"]: n for n in NAVIGATION}
    for route, module in paid.items():
        assert by_route[route]["module"] == module
    for entry in NAVIGATION:
        if entry.get("module"):
            assert spec(Module(entry["module"])).status.name == "SHIPPING"
