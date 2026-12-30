"""Contextual access — one role + scope per email, assigned by the institution.

Proof points for Phase 0:
  - the two new modules exist in the catalog and are commercially gated
  - warden/store_keeper capabilities are module-masked and fail closed
  - the database enforces one active assignment per email and valid scopes
  - cross-tenant scope ids are rejected, and a contextual assignment wins over
    the legacy ``users.role`` in the me/capabilities projection
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.tenancy.capabilities import Capability, resolve_capabilities
from app.core.tenancy.entitlements import Module, ModuleStatus, parse_module, spec
from app.models import (
    Base,
    Hostel,
    Institution,
    InstitutionModule,
    InstitutionRole,
    InstitutionRolePermission,
    RoleCapability,
    StockLocation,
    User,
    UserCapabilityOverride,
    UserCampus,
    UserRole,
    UserRoleAssignment,
)

_TENANT_A = "tenant_a"
_TENANT_B = "tenant_b"
_ALL_MODULES = frozenset(
    {
        Module.ATTENDANCE_CORE,
        Module.ADMIN_CONSOLE,
        Module.KITCHEN_INVENTORY,
        Module.HOSTEL_SEATS,
    }
)


def test_new_modules_are_shipping_and_require_admin_console() -> None:
    for module in (Module.KITCHEN_INVENTORY, Module.HOSTEL_SEATS):
        assert parse_module(module.value) is module
        assert spec(module).status is ModuleStatus.SHIPPING
        assert Module.ADMIN_CONSOLE in spec(module).requires


def test_capabilities_are_module_masked_and_fail_closed() -> None:
    warden = resolve_capabilities(
        template="departmental", persona="warden", modules=_ALL_MODULES
    )
    assert Capability.HOSTEL_VIEW in warden
    assert Capability.HOSTEL_ALLOCATE in warden
    assert Capability.HOSTEL_PLAN_MANAGE in warden
    assert Capability.HOSTEL_PLAN_PURCHASE in warden
    assert Capability.ATTENDANCE_MARK in warden
    assert Capability.HOSTEL_GUEST_MANAGE in warden
    assert Capability.HOSTEL_BED_AVAILABILITY_APPROVE not in warden
    assert Capability.KITCHEN_VIEW not in warden
    assert Capability.KITCHEN_MEMBER_MANAGE not in warden
    assert Capability.KITCHEN_REPORT_VIEW not in warden
    assert Capability.KITCHEN_STOCK_POST not in warden
    assert Capability.KITCHEN_PURCHASE_MANAGE not in warden

    keeper = resolve_capabilities(
        template="departmental", persona="store_keeper", modules=_ALL_MODULES
    )
    assert Capability.KITCHEN_VIEW in keeper
    assert Capability.KITCHEN_STOCK_POST in keeper
    assert Capability.KITCHEN_PURCHASE_MANAGE in keeper
    assert Capability.HOSTEL_VIEW not in keeper

    hostel_admin = resolve_capabilities(
        template="departmental", persona="hostel_admin", modules=_ALL_MODULES
    )
    assert Capability.HOSTEL_VIEW in hostel_admin
    assert Capability.HOSTEL_PLAN_MANAGE in hostel_admin
    assert Capability.HOSTEL_BED_AVAILABILITY_APPROVE in hostel_admin
    assert Capability.KITCHEN_VIEW not in hostel_admin

    admin = resolve_capabilities(
        template="departmental", persona="admin", modules=_ALL_MODULES
    )
    assert Capability.KITCHEN_VIEW in admin
    assert Capability.KITCHEN_PLAN_APPROVE in admin
    assert Capability.HOSTEL_VIEW in admin

    no_modules = resolve_capabilities(
        template="departmental", persona="warden", modules=frozenset()
    )
    assert no_modules == frozenset()
    assert (
        resolve_capabilities(
            template="departmental", persona="not_a_persona", modules=_ALL_MODULES
        )
        == frozenset()
    )


@pytest.mark.parametrize(
    ("persona", "hostel_id", "location_id", "error"),
    [
        ("warden", None, None, "HOSTEL_REQUIRED"),
        ("warden", "h1", "s1", "SCOPE_CONFLICT"),
        ("hostel_admin", None, None, "HOSTEL_REQUIRED"),
        ("hostel_admin", "h1", "s1", "SCOPE_CONFLICT"),
        ("store_keeper", None, None, "LOCATION_REQUIRED"),
        ("store_keeper", "h1", "s1", "SCOPE_CONFLICT"),
        ("faculty", "h1", None, "SCOPE_NOT_ALLOWED"),
        ("not_a_persona", None, None, "INVALID_PERSONA"),
    ],
)
def test_assignment_validation_rejects_invalid_scopes(
    persona: str, hostel_id: str | None, location_id: str | None, error: str
) -> None:
    from app.modules.access.service import _validate

    with pytest.raises(ValueError, match=error):
        _validate(persona, hostel_id, location_id)


@pytest.fixture
async def access_db(monkeypatch):
    """Isolated in-memory DB so these tests never touch the dev PostgreSQL."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [
        Institution.__table__,
        User.__table__,
        Hostel.__table__,
        StockLocation.__table__,
        InstitutionModule.__table__,
        RoleCapability.__table__,
        InstitutionRole.__table__,
        InstitutionRolePermission.__table__,
        UserCapabilityOverride.__table__,
        UserCampus.__table__,
        UserRole.__table__,
        UserRoleAssignment.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables)

    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(
        "app.modules.access.service.get_session_factory", lambda: factory
    )

    async with factory() as session:
        session.add_all(
            [
                Institution(id=_TENANT_A, name="Tenant A", slug="tenant-a"),
                Institution(id=_TENANT_B, name="Tenant B", slug="tenant-b"),
            ]
        )
        for code in (
            Module.ATTENDANCE_CORE,
            Module.ADMIN_CONSOLE,
            Module.KITCHEN_INVENTORY,
            Module.HOSTEL_SEATS,
        ):
            session.add(
                InstitutionModule(
                    institution_id=_TENANT_A,
                    module_code=code.value,
                    enabled=True,
                    expires_at=None,
                    activated_at=datetime.now(UTC),
                )
            )
        await session.commit()

    yield factory

    await engine.dispose()


async def test_db_enforces_one_active_assignment_and_valid_scopes(access_db) -> None:
    async with access_db() as session:
        session.add_all(
            [
                User(id="warden@a", institution_id=_TENANT_A, email="warden@a", role="faculty", name="W"),
                Hostel(id="h1", institution_id=_TENANT_A, name="Hostel 1", code="H1"),
                StockLocation(id="s1", institution_id=_TENANT_A, name="Store", code="S1"),
            ]
        )
        await session.commit()

        session.add(
            UserRoleAssignment(
                institution_id=_TENANT_A,
                user_id="warden@a",
                persona="warden",
                hostel_id="h1",
            )
        )
        await session.commit()

        session.add(
            UserRoleAssignment(
                institution_id=_TENANT_A,
                user_id="warden@a",
                persona="faculty",
            )
        )
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()

        session.add(
            UserRoleAssignment(
                institution_id=_TENANT_A,
                user_id="warden@a",
                persona="warden",
                hostel_id=None,
                is_active=False,
            )
        )
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()

        session.add(
            UserRoleAssignment(
                institution_id=_TENANT_A,
                user_id="warden@a",
                persona="store_keeper",
                hostel_id="h1",
                stock_location_id="s1",
                is_active=False,
            )
        )
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()


async def test_cross_tenant_scope_is_rejected_and_lists_are_isolated(access_db) -> None:
    from app.modules.access.service import AccessService

    async with access_db() as session:
        session.add_all(
            [
                User(id="keeper@a", institution_id=_TENANT_A, email="keeper@a", role="faculty", name="K"),
                StockLocation(id="s1", institution_id=_TENANT_A, name="Store A", code="S1"),
                StockLocation(id="s2", institution_id=_TENANT_B, name="Store B", code="S2"),
            ]
        )
        await session.commit()

    with pytest.raises(ValueError, match="LOCATION_NOT_FOUND"):
        await AccessService.create_assignment(
            _TENANT_A,
            {"user_id": "keeper@a", "persona": "store_keeper", "stock_location_id": "s2"},
            granted_by=None,
        )

    result = await AccessService.create_assignment(
        _TENANT_A,
        {"user_id": "keeper@a", "persona": "store_keeper", "stock_location_id": "s1"},
        granted_by=None,
    )
    assert result["persona"] == "store_keeper"

    assert await AccessService.list_assignments(_TENANT_B) == []
    assert len(await AccessService.list_assignments(_TENANT_A)) == 1


async def test_contextual_assignment_wins_over_legacy_role(access_db) -> None:
    from app.modules.access.service import AccessService

    async with access_db() as session:
        session.add_all(
            [
                User(id="staff@a", institution_id=_TENANT_A, email="staff@a", role="faculty", name="S"),
                Hostel(id="h1", institution_id=_TENANT_A, name="Hostel 1", code="H1"),
            ]
        )
        await session.commit()

    assignment = await AccessService.create_assignment(
        _TENANT_A,
        {"user_id": "staff@a", "persona": "warden", "hostel_id": "h1"},
        granted_by=None,
    )

    access = await AccessService.my_access(
        _TENANT_A, "staff@a", fallback_persona="faculty"
    )
    assert access["persona"] == "warden"
    assert access["hostel_id"] == "h1"
    assert "hostel.view" in access["capabilities"]
    assert "store.view" not in access["capabilities"]

    await AccessService.deactivate_assignment(_TENANT_A, assignment["id"])
    fallback = await AccessService.my_access(
        _TENANT_A, "staff@a", fallback_persona="faculty"
    )
    assert fallback["persona"] == "faculty"
    assert fallback["hostel_id"] is None
    assert "hostel.view" not in fallback["capabilities"]


async def test_scope_options_are_tenant_scoped(access_db) -> None:
    from app.modules.access.service import AccessService

    async with access_db() as session:
        session.add_all(
            [
                User(id="a@a", institution_id=_TENANT_A, email="a@a", role="admin", name="A", is_active=True),
                User(id="c@c", institution_id=_TENANT_A, email="c@c", role="faculty", name="Warden Candidate", is_active=True),
                User(id="b@b", institution_id=_TENANT_B, email="b@b", role="admin", name="B", is_active=True),
                Hostel(id="h1", institution_id=_TENANT_A, name="Hostel 1", code="H1", is_active=True),
                Hostel(id="h2", institution_id=_TENANT_B, name="Hostel 2", code="H2", is_active=True),
                StockLocation(id="s1", institution_id=_TENANT_A, name="Store A", code="S1", is_active=True),
                StockLocation(id="s2", institution_id=_TENANT_B, name="Store B", code="S2", is_active=True),
            ]
        )
        await session.commit()

    assert [u["id"] for u in await AccessService.list_assignable_users(_TENANT_A)] == ["a@a", "c@c"]
    assert [u["id"] for u in await AccessService.list_assignable_users(_TENANT_A, "Warden")] == ["c@c"]
    assert [u["id"] for u in await AccessService.list_assignable_users(_TENANT_B, "warden")] == []
    assert [h["id"] for h in await AccessService.list_hostels(_TENANT_A)] == ["h1"]
    assert [s["id"] for s in await AccessService.list_stock_locations(_TENANT_A)] == ["s1"]
