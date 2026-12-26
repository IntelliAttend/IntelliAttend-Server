"""E4.3: two-tenant PostgreSQL runtime verification.

A superuser bypasses RLS, so the assertions run as the NOBYPASSRLS runtime
role `intelliattend_app`, exactly like production. Uses asyncpg/SQLAlchemy only
(the tenancy test package requires psycopg, which is not installed here).
"""

from __future__ import annotations

import json
import os
import zipfile
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.services.tenant_export_service import build_export_bundle

TENANT_A = "export_a"
TENANT_B = "export_b"
RUNTIME_ROLE = "intelliattend_app"

pytestmark = pytest.mark.postgres


def _async_url() -> str:
    url = os.getenv("DATABASE_URL", "")
    if not url or url.startswith("sqlite"):
        pytest.skip("no PostgreSQL configured (set DATABASE_URL to a postgres:// URL)")
    for prefix in ("postgresql+asyncpg://", "postgresql+psycopg://", "postgresql+psycopg2://"):
        if url.startswith(prefix):
            return "postgresql+asyncpg://" + url[len(prefix) :]
    if url.startswith(("postgresql://", "postgres://")):
        return "postgresql+asyncpg://" + url.split("://", 1)[1]
    pytest.skip("DATABASE_URL is not a PostgreSQL URL")


async def _prepare(engine, role: str) -> None:
    """Create the runtime role and seed one row per tenant."""
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "DO $$ BEGIN IF NOT EXISTS "
                "(SELECT 1 FROM pg_roles WHERE rolname = 'intelliattend_app') "
                "THEN CREATE ROLE intelliattend_app NOLOGIN NOSUPERUSER "
                "NOBYPASSRLS NOCREATEDB NOCREATEROLE; END IF; END $$;"
            )
        )
        await conn.execute(
            text(
                "ALTER ROLE intelliattend_app NOSUPERUSER NOBYPASSRLS "
                "NOCREATEDB NOCREATEROLE"
            )
        )
        await conn.execute(text("GRANT USAGE ON SCHEMA public TO intelliattend_app"))
        await conn.execute(
            text(
                "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public "
                "TO intelliattend_app"
            )
        )
        await conn.execute(
            text("GRANT intelliattend_app TO current_user")
        )

    async with engine.begin() as conn:
        for tenant, slug, code in (
            (TENANT_A, "export-a", "ex_a"),
            (TENANT_B, "export-b", "ex_b"),
        ):
            await conn.execute(
                text("SELECT set_config('app.current_institution_id', :t, true)"),
                {"t": tenant},
            )
            await conn.execute(
                text(
                    "INSERT INTO organizations (id, name, slug, status) "
                    "VALUES (:org_id, 'Export Group', :org_slug, 'active') ON CONFLICT (id) DO NOTHING"
                ),
                {"org_id": f"org_{tenant}", "org_slug": f"org-{slug}"},
            )
            await conn.execute(
                text(
                    "INSERT INTO institutions (id, organization_id, name, code, slug, legal_name, "
                    "display_name, institution_type, timezone, isolation_mode, status, "
                    "country, fiscal_year_start_month, progression_rule, created_at, "
                    "updated_at) VALUES (:t, :org_id, 'Export Test', :code, :slug, 'Export Test', "
                    "'Export Test', 'college', 'UTC', 'pool', 'active', 'IN', 7, "
                    "'annual_grade', now(), now()) ON CONFLICT (id) DO UPDATE "
                    "SET status='active'"
                ),
                {"t": tenant, "org_id": f"org_{tenant}", "code": code, "slug": slug},
            )
            await conn.execute(
                text(
                    "INSERT INTO departments (id, institution_id, name, code, created_at) "
                    "VALUES (:id, :t, 'Export Dept', :code, now()) "
                    "ON CONFLICT (id) DO NOTHING"
                ),
                {"id": f"dept_{tenant}", "t": tenant, "code": code},
            )


@pytest.mark.asyncio
async def test_export_a_has_full_footprint_and_zero_b_rows():
    from app.core.tenancy.context import tenant_scope

    admin_engine = create_async_engine(_async_url())
    try:
        await _prepare(admin_engine, RUNTIME_ROLE)
        async with admin_engine.connect() as conn:
            await conn.execute(text("SET LOCAL ROLE intelliattend_app"))
            async with AsyncSession(bind=conn, expire_on_commit=False) as session:
                # The hook owns this variable in production; the probe sets it
                # explicitly because the connection already began its txn.
                await session.execute(
                    text("SELECT set_config('app.current_institution_id', :tid, true)"),
                    {"tid": TENANT_A},
                )
                with tenant_scope(TENANT_A, role="super_admin", status="active"):
                    bundle = await build_export_bundle(session, TENANT_A)
    finally:
        await admin_engine.dispose()

    bundle.archive.seek(0)
    with zipfile.ZipFile(bundle.archive) as zf:
        names = zf.namelist()
        manifest = json.loads(zf.read("manifest.json"))
        contents = {name: zf.read(name) for name in names if name.endswith(".jsonl")}

    assert "departments.jsonl" in names
    assert "platform_audit_events.jsonl" not in names
    assert any(row["table"] == "departments" and row["rows"] >= 1 for row in manifest["tables"])
    assert manifest["total_rows"] >= 1
    assert manifest["institution"]["id"] == TENANT_A
    assert TENANT_B not in json.dumps(manifest)

    for payload in contents.values():
        for line in payload.splitlines():
            assert str(json.loads(line).get("institution_id")) == TENANT_A


@pytest.mark.asyncio
async def test_suspended_a_is_blocked_everywhere_while_b_is_unaffected(monkeypatch):
    from fastapi import HTTPException

    from app.core import authorization as auth_module
    from app.core.tenancy import websocket_auth
    from app.core.tenancy.context import clear_tenant_context
    from app.core.tenancy.errors import TenantSuspendedError
    from app.core.tenancy.lifecycle_gate import assert_tenant_live

    admin_engine = create_async_engine(_async_url())
    try:
        await _prepare(admin_engine, RUNTIME_ROLE)
        async with admin_engine.begin() as conn:
            await conn.execute(
                text("UPDATE institutions SET status='suspended' WHERE id = :t"),
                {"t": TENANT_A},
            )
        try:
            async with admin_engine.connect() as conn:
                await conn.execute(text("SET LOCAL ROLE intelliattend_app"))
                async with AsyncSession(bind=conn, expire_on_commit=False) as session:
                    with pytest.raises(TenantSuspendedError):
                        await assert_tenant_live(TENANT_A, session=session)
                    assert await assert_tenant_live(TENANT_B, session=session) == "active"

                    # WebSocket binding (also used for ticket redemption).
                    async def user_a(user_id, session=None):
                        return TENANT_A

                    async def user_b(user_id, session=None):
                        return TENANT_B

                    monkeypatch.setattr(websocket_auth, "user_tenant", user_a)
                    with pytest.raises(TenantSuspendedError):
                        await websocket_auth.bind_tenant_context(
                            "u-a", "faculty", session=session
                        )
                    clear_tenant_context()

                    monkeypatch.setattr(websocket_auth, "user_tenant", user_b)
                    assert (
                        await websocket_auth.bind_tenant_context(
                            "u-b", "faculty", session=session
                        )
                        == TENANT_B
                    )
                    clear_tenant_context()

                    # ita_ API token path for the same two campuses.
                    monkeypatch.setattr(
                        "app.core.database.get_session_factory",
                        lambda: async_sessionmaker(admin_engine, expire_on_commit=False),
                    )

                    async def token_for(plaintext):
                        tenant = TENANT_A if plaintext == "ita_a" else TENANT_B
                        return {
                            "institution_id": tenant,
                            "permissions": [],
                            "modules": [],
                            "scope_class": "institution",
                            "token_id": "tok",
                        }

                    monkeypatch.setattr(
                        "app.modules.platform.tokens_service.resolve_token_access",
                        lambda sess, plaintext: token_for(plaintext),
                    )
                    request = SimpleNamespace(state=SimpleNamespace())
                    with pytest.raises(HTTPException) as exc:
                        await auth_module._authorize_api_token(request, "ita_a", None)
                    assert exc.value.detail["error_code"] == "TENANT_SUSPENDED"
                    clear_tenant_context()

                    ctx_b = await auth_module._authorize_api_token(
                        request, "ita_b", None
                    )
                    assert ctx_b.institution_id == TENANT_B
                    clear_tenant_context()
        finally:
            async with admin_engine.begin() as conn:
                await conn.execute(
                    text("UPDATE institutions SET status='active' WHERE id = :t"),
                    {"t": TENANT_A},
                )
    finally:
        await admin_engine.dispose()
