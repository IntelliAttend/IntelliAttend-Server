"""Route classification manifest — every operation declares its tenant posture.

Classes (MULTITENANCY.md §7):
  tenant    scoped by institution_id (the default for all product routes)
  platform  cross-tenant, super_admin only, audited (@platform_level)
  public    no tenant data (health, docs, login-time branding only)
  device    authenticated by device credential (bus pairing, board binding)
  ticket    authenticated by a short-lived ticket (board WebSocket)

`ROUTE_MANIFEST` is the source of truth for the test suite that fails the
build on an unclassified route. Prefixes are matched longest-first. Routes
not matching any entry are reported by `unclassified_routes()` so a new
router cannot ship unguarded.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Iterable


class RouteClass(StrEnum):
    TENANT = "tenant"
    PLATFORM = "platform"
    PUBLIC = "public"
    DEVICE = "device"
    TICKET = "ticket"


@dataclass(frozen=True)
class RouteEntry:
    """A prefix (or exact path) and the class that covers it."""

    prefix: str
    classification: RouteClass


# Matched longest-first; every other authenticated product route defaults
# to TENANT via the final "/" entry below.
ROUTE_MANIFEST: tuple[RouteEntry, ...] = (
    # Detailed diagnostic returns user rows and schema metadata: platform only.
    RouteEntry("/api/v1/health/diag", RouteClass.PLATFORM),
    RouteEntry("/api/v1/health", RouteClass.PUBLIC),
    RouteEntry("/health", RouteClass.PUBLIC),
    RouteEntry("/docs", RouteClass.PUBLIC),
    RouteEntry("/openapi.json", RouteClass.PUBLIC),
    RouteEntry("/redoc", RouteClass.PUBLIC),
    # Tenant resolve + bootstrap are pre-login branding only (D8): the
    # hostname looks a tenant up, the token still authorizes. Public by
    # design — no user data, no authorization decision.
    RouteEntry("/api/v1/tenant/resolve", RouteClass.PUBLIC),
    RouteEntry("/api/v1/tenant/bootstrap", RouteClass.PUBLIC),
    # WebSocket board channels use short-lived tickets (TICKET).
    RouteEntry("/api/v1/ws", RouteClass.TICKET),
    RouteEntry("/ws", RouteClass.TICKET),
    # Bus device pairing + tap/position ingest use device credentials.
    RouteEntry("/api/v1/transport/device", RouteClass.DEVICE),
    RouteEntry("/api/v1/transport/tap", RouteClass.DEVICE),
    RouteEntry("/api/v1/transport/position", RouteClass.DEVICE),
    RouteEntry("/api/v1/device", RouteClass.DEVICE),
    # Public branding: a promo poster is fetched by an image tag, which
    # cannot send an Authorization header. The path is an object-storage
    # key, not a filesystem path, and the file name is a uuid.
    RouteEntry("/api/v1/public", RouteClass.PUBLIC),
    # Pre-login account endpoints. Each authenticates in the body with the
    # caller's own token, or answers only within the tenant that the
    # request's hostname resolves to.
    RouteEntry("/api/v1/auth/status", RouteClass.PUBLIC),
    RouteEntry("/api/v1/auth/verify-session", RouteClass.PUBLIC),
    RouteEntry("/api/v1/auth/check-account", RouteClass.PUBLIC),
    # Server clock and version banner: no tenant data.
    RouteEntry("/api/v1/time", RouteClass.PUBLIC),
    RouteEntry("/api/v2/system/version-check", RouteClass.PUBLIC),
    # RFID readers authenticate with device credentials, never a user login.
    # The polling endpoint stays TENANT (admin UI); the longer prefix wins.
    RouteEntry("/api/v1/rfid/reader-events/latest", RouteClass.TENANT),
    RouteEntry("/api/v1/rfid/reader-events", RouteClass.DEVICE),
    RouteEntry("/api/v1/rfid/resolve", RouteClass.DEVICE),
    # Super-admin / platform operations.
    RouteEntry("/api/v1/platform", RouteClass.PLATFORM),
    # Default: everything under /api/v1 is tenant-scoped.
    RouteEntry("/api/v1", RouteClass.TENANT),
    RouteEntry("/api", RouteClass.TENANT),
    RouteEntry("/", RouteClass.TENANT),
)


def classify(path: str) -> RouteClass:
    """Classify a route path. Unknown prefixes fall through to TENANT.

    Fail-closed default: anything unlisted is tenant-scoped, so a new
    product route is guarded even before the manifest is updated.
    """
    best: RouteEntry | None = None
    for entry in ROUTE_MANIFEST:
        if path.startswith(entry.prefix):
            if best is None or len(entry.prefix) > len(best.prefix):
                best = entry
    return best.classification if best else RouteClass.TENANT


def unclassified_routes(route_paths: Iterable[str]) -> list[str]:
    """Return paths with no explicit manifest entry.

    Empty means every path is explicitly declared. The `/` default means
    this is normally empty — the test exists to force a reviewer to look
    at the default instead of silently inheriting it.
    """
    declared = {entry.prefix for entry in ROUTE_MANIFEST}
    unclassified = []
    for path in route_paths:
        if path in declared:
            continue
        if not any(path.startswith(entry.prefix) for entry in ROUTE_MANIFEST[:-1]):
            unclassified.append(path)
    return unclassified


__all__ = ["ROUTE_MANIFEST", "RouteClass", "RouteEntry", "classify", "unclassified_routes"]
