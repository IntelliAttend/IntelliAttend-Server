"""Phase 2 permission catalog integration tests (real Postgres)."""

from __future__ import annotations

import os
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.core.rbac.permissions import PERMISSION_SCOPE, Permission
from app.core.tenancy.access import resolve_access
from app.core.tenancy.entitlements import Module

DATABASE_URL = os.environ.get("DATABASE_URL", "")
pytestmark = pytest.mark.skipif("postgresql" not in DATABASE_URL, reason="Requires PostgreSQL")


class _CM:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *exc):
        return False


def _patch_factory(monkeypatch, session):
    def factory():
        return _CM(session)
    import app.core.database as dbmod
    import app.modules.access.router as rmod
    monkeypatch.setattr(dbmod, "get_session_factory", lambda: factory)
    monkeypatch.setattr(rmod, "get_session_factory", lambda: factory)


@pytest.fixture
async def seeded(pg_async_session):
    from app.core.tenancy.context import set_platform_context
    set_platform_context(user_id="test")
    await pg_async_session.execute(text("SET LOCAL app.current_platform = 'true'"))
    # institution
    slug = "phase2inst"
    await pg_async_session.execute(text(
        "INSERT INTO organizations (id, name, slug, status) VALUES (:id,:name,:slug,'active') ON CONFLICT (id) DO NOTHING"
    ), {"id": "org_"+slug, "name": "Org "+slug, "slug": ("org-"+slug).lower()[:100]})
    await pg_async_session.execute(text(
        "INSERT INTO institutions (id, slug, name, timezone, status, organization_id) VALUES (:id,:slug,:name,'UTC','active',:org) ON CONFLICT (id) DO NOTHING"
    ), {"id": slug, "slug": slug, "name": "Phase2", "org": "org_"+slug})
    # modules: enable attendance, disable fees
    for code, enabled in (("attendance_core", True), ("fees", False)):
        mode = "active" if enabled else "disabled"
        await pg_async_session.execute(text(
            "INSERT INTO institution_modules (institution_id, module_code, enabled, access_mode) VALUES (:i,:c,:e,:m) ON CONFLICT (institution_id, module_code) DO UPDATE SET enabled=EXCLUDED.enabled, access_mode=EXCLUDED.access_mode"
        ), {"i": slug, "c": code, "e": enabled, "m": mode})
    await pg_async_session.commit()
    yield slug, pg_async_session


@pytest.mark.asyncio
async def test_platform_permissions_hidden_from_catalog(seeded, monkeypatch):
    slug, session = seeded
    _patch_factory(monkeypatch, session)
    from app.modules.access.router import get_permission_catalog
    ctx = SimpleNamespace(institution_id=slug, permissions=[p.value for p in Permission], user_id="u", email="a@b.com")
    res = await get_permission_catalog(ctx=ctx)
    perms = []
    for m in res.modules:
        for bucket in (m.matrix or {}).values():
            for item in bucket:
                perms.append(item.permission)
        for item in m.domain_actions:
            perms.append(item.permission)
    for p in perms:
        assert PERMISSION_SCOPE.get(Permission(p)) == "tenant"


@pytest.mark.asyncio
async def test_disabled_module_filters_catalog(seeded, monkeypatch):
    slug, session = seeded
    _patch_factory(monkeypatch, session)
    from app.modules.access.router import get_permission_catalog
    ctx = SimpleNamespace(institution_id=slug, permissions=[p.value for p in Permission], user_id="u", email="a@b.com")
    try:
        # ensure fees disabled
        await session.execute(text("UPDATE institution_modules SET enabled=FALSE, access_mode='disabled' WHERE institution_id=:i AND module_code='fees'"), {"i": slug})
        await session.commit()
        res = await get_permission_catalog(ctx=ctx)
        modules = [m.module_key for m in res.modules]
        assert "fees" not in modules
    finally:
        await session.execute(text("UPDATE institution_modules SET enabled=TRUE, access_mode='active' WHERE institution_id=:i AND module_code='fees'"), {"i": slug})
        await session.commit()


@pytest.mark.asyncio
async def test_disabled_module_permission_denied(seeded):
    slug, session = seeded
    # module ceiling excludes fees
    access = await resolve_access(
        user_id="u1",
        role="admin",
        institution_id=slug,
        modules=frozenset(["attendance_core"]),
        session=session,
    )
    # fee permission should not be present
    assert "fee:view" not in access.permissions


@pytest.mark.asyncio
async def test_catalog_query_budget_constant(seeded, monkeypatch):
    slug, session = seeded
    # wrap execute to count
    original_execute = session.execute
    counter = {"n": 0}

    async def counting_execute(*a, **k):
        counter["n"] += 1
        return await original_execute(*a, **k)

    session.execute = counting_execute
    _patch_factory(monkeypatch, session)
    from app.modules.access.router import get_permission_catalog
    ctx = SimpleNamespace(institution_id=slug, permissions=[p.value for p in Permission], user_id="u", email="a@b.com")
    await get_permission_catalog(ctx=ctx)
    assert counter["n"] <= 3
