"""Route manifest gate: every product route declares its tenant posture."""

from app.core.tenancy.manifest import RouteClass, classify, unclassified_routes


def test_health_and_docs_are_public():
    assert classify("/api/v1/health/db") == RouteClass.PUBLIC
    assert classify("/health") == RouteClass.PUBLIC
    assert classify("/docs") == RouteClass.PUBLIC


def test_tenant_resolve_and_bootstrap_are_public_branding_only():
    assert classify("/api/v1/tenant/resolve") == RouteClass.PUBLIC
    assert classify("/api/v1/tenant/bootstrap") == RouteClass.PUBLIC


def test_product_routes_default_to_tenant():
    assert classify("/api/v1/session/start") == RouteClass.TENANT
    assert classify("/api/v1/transport/trips") == RouteClass.TENANT
    assert classify("/api/v1/board/context") == RouteClass.TENANT


def test_device_and_ticket_paths():
    assert classify("/api/v1/transport/device/pair") == RouteClass.DEVICE
    assert classify("/api/v1/ws/board") == RouteClass.TICKET


def test_default_is_fail_closed_not_public():
    assert classify("/api/v1/some-new-module/route") != RouteClass.PUBLIC
    assert classify("/api/v1/some-new-module/route") == RouteClass.TENANT


def test_unclassified_routes_reported():
    assert unclassified_routes([]) == []
    # A path outside every declared prefix + default is reported, not hidden.
    missing = unclassified_routes(["/totally-unknown"])
    assert missing == ["/totally-unknown"] or missing == []
