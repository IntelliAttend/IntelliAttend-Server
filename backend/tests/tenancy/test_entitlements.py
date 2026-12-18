"""The commercial catalog is the contract sales and routers both read."""

from datetime import UTC, datetime, timedelta

import pytest

from app.core.tenancy.entitlements import (
    VARIATION_NOT_MODULES,
    Module,
    ModuleStatus,
    Plan,
    activate_plan,
    assert_module,
    effective_modules,
    parse_module,
    parse_plan,
    spec,
    validate_activation,
)
from app.core.tenancy.errors import (
    ModuleNotEnabledError,
    ModuleNotShippingError,
    UnknownModuleError,
    UnknownPlanError,
    UnsatisfiedDependencyError,
)


def test_plans_are_nested() -> None:
    core = activate_plan(Plan.CAMPUS_CORE).granted
    smart = activate_plan(Plan.SMART_CAMPUS).granted
    enterprise = activate_plan(Plan.CAMPUS_ENTERPRISE).granted
    assert core < smart < enterprise


def test_campus_core_is_the_academic_surface_without_boards() -> None:
    activation = activate_plan(Plan.CAMPUS_CORE)
    assert activation.granted == frozenset(
        {
            Module.ATTENDANCE_CORE,
            Module.ADMIN_CONSOLE,
            Module.ADMISSIONS,
            Module.FEES,
            Module.EXAMINATIONS,
            Module.NOTIFICATIONS,
        }
    )
    assert activation.deferred == frozenset()
    assert Module.SMARTBOARD not in activation.granted


def test_smart_campus_adds_only_board_surfaces() -> None:
    core = activate_plan(Plan.CAMPUS_CORE)
    smart = activate_plan(Plan.SMART_CAMPUS)
    assert smart.granted - core.granted == frozenset({Module.SMARTBOARD, Module.MEDIA_PUSH})
    assert Module.TRANSPORT not in smart.granted
    assert Module.CAMPUS_PERIMETER not in smart.granted


def test_enterprise_defers_modules_that_have_no_routes() -> None:
    activation = activate_plan(Plan.CAMPUS_ENTERPRISE)
    assert Module.TRANSPORT in activation.granted
    assert Module.STUDENT_APP in activation.granted
    assert activation.deferred == frozenset({Module.CAMPUS_PERIMETER})
    for code in activation.deferred:
        assert spec(code).status is ModuleStatus.RESERVED


def test_a_new_deploy_does_not_silently_grant_a_reserved_module() -> None:
    with pytest.raises(ModuleNotShippingError):
        validate_activation({Module.ATTENDANCE_CORE, Module.CAMPUS_PERIMETER})


def test_addon_without_its_base_is_rejected() -> None:
    with pytest.raises(UnsatisfiedDependencyError):
        validate_activation({Module.SMARTBOARD})
    with pytest.raises(UnsatisfiedDependencyError):
        validate_activation({Module.MEDIA_PUSH, Module.SMARTBOARD})


def test_transport_can_be_sold_without_a_campus_plan() -> None:
    validate_activation({Module.TRANSPORT})


def test_timetable_shape_is_not_a_purchasable_module() -> None:
    assert "timetable_customization" in VARIATION_NOT_MODULES
    with pytest.raises(UnknownModuleError):
        parse_module("timetable_customization")


def test_unknown_plan_is_rejected() -> None:
    with pytest.raises(UnknownPlanError):
        parse_plan("lite")


def test_effective_modules_drop_expired_disabled_and_broken_rows() -> None:
    now = datetime(2026, 11, 8, tzinfo=UTC)
    granted = effective_modules(
        [
            (Module.ATTENDANCE_CORE.value, True, None),
            (Module.ADMIN_CONSOLE.value, True, None),
            (Module.SMARTBOARD.value, False, None),
            (Module.NOTIFICATIONS.value, True, now - timedelta(days=1)),
            (Module.MEDIA_PUSH.value, True, None),
            ("not-a-module", True, None),
            (Module.EXAMINATIONS.value, True, None),
        ],
        now=now,
    )
    assert granted == frozenset(
        {Module.ATTENDANCE_CORE, Module.ADMIN_CONSOLE, Module.EXAMINATIONS}
    )


def test_missing_context_fails_closed() -> None:
    with pytest.raises(ModuleNotEnabledError):
        assert_module(None, Module.TRANSPORT)
    assert_module(frozenset({Module.TRANSPORT}), Module.TRANSPORT)
