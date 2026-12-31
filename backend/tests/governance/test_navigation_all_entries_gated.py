"""Governance: every non-universal NAVIGATION entry is permission-gated."""

from __future__ import annotations

from app.modules.me.router import NAVIGATION, _nav_permitted, _UNIVERSAL_NAV_ROUTES


def test_every_non_universal_nav_entry_is_gated():
    for n in NAVIGATION:
        if n["route"] in _UNIVERSAL_NAV_ROUTES:
            continue
        assert n.get("perms") or n.get("any_of_perms") or n.get("capability"), n["route"]


def test_admissions_only_user_sees_no_schedule_setup_fees_or_accounts():
    perms = {"admission:view", "admission:submit"}
    modules = {"admissions"}
    routes = [
        n["route"] for n in NAVIGATION
        if _nav_permitted(n, modules=modules, permissions=perms, capability_denied=set(), axis="academic")
    ]
    assert "/dashboard/academic/admissions" in routes
    for r in routes:
        assert not any(seg in r for seg in ("/calendar", "/scheduled-actions", "/slot-definitions", "/planning-grids", "/fees", "/accounts", "/structure", "/classes")), r
