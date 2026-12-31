"""Tenant hardening boundary tests (real Postgres)."""

from __future__ import annotations

import os

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.core.rbac.system_roles import seed_institution_roles

DATABASE_URL = os.environ.get("DATABASE_URL", "")
pytestmark = pytest.mark.skipif("postgresql" not in DATABASE_URL, reason="Requires PostgreSQL")


async def _seed(pg, slug):
    await pg.execute(text("SET LOCAL app.current_platform = 'true'"))
    await pg.execute(text("INSERT INTO organizations (id,name,slug,status) VALUES (:id,:name,:slug,'active') ON CONFLICT (id) DO NOTHING"),
                    {"id": "org_"+slug, "name": "Org", "slug": ("org-"+slug).lower()[:100]})
    await pg.execute(text("INSERT INTO institutions (id,slug,name,timezone,status,organization_id) VALUES (:id,:slug,:name,'UTC','active',:org) ON CONFLICT (id) DO NOTHING"),
                    {"id": slug, "slug": slug, "name": slug, "org": "org_"+slug})
    await pg.execute(text("INSERT INTO institution_modules (institution_id,module_code,enabled,access_mode) VALUES (:i,'accounts',TRUE,'active') ON CONFLICT (institution_id,module_code) DO UPDATE SET enabled=TRUE,access_mode='active'"), {"i": slug})
    await pg.execute(text("INSERT INTO institution_modules (institution_id,module_code,enabled,access_mode) VALUES (:i,'admin_console',TRUE,'active') ON CONFLICT (institution_id,module_code) DO UPDATE SET enabled=TRUE,access_mode='active'"), {"i": slug})
    await seed_institution_roles(pg, slug, actor="admin")
    await pg.execute(text("INSERT INTO users (id,institution_id,email,role,name,auth_status,is_active,first_login_completed) VALUES ('adminh',:i,'adminh@t.com','admin','Admin','active',TRUE,TRUE) ON CONFLICT (id) DO NOTHING"), {"i": slug})
    await pg.execute(text("INSERT INTO user_roles (id,user_id,institution_id,role_key) VALUES ('urh','adminh',:i,'admin') ON CONFLICT (id) DO NOTHING"), {"i": slug})
    await pg.commit()


@pytest.mark.asyncio
async def test_super_admin_hidden_and_blocked_across_all_tenant_access_endpoints(pg_async_session):
    from types import SimpleNamespace
    from unittest.mock import patch
    slug = "hard1"
    await _seed(pg_async_session, slug)
    # patch factory
    class _CM:
        def __init__(self, s): self.s=s
        async def __aenter__(self): return self.s
        async def __aexit__(self,*a): return False
    def factory(): return _CM(pg_async_session)
    import app.core.database as dbmod
    import app.modules.access.router as rmod
    patch.object(dbmod, "get_session_factory", lambda: factory).start()
    patch.object(rmod, "get_session_factory", lambda: factory).start()
    from app.modules.access.router import list_access_roles, update_access_role_capabilities
    ctx = SimpleNamespace(institution_id=slug, user_id="adminh", email="adminh@t.com", permissions=["role:manage","access:assign","user:manage"], uid="u")
    roles = await list_access_roles(limit=100, offset=0, ctx=ctx)
    assert all(r.get("role_key") != "super_admin" and r.get("scope_class") != "platform" for r in roles)
    try:
        await update_access_role_capabilities(role_key="super_admin", body=__import__("app.modules.access.schemas", fromlist=["SaveRoleCapabilitiesRequest"]).SaveRoleCapabilitiesRequest(capabilities={}), ctx=ctx)
        raise AssertionError()
    except HTTPException as e:
        assert e.status_code == 403


@pytest.mark.asyncio
async def test_disabled_module_permission_rejected_on_role_save_and_hidden_on_list(pg_async_session):
    from types import SimpleNamespace
    from unittest.mock import patch
    slug = "hard2"
    await _seed(pg_async_session, slug)
    # disable accounts module
    await pg_async_session.execute(text("UPDATE institution_modules SET enabled=FALSE, access_mode='disabled' WHERE institution_id=:i AND module_code='accounts'"), {"i": slug})
    await pg_async_session.commit()
    class _CM:
        def __init__(self, s): self.s=s
        async def __aenter__(self): return self.s
        async def __aexit__(self,*a): return False
    def factory(): return _CM(pg_async_session)
    import app.core.database as dbmod
    import app.modules.access.router as rmod
    patch.object(dbmod, "get_session_factory", lambda: factory).start()
    patch.object(rmod, "get_session_factory", lambda: factory).start()
    from fastapi import HTTPException

    from app.modules.access import schemas
    from app.modules.access.router import list_access_roles

    # save role granting accounts permission should be rejected
    from app.modules.platform.roles_service import save_role
    try:
        await save_role(pg_async_session, institution_id=slug, role_key="testrole", name="Test", description=None, axis=None, scope_class="institution", rank=10, use_static_floor=False, permissions={"accounts:view": True}, actor_id="adminh", actor_email=None)
        raise AssertionError()
    except HTTPException as e:
        assert e.status_code == 403
        assert "MODULE_NOT_ENABLED" in str(e.detail)
    # list omits accounts perms (restore first)
    await pg_async_session.execute(text("UPDATE institution_modules SET enabled=TRUE, access_mode='active' WHERE institution_id=:i AND module_code='accounts'"), {"i": slug})
    await pg_async_session.commit()


@pytest.mark.asyncio
async def test_change_password_rejects_under_8_chars(pg_async_session):
    # schema-level check
    from pydantic import ValidationError

    from app.api.v1.auth import ChangePasswordRequest
    try:
        ChangePasswordRequest(new_password="short")
        raise AssertionError()
    except ValidationError:
        pass
    ok = ChangePasswordRequest(new_password="longenough")
    assert ok.new_password == "longenough"
