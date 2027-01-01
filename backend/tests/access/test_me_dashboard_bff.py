"""Phase 1 composable dashboard BFF tests."""

from __future__ import annotations

import os

import pytest
from sqlalchemy import text

from app.core.rbac.system_roles import seed_institution_roles

DATABASE_URL = os.environ.get("DATABASE_URL", "")
pytestmark = pytest.mark.skipif("postgresql" not in DATABASE_URL, reason="Requires PostgreSQL")


async def _seed(pg, slug, modules=("admissions", "fees", "attendance_core", "admin_console", "accounts")):
    await pg.execute(text("SET LOCAL app.current_platform = 'true'"))
    await pg.execute(text("INSERT INTO organizations (id,name,slug,status) VALUES (:id,:name,:slug,'active') ON CONFLICT (id) DO NOTHING"),
                    {"id": "org_"+slug, "name": "Org", "slug": ("org-"+slug).lower()[:100]})
    await pg.execute(text("INSERT INTO institutions (id,slug,name,timezone,status,organization_id) VALUES (:id,:slug,:name,'UTC','active',:org) ON CONFLICT (id) DO NOTHING"),
                    {"id": slug, "slug": slug, "name": slug, "org": "org_"+slug})
    for m in modules:
        await pg.execute(text("INSERT INTO institution_modules (institution_id,module_code,enabled,access_mode) VALUES (:i,:m,TRUE,'active') ON CONFLICT (institution_id,module_code) DO UPDATE SET enabled=TRUE,access_mode='active'"), {"i": slug, "m": m})
    await seed_institution_roles(pg, slug, actor="admin")
    await pg.execute(text("INSERT INTO users (id,institution_id,email,role,name,auth_status,is_active,first_login_completed) VALUES ('u_bff',:i,'bff@t.com','staff','BFF','active',TRUE,TRUE) ON CONFLICT (id) DO NOTHING"), {"i": slug})
    await pg.commit()


@pytest.mark.asyncio
async def test_admissions_only_user_gets_no_fees_accounts_or_setup(pg_async_session):
    from app.modules.me.dashboard_service import build_dashboard_manifest
    slug = "bff-adm"
    await _seed(pg_async_session, slug)
    await pg_async_session.execute(text("INSERT INTO user_roles (id,user_id,institution_id,role_key) VALUES ('ur_bff1','u_bff',:i,'admission_clerk') ON CONFLICT (id) DO NOTHING"), {"i": slug})
    await pg_async_session.commit()
    manifest = await build_dashboard_manifest(pg_async_session, user_id="u_bff", role="staff", institution_id=slug, modules=frozenset({"admissions", "fees", "accounts", "attendance_core", "admin_console"}))
    assert any(w["id"] == "admissions.summary_kpis" and w["status"] == "ok" for w in manifest["widgets"])
    assert not any(w["module"] in ("fees", "accounts") for w in manifest["widgets"])
    assert not any("fees" in a["id"] for a in manifest["alerts"])


@pytest.mark.asyncio
async def test_multi_role_user_gets_merged_union(pg_async_session):
    from app.modules.me.dashboard_service import build_dashboard_manifest
    slug = "bff-multi"
    await _seed(pg_async_session, slug)
    for idx, rk in enumerate(("admission_clerk", "accountant")):
        await pg_async_session.execute(text("INSERT INTO user_roles (id,user_id,institution_id,role_key) VALUES (:id,'u_bff',:i,:rk) ON CONFLICT (id) DO NOTHING"), {"id": f"ur_m{idx}", "i": slug, "rk": rk})
    await pg_async_session.commit()
    manifest = await build_dashboard_manifest(pg_async_session, user_id="u_bff", role="staff", institution_id=slug, modules=frozenset({"admissions", "fees", "accounts", "attendance_core", "admin_console"}))
    mods = {w["module"] for w in manifest["widgets"]}
    assert "admissions" in mods and "fees" in mods


@pytest.mark.asyncio
async def test_disabled_module_never_leaks_widget(pg_async_session):
    from app.modules.me.dashboard_service import build_dashboard_manifest
    slug = "bff-disabled"
    await _seed(pg_async_session, slug, modules=("admissions",))
    for idx, rk in enumerate(("admission_clerk", "accountant")):
        await pg_async_session.execute(text("INSERT INTO user_roles (id,user_id,institution_id,role_key) VALUES (:id,'u_bff',:i,:rk) ON CONFLICT (id) DO NOTHING"), {"id": f"ur_d{idx}", "i": slug, "rk": rk})
    await pg_async_session.commit()
    manifest = await build_dashboard_manifest(pg_async_session, user_id="u_bff", role="staff", institution_id=slug, modules=frozenset({"admissions"}))
    assert not any(w["module"] == "fees" for w in manifest["widgets"])


@pytest.mark.asyncio
async def test_failing_widget_isolates_status_error(pg_async_session):
    from app.modules.me.dashboard_service import build_dashboard_manifest
    slug = "bff-err"
    await _seed(pg_async_session, slug)
    await pg_async_session.execute(text("INSERT INTO user_roles (id,user_id,institution_id,role_key) VALUES ('ur_e','u_bff',:i,'admission_clerk') ON CONFLICT (id) DO NOTHING"), {"i": slug})
    await pg_async_session.commit()
    # Force an isolated failure in the admissions widget via a bad column
    from unittest.mock import patch
    from sqlalchemy import func
    real_count = func.count
    calls = {"n": 0}

    def flaky_count(*a, **k):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("simulated widget error")
        return real_count(*a, **k)

    with patch.object(func, "count", side_effect=flaky_count):
        manifest = await build_dashboard_manifest(pg_async_session, user_id="u_bff", role="staff", institution_id=slug, modules=frozenset({"admissions"}))
    errs = [w for w in manifest["widgets"] if w["status"] == "error"]
    assert errs
