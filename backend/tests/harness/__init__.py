"""Shared test harness.

Building a tenant by hand costs about a hundred lines of setup, and every
test that does it differently is a test that can pass for the wrong
reason. The harness exists so that:

- a test says what it needs (`tenant`, `students`, `session`) instead of
  assembling it;
- two tests that need the same thing get the *same* thing, so a failure
  in one is reproducible in the other;
- the tenant a test runs against is a real one - a real institution
  row, a real department, a real section - because the auth layer refuses
  a user whose institution does not exist, and a fallback that only
  exists for tests is a path production never takes.

Everything here is deterministic. Ids are derived from the tenant's own
slug, so a failure names the same rows every time it happens.
"""

from __future__ import annotations

from .fakes import FakePaymentGateway, FrozenClock, WebhookReceiverDouble
from .session import AttendanceSessionFactory, SessionSeed
from .tenant import Tenant, TenantBuilder, build_tenant, build_two_tenants

__all__ = [
    "AttendanceSessionFactory",
    "FakePaymentGateway",
    "FrozenClock",
    "SessionSeed",
    "Tenant",
    "TenantBuilder",
    "WebhookReceiverDouble",
    "build_tenant",
    "build_two_tenants",
]
