"""Regression tests for staging QA defects (Bugs 2, 3, 4)."""

from __future__ import annotations

import os

import pytest
from sqlalchemy import text

from app.core.rbac.system_roles import seed_institution_roles

DATABASE_URL = os.environ.get("DATABASE_URL", "")
pytestmark = pytest.mark.skipif("postgresql" not in DATABASE_URL, reason="Requires PostgreSQL")


async def _seed(pg, slug, modules=("fees", "admin_console", "attendance_core")):
    await pg.execute(text("SET LOCAL app.current_platform = 'true'"))
    await pg.execute(text("INSERT INTO organizations (id,name,slug,status) VALUES (:id,:name,:slug,'active') ON CONFLICT (id) DO NOTHING"),
                    {"id": "org_"+slug, "name": "Org", "slug": ("org-"+slug).lower()[:100]})
    await pg.execute(text("INSERT INTO institutions (id,slug,name,timezone,status,organization_id) VALUES (:id,:slug,:name,'UTC','active',:org) ON CONFLICT (id) DO NOTHING"),
                    {"id": slug, "slug": slug, "name": slug, "org": "org_"+slug})
    for code in modules:
        await pg.execute(text("INSERT INTO institution_modules (institution_id,module_code,enabled,access_mode) VALUES (:i,:m,TRUE,'active') ON CONFLICT (institution_id,module_code) DO UPDATE SET enabled=TRUE,access_mode='active'"), {"i": slug, "m": code})
    await seed_institution_roles(pg, slug, actor="admin")
    await pg.execute(text("INSERT INTO users (id,institution_id,email,role,name,auth_status,is_active,first_login_completed) VALUES ('admin_qa',:i,'admin_qa@t.com','admin','Admin','active',TRUE,TRUE) ON CONFLICT (id) DO NOTHING"), {"i": slug})
    await pg.execute(text("INSERT INTO user_roles (id,user_id,institution_id,role_key) VALUES ('ur_admin_qa','admin_qa',:i,'admin') ON CONFLICT (id) DO NOTHING"), {"i": slug})
    await pg.commit()


@pytest.mark.asyncio
async def test_capability_override_off_then_restore_true(pg_async_session):
    from app.modules.platform.roles_service import save_role_capabilities
    slug = "qabug2"
    await _seed(pg_async_session, slug)
    # institution admin holds fee:view -> fees.view capability derived
    r1 = await save_role_capabilities(pg_async_session, institution_id=slug, role_key="accountant", capabilities={"fees.view": False}, actor_id="admin_qa", actor_email=None)
    assert r1["saved"] is True
    r2 = await save_role_capabilities(pg_async_session, institution_id=slug, role_key="accountant", capabilities={"fees.view": True}, actor_id="admin_qa", actor_email=None)
    assert r2["saved"] is True


@pytest.mark.asyncio
async def test_operator_provisioning_maps_custom_role_to_staff(pg_async_session):
    from app.modules.platform import setup_service
    slug = "qabug3"
    await _seed(pg_async_session, slug)
    from unittest.mock import patch
    from types import SimpleNamespace
    class _CM:
        def __init__(self, sess): self.sess = sess
        async def __aenter__(self): return self.sess
        async def __aexit__(self, *a): return False
    import app.core.database as dbmod
    with patch.object(dbmod, "get_session_factory", lambda: (lambda: _CM(pg_async_session))):
        with patch("firebase_admin.auth.create_user", return_value=SimpleNamespace(uid="fb_qa_op")):
            out = await setup_service.provision_operator(
                pg_async_session, institution_id=slug, actor_id="admin_qa", actor_email="admin_qa@t.com",
                email="op_qa@t.com", name="Op QA",
                responsibilities=[{"role": "accountant"}],
            )
    row = (await pg_async_session.execute(text("SELECT role FROM users WHERE id=:u"), {"u": out["user_id"]})).scalar()
    assert row == "staff"
    # capabilities derived from permissions, not empty
    from app.core.tenancy.access import resolve_access
    from app.core.tenancy.capabilities import PERMISSION_TO_CAPABILITIES
    acc = await resolve_access(user_id=out["user_id"], role="staff", institution_id=slug, modules=frozenset(["fees", "admin_console"]), session=pg_async_session)
    caps = {c for p in acc.permissions for c in PERMISSION_TO_CAPABILITIES.get(p, [])}
    assert caps


@pytest.mark.asyncio
async def test_partial_module_tenant_provision_accountant_succeeds(pg_async_session):
    slug = "qabug4"
    await _seed(pg_async_session, slug, modules=("admin_console", "attendance_core"))
    from types import SimpleNamespace
    from unittest.mock import patch
    from app.modules.access.service import AccessService
    class _CM:
        def __init__(self, sess): self.sess = sess
        async def __aenter__(self): return self.sess
        async def __aexit__(self, *a): return False
    import app.core.database as dbmod, app.modules.access.service as smod
    with patch.object(dbmod, "get_session_factory", lambda: (lambda: _CM(pg_async_session))), patch.object(smod, "get_session_factory", lambda: (lambda: _CM(pg_async_session))), patch.object(AccessService, "_validate_campuses", return_value=[]):
        with patch.object(smod.firebase_auth, "create_user", return_value=SimpleNamespace(uid="fb_qa_staff")):
            with patch.object(smod.BoardAdminService, "_verify_firebase_credentials", return_value=True):
                res = await AccessService.provision_staff_credentials(
                    slug, {"email": "acc_qa@t.com", "name": "Acc QA", "role_key": "accountant", "campus_ids": []},
                    actor_id="admin_qa",
                )
    assert res["user_id"].startswith("usr_")
