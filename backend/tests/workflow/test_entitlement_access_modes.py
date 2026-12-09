"""Step 3: three-state module entitlements and atomic version bumps."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.core.tenancy.entitlements import (
    Module,
    effective_access_modes,
    effective_modules,
)
from app.core.tenancy.errors import ModuleDisabledError, ModuleReadOnlyError
from app.core.tenancy.versioning import bump_entitlement_version

BACKEND = Path(__file__).resolve().parents[2]


def test_effective_modules_includes_grace_but_excludes_disabled():
    now = datetime.now(UTC)
    rows = [
        ("attendance_core", True, None, "active"),
        ("transport", True, None, "active"),
        ("fees", True, None, "grace_read_only"),
        ("hostel", False, None, "disabled"),
    ]
    codes = {str(m) for m in effective_modules(rows, now=now)}
    # transport depends on attendance_core, so it is pruned; fees has no dep.
    assert "fees" in codes
    assert "hostel" not in codes
    modes = effective_access_modes(rows, now=now)
    assert modes["fees"] == "grace_read_only"
    assert modes.get("hostel") is None


def test_assert_module_access_read_vs_write():
    from app.core.tenancy.entitlements import assert_module_access

    assert_module_access({"fees": "active"}, Module.FEES, write=True)
    assert_module_access({"fees": "grace_read_only"}, Module.FEES, write=False)

    with pytest.raises(ModuleReadOnlyError) as ro:
        assert_module_access({"fees": "grace_read_only"}, Module.FEES, write=True)
    assert ro.value.code == "MODULE_READ_ONLY"

    with pytest.raises(ModuleDisabledError) as off:
        assert_module_access({"fees": "disabled"}, Module.FEES, write=False)
    assert off.value.code == "MODULE_DISABLED"

    with pytest.raises(ModuleDisabledError):
        assert_module_access({}, Module.FEES, write=True)


@pytest.mark.asyncio
async def test_bump_entitlement_version(session):
    from app.models.institution import Institution

    session.add(
        Institution(
            id="entitlement_tenant", name="A", code="A", slug="entitlement-test", domain="a.edu",
            timezone="Asia/Kolkata", status="active",
        )
    )
    await session.commit()

    v1 = await bump_entitlement_version(session, "entitlement_tenant")
    v2 = await bump_entitlement_version(session, "entitlement_tenant")
    assert (v1, v2) == (2, 3)
    row = await session.get(Institution, "entitlement_tenant")
    assert row.entitlement_version == 3


def test_migration_keeps_enabled_strictly_synced_and_bumps_version():
    migration = (
        BACKEND / "alembic" / "versions" / "0114_entitlement_access_modes.py"
    ).read_text(encoding="utf-8")
    assert "enabled = (access_mode = 'active')" in migration
    assert "grace_read_only" in migration
    assert "entitlement_version" in migration
    service = (BACKEND / "app" / "modules" / "platform" / "service.py").read_text(encoding="utf-8")
    assert "bump_entitlement_version(session, institution_id)" in service
    me = (BACKEND / "app" / "modules" / "me" / "router.py").read_text(encoding="utf-8")
    assert '"module_access": access_modes' in me
    assert '"entitlement_version"' in me
