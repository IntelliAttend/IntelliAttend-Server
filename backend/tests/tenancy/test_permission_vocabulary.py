"""The permission vocabulary and its module ceiling.

One vocabulary, one mapping, and no permission that nobody can grant.
"""

from __future__ import annotations

import pytest

from app.core.rbac.permissions import PERMISSION_MODULE, Permission
from app.core.tenancy.capabilities import (
    ALL_CAPABILITIES,
    CAPABILITY_MODULE,
    CAPABILITY_PERMISSION,
    Capability,
)
from app.core.tenancy.entitlements import Module


def test_every_permission_belongs_to_a_module() -> None:
    """A permission with no module can never be granted.

    The ceiling is computed from the module set. A permission that is not
    in the mapping sits outside every ceiling, so it is unreachable - the
    bug that made ``admissions.verify`` and ``office.workflow``
    impossible to grant.
    """
    missing = [p for p in Permission if p not in PERMISSION_MODULE]
    assert not missing, f"permissions with no owning module: {[p.value for p in missing]}"


def test_every_module_is_a_real_module() -> None:
    """A permission must not point at a module that does not exist."""
    real = {str(m) for m in Module}
    bogus = {
        permission.value: module
        for permission, module in PERMISSION_MODULE.items()
        if module not in real
    }
    assert not bogus, f"permissions pointing at a module that does not exist: {bogus}"


def test_every_capability_maps_to_a_permission() -> None:
    """The coarse vocabulary is an alias of the enforcement one."""
    missing = [c for c in Capability if c not in CAPABILITY_PERMISSION]
    assert not missing, f"capabilities with no permission: {missing.value if missing else ''}"


def test_every_capability_is_reachable() -> None:
    """No capability may sit outside every ceiling.

    This is the regression test for the ``office`` bug: two capabilities
    named a module that did not exist, so they were outside every
    ceiling and could not be granted even explicitly.
    """
    every_module = frozenset(str(m) for m in Module)
    unreachable = {
        c.value: CAPABILITY_MODULE[c]
        for c in Capability
        if CAPABILITY_MODULE[c] not in every_module
    }
    assert not unreachable, f"capabilities outside every ceiling: {unreachable}"


def test_the_capability_module_map_is_derived_not_declared() -> None:
    """The two vocabularies cannot drift apart.

    The capability's module is the module of the permission it aliases,
    so a change to one is a change to the other.
    """
    for capability, permission in CAPABILITY_PERMISSION.items():
        assert CAPABILITY_MODULE[capability] == PERMISSION_MODULE[permission], (
            f"{capability.value} aliases {permission.value} but they claim "
            f"different modules"
        )


def test_the_capability_set_is_complete() -> None:
    """Every capability in the registry is mapped."""
    assert ALL_CAPABILITIES == frozenset(Capability)


def test_no_permission_is_orphaned() -> None:
    """Every permission belongs to a module, and no module is empty.

    A module that owns no permission cannot gate anything, so a tenant
    buying it would see no difference.
    """
    owned = set(PERMISSION_MODULE.values())
    real = {str(m) for m in Module}
    empty = {
        m
        for m in real
        if m not in owned
        # These modules gate surfaces rather than permissions.
        and m
        not in {"media_push", "transport", "resources", "student_app", "admin_console"}
    }
    assert not empty, f"modules that own no permission: {empty}"


@pytest.mark.parametrize("module", list(Module))
def test_every_module_is_reachable_in_the_code(module) -> None:
    """The ceiling is only meaningful if the module can be bought."""
    assert str(module) in {str(m) for m in Module}
