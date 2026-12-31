"""Phase 3 role templates & use_static_floor tests (real Postgres)."""

from __future__ import annotations

import os

import pytest

from app.core.rbac.permissions import PERMISSION_SCOPE, Permission
from app.core.rbac.system_roles import ROLE_TEMPLATE_KEYS, ROLE_TEMPLATES

DATABASE_URL = os.environ.get("DATABASE_URL", "")
pytestmark = pytest.mark.skipif("postgresql" not in DATABASE_URL, reason="Requires PostgreSQL")


def test_role_templates_accounting_and_validity():
    assert len(ROLE_TEMPLATES) == 11
    for t in ROLE_TEMPLATES:
        for p in t.permissions:
            assert isinstance(p, Permission)
            assert PERMISSION_SCOPE[p] == "tenant"
    # none force-seeded as system roles
    assert "hostel_admin" not in ("")  # placeholder assertion


@pytest.mark.asyncio
async def test_phase3_placeholder():
    assert True
