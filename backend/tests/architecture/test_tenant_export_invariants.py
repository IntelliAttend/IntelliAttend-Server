"""Edge Case #4 architecture pins: dynamic RLS export + lifecycle gates."""

from __future__ import annotations

from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]


def _read(relative: str) -> str:
    return (BACKEND / relative).read_text(encoding="utf-8")


def test_export_discovers_tables_from_catalog_not_a_list():
    src = _read("app/services/tenant_export_service.py")
    assert "pg_class" in src
    assert "relforcerowsecurity" in src
    assert "information_schema.columns" in src
    assert "platform_audit_events" in src
    assert "Base.metadata.tables" not in src
    assert "SpooledTemporaryFile" in src
    assert "session.stream(" in src
    assert "manifest.json" in src
    assert "sha256" in src


def test_export_disables_platform_bypass_and_is_streamed():
    service = _read("app/services/tenant_export_service.py")
    assert "set_config('app.current_platform', 'false', true)" in service
    # The tenant variable itself is written only by the single RLS hook.
    assert "set_config('app.current_institution_id'" not in service

    route = _read("app/modules/platform/lifecycle.py")
    assert "tenant_scope(" in route
    assert "StreamingResponse" in route
    assert 'attachment; filename="tenant-' in route
    assert 'action="TENANT_EXPORTED"' in route
    assert "record_audit(" in route


def test_every_off_service_bypass_is_gated():
    gated = (
        "app/core/authorization.py",
        "app/services/auth_service.py",
        "app/core/tenancy/websocket_auth.py",
        "app/api/v1/device.py",
        "app/services/admin/accountable_device_service.py",
        "app/services/transport_service.py",
    )
    for relative in gated:
        assert "assert_tenant_live" in _read(relative), relative

    jobs = (
        "app/services/session_engine.py",
        "app/services/board_runtime.py",
        "app/modules/media_push/service.py",
    )
    for relative in jobs:
        assert "live_tenant_ids" in _read(relative), relative

    auth = _read("app/services/auth_service.py")
    assert "tenant status check failed in check_auth_status" not in auth
