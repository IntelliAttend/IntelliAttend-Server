"""SECURITY-001: public health is minimal; diagnostics are platform-only."""

import pytest


@pytest.mark.asyncio
async def test_public_health_has_no_reconnaissance_data():
    from app.api.v1.health import health_check

    body = await health_check()
    assert set(body) == {"status", "service", "version", "git_sha", "build_time", "timestamp"}
    assert "env" not in body and "system" not in body and "dependencies" not in body


def test_diagnostic_routes_require_platform_admin():
    from app.api.v1.health import router

    gated = ("/health/auth", "/health/deploy", "/ws/status")
    found = set()
    for route in router.routes:
        path = getattr(route, "path", "")
        if not path.endswith(gated):
            continue
        found.add(next(g for g in gated if path.endswith(g)))
        deps = (
            [d.call for d in route.dependant.dependencies]
            if getattr(route, "dependant", None)
            else []
        )
        assert deps, f"{path} has no authorization dependency"
    assert found == set(gated), f"missing routes: {set(gated) - found}"
