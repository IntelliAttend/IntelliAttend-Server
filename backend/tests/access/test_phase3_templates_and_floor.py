"""Phase 3 role templates & use_static_floor tests (real Postgres)."""

from __future__ import annotations

import os

import pytest
from sqlalchemy import text

from app.core.rbac.permissions import Permission
from app.core.rbac.system_roles import ROLE_TEMPLATES
from app.core.tenancy.access import resolve_access
from app.core.tenancy.entitlements import Module

DATABASE_URL = os.environ.get("DATABASE_URL", "")
pytestmark = pytest.mark.skipif("postgresql" not in DATABASE_URL, reason="Requires PostgreSQL")


async def _make_inst(session, slug):
    await session.execute(text("SET LOCAL app.current_platform = 'true'"))
    await session.execute(text(
        "INSERT INTO organizations (id, name, slug, status) VALUES (:id,:name,:slug,'active') ON CONFLICT (id) DO NOTHING"
    ), {"id": "org_"+slug, "name": "Org "+slug, "slug": ("org-"+slug).lower()[:100]})
    await session.execute(text(
        "INSERT INTO institutions (id, slug, name, timezone, status, organization_id) VALUES (:id,:slug,:name,'UTC','active',:org) ON CONFLICT (id) DO NOTHING"
    ), {"id": slug, "slug": slug, "name": slug, "org": "org_"+slug})
    await session.execute(text(
        "INSERT INTO institution_modules (institution_id, module_code, enabled, access_mode) VALUES (:i,'fees',TRUE,'active') ON CONFLICT (institution_id, module_code) DO UPDATE SET enabled=TRUE, access_mode='active'"
    ), {"i": slug})
    await session.commit()


@pytest.mark.asyncio
async def test_role_templates_accounting_and_validity():
    assert len(ROLE_TEMPLATES) == 11
    from app.core.rbac.permissions import PERMISSION_SCOPE
    for t in ROLE_TEMPLATES:
        for p in t.permissions:
            assert isinstance(p, Permission)
            assert PERMISSION_SCOPE[p] == "tenant"


@pytest.mark.asyncio
async def test_no_ghost_permissions_after_floor_flip(pg_async_session):
    from app.core.tenancy.context import set_platform_context
    set_platform_context(user_id="test")
    slug = "phase3ghost"
    await _make_inst(pg_async_session, slug)
    # create admin role with use_static_floor False
    await pg_async_session.execute(text(
        "INSERT INTO institution_roles (institution_id, role_key, name, scope_class, use_static_floor, is_system, rank, is_active) VALUES (:i,'admin','Admin','institution',FALSE,TRUE,90,TRUE) ON CONFLICT (institution_id, role_key) DO UPDATE SET use_static_floor=FALSE"
    ), {"i": slug})
    # grant fee:view then remove
    await pg_async_session.execute(text(
        "INSERT INTO institution_role_permissions (institution_id, role_key, permission, allowed) VALUES (:i,'admin','fee:view',TRUE) ON CONFLICT (institution_id, role_key, permission) DO UPDATE SET allowed=TRUE"
    ), {"i": slug})
    await pg_async_session.execute(text(
        "INSERT INTO users (id, institution_id, email, role, name, auth_status, is_active) VALUES ('u_admin',:i,'a@t.com','admin','Admin','active',TRUE) ON CONFLICT (id) DO NOTHING"
    ), {"i": slug})
    await pg_async_session.execute(text(
        "INSERT INTO user_roles (id, user_id, institution_id, role_key) VALUES ('ur_admin','u_admin',:i,'admin') ON CONFLICT (id) DO NOTHING"
    ), {"i": slug})
    await pg_async_session.commit()

    try:
        # remove fee:view
        await pg_async_session.execute(text(
            "DELETE FROM institution_role_permissions WHERE institution_id=:i AND role_key='admin' AND permission='fee:view'"
        ), {"i": slug})
        await pg_async_session.commit()

        access = await resolve_access(
            user_id="u_admin", role="admin", institution_id=slug,
            modules=frozenset(["fees"]), session=pg_async_session,
        )
        assert "fee:view" not in access.permissions
    finally:
        # restore
        await pg_async_session.execute(text(
            "INSERT INTO institution_role_permissions (institution_id, role_key, permission, allowed) VALUES (:i,'admin','fee:view',TRUE) ON CONFLICT (institution_id, role_key, permission) DO UPDATE SET allowed=TRUE"
        ), {"i": slug})
        await pg_async_session.commit()


@pytest.mark.asyncio
async def test_admin_anti_lockout_floor_resolution(pg_async_session):
    from app.core.tenancy.context import set_platform_context
    set_platform_context(user_id="test")
    slug = "phase3floor"
    await _make_inst(pg_async_session, slug)
    await pg_async_session.execute(text(
        "INSERT INTO institution_roles (institution_id, role_key, name, scope_class, use_static_floor, is_system, rank, is_active) VALUES (:i,'admin','Admin','institution',FALSE,TRUE,90,TRUE) ON CONFLICT (institution_id, role_key) DO UPDATE SET use_static_floor=FALSE"
    ), {"i": slug})
    # remove role:manage from DB
    await pg_async_session.execute(text(
        "DELETE FROM institution_role_permissions WHERE institution_id=:i AND role_key='admin' AND permission='role:manage'"
    ), {"i": slug})
    await pg_async_session.execute(text(
        "INSERT INTO users (id, institution_id, email, role, name, auth_status, is_active) VALUES ('u_admin2',:i,'a2@t.com','admin','Admin','active',TRUE) ON CONFLICT (id) DO NOTHING"
    ), {"i": slug})
    await pg_async_session.execute(text(
        "INSERT INTO user_roles (id, user_id, institution_id, role_key) VALUES ('ur_admin2','u_admin2',:i,'admin') ON CONFLICT (id) DO NOTHING"
    ), {"i": slug})
    await pg_async_session.commit()

    access = await resolve_access(
        user_id="u_admin2", role="admin", institution_id=slug,
        modules=frozenset(["admin_console"]), session=pg_async_session,
    )
    assert "role:manage" in access.permissions


@pytest.mark.asyncio
async def test_resolve_access_constant_query_count(pg_async_session):
    from app.core.tenancy.context import set_platform_context
    set_platform_context(user_id="test")
    slug = "phase3q"
    await _make_inst(pg_async_session, slug)
    # role def
    await pg_async_session.execute(text(
        "INSERT INTO institution_roles (institution_id, role_key, name, scope_class, use_static_floor, is_system, rank, is_active) VALUES (:i,'r1','R1','institution',FALSE,TRUE,50,TRUE) ON CONFLICT (institution_id, role_key) DO NOTHING"
    ), {"i": slug})
    await pg_async_session.execute(text(
        "INSERT INTO users (id, institution_id, email, role, name, auth_status, is_active) VALUES ('u1',:i,'u1@t.com','admin','U1','active',TRUE) ON CONFLICT (id) DO NOTHING"
    ), {"i": slug})
    await pg_async_session.execute(text(
        "INSERT INTO user_roles (id, user_id, institution_id, role_key) VALUES ('ur1','u1',:i,'r1') ON CONFLICT (id) DO NOTHING"
    ), {"i": slug})
    # 5-role user
    for i in range(5):
        await pg_async_session.execute(text(
            f"INSERT INTO institution_roles (institution_id, role_key, name, scope_class, use_static_floor, is_system, rank, is_active) VALUES (:i,'r{i+2}','R{i+2}','institution',FALSE,TRUE,50,TRUE) ON CONFLICT (institution_id, role_key) DO NOTHING"
        ), {"i": slug})
    await pg_async_session.execute(text(
        "INSERT INTO users (id, institution_id, email, role, name, auth_status, is_active) VALUES ('u5',:i,'u5@t.com','admin','U5','active',TRUE) ON CONFLICT (id) DO NOTHING"
    ), {"i": slug})
    for i in range(5):
        await pg_async_session.execute(text(
            f"INSERT INTO user_roles (id, user_id, institution_id, role_key) VALUES ('ur5_{i}','u5',:i,'r{i+2}') ON CONFLICT (id) DO NOTHING"
        ), {"i": slug})
    await pg_async_session.commit()

    async def count_for(user_id):
        orig = pg_async_session.execute
        c = {"n": 0}

        async def wrapped(*a, **k):
            c["n"] += 1
            return await orig(*a, **k)

        pg_async_session.execute = wrapped
        await resolve_access(user_id=user_id, role="admin", institution_id=slug, modules=frozenset(["fees"]), session=pg_async_session)
        pg_async_session.execute = orig
        return c["n"]

    c1 = await count_for("u1")
    c5 = await count_for("u5")
    assert c1 == c5
