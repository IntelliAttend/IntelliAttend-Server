"""CI guard: permission catalog accounting invariants."""

from __future__ import annotations

from app.core.rbac.permissions import (
    PERMISSION_ACTION_MAP,
    PERMISSION_MODULE,
    PERMISSION_SCOPE,
    Permission,
)
from app.core.tenancy.capabilities import (
    CAPABILITY_PERMISSION,
    PERMISSION_TO_CAPABILITIES,
    Capability,
)


def test_permission_sets_equal():
    assert set(Permission) == set(PERMISSION_ACTION_MAP.keys())
    assert set(Permission) == set(PERMISSION_SCOPE.keys())


def test_action_buckets_disjoint():
    standard = {"view", "create", "update", "delete", "approve", "print", "export", "forward"}
    buckets = {"standard_8": set(), "special": set(), "platform": set()}
    for perm, (_, action) in PERMISSION_ACTION_MAP.items():
        if action in standard:
            buckets["standard_8"].add(perm)
        elif action == "special":
            buckets["special"].add(perm)
        elif action == "platform":
            buckets["platform"].add(perm)
        else:
            raise AssertionError(f"Unknown action {action} for {perm}")
    # disjoint + exhaustive
    all_perms = buckets["standard_8"] | buckets["special"] | buckets["platform"]
    assert all_perms == set(Permission)
    assert len(buckets["standard_8"]) + len(buckets["special"]) + len(buckets["platform"]) == len(Permission)


def test_platform_iff_platform_scope():
    for perm, scope in PERMISSION_SCOPE.items():
        action = PERMISSION_ACTION_MAP[perm][1]
        assert (action == "platform") == (scope == "platform"), perm


def test_tenant_permissions_have_module():
    for perm, scope in PERMISSION_SCOPE.items():
        if scope == "tenant":
            assert perm in PERMISSION_MODULE, perm


def test_permission_to_capabilities_valid():
    valid_perms = {p.value for p in Permission}
    valid_caps = {c.value for c in Capability}
    for k, v in PERMISSION_TO_CAPABILITIES.items():
        assert k in valid_perms, k
        for cap in v:
            assert cap in valid_caps, cap
