"""Stage 5 — explicit ID Card Institution Admin access proofs."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.core.tenancy.capabilities import Capability
from app.core.tenancy import capability_guard
from app.models.base import Base
from app.models.institution import Institution
from app.models.institution_module import InstitutionModule
from app.models.user import User
from app.modules import idcard_access


async def _db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        session.add_all([
            Institution(id="mrcet", slug="mrcet", name="MRCET", timezone="Asia/Kolkata", status="active"),
            Institution(id="other", slug="other", name="Other", timezone="Asia/Kolkata", status="active"),
            User(id="admin1", institution_id="mrcet", email="a@mrcet", name="Admin", role="admin",
                 auth_status="active", is_active=True),
            User(id="hod1", institution_id="mrcet", email="h@mrcet", name="HOD", role="hod",
                 auth_status="active", is_active=True),
            User(id="foreign", institution_id="other", email="f@other", name="Foreign", role="admin",
                 auth_status="active", is_active=True),
            InstitutionModule(institution_id="mrcet", module_code="admin_console", enabled=True, config={}),
            InstitutionModule(institution_id="mrcet", module_code="id_cards", enabled=True, config={}),
        ])
        await session.commit()
    return engine, factory


def _ctx(user_id="pa1", institution_id="mrcet", role="admin"):
    return SimpleNamespace(user_id=user_id, institution_id=institution_id, role=role, email="ops@x.com")


@pytest.mark.asyncio
async def test_admin_access_is_explicit_and_designation_alone_is_not_enough(monkeypatch):
    engine, factory = await _db()
    monkeypatch.setattr(idcard_access, "get_session_factory", lambda: factory)
    async with factory() as session:
        assert (await session.execute(
            __import__("sqlalchemy").select(idcard_access.IdcardInstitutionAdmin)
        )).scalars().all() == []
        from app.modules.idcard_access import _active_admin
        with pytest.raises(HTTPException) as exc:
            await _active_admin(_ctx(user_id="admin1"))
        assert exc.value.status_code == 403
    await engine.dispose()


@pytest.mark.asyncio
async def test_grant_revoke_and_scope_rules(monkeypatch):
    engine, factory = await _db()
    monkeypatch.setattr(idcard_access, "get_session_factory", lambda: factory)
    ctx = _ctx()
    async with factory() as session:
        grant = await idcard_access.platform_grant_admin(
            idcard_access.GrantAdminRequest(
                institution_id="mrcet", user_id="hod1", scope="INSTITUTION",
                designation="HOD", reason="explicit grant",
            ),
            (ctx, session),
        )
        assert grant["scope"] == "INSTITUTION" and grant["status"] == "ACTIVE"
        from app.modules.idcard_access import _active_admin
        assert await _active_admin(_ctx(user_id="hod1")) is not None

        dept = await idcard_access.platform_grant_admin(
            idcard_access.GrantAdminRequest(
                institution_id="mrcet", user_id="admin1", scope="DEPARTMENT",
                department_id="cse", designation="Admin", reason="department scope",
            ),
            (ctx, session),
        )
        assert dept["scope"] == "DEPARTMENT" and dept["department_id"] == "cse"

        revoked = await idcard_access.platform_revoke_admin(
            grant["id"], idcard_access.RevokeRequest(reason="no longer needed"),
            (ctx, session),
        )
        assert revoked["status"] == "REVOKED"
        with pytest.raises(HTTPException):
            await _active_admin(_ctx(user_id="hod1"))
    await engine.dispose()


@pytest.mark.asyncio
async def test_delegation_only_of_held_capabilities_and_deny_overrides(monkeypatch):
    engine, factory = await _db()
    monkeypatch.setattr(capability_guard, "get_session_factory", lambda: factory)
    caller = _ctx(user_id="admin1")
    async with factory() as session:
        await idcard_access.platform_grant_admin(
            idcard_access.GrantAdminRequest(
                institution_id="mrcet", user_id="admin1", reason="grant caller",
            ),
            (caller, session),
        )
        with pytest.raises(HTTPException) as exc:
            await idcard_access.tenant_delegate(
                idcard_access.DelegateRequest(
                    user_id="hod1", capability=Capability.ATTENDANCE_MARK.value,
                    allowed=True, reason="not held",
                ),
                caller, session,
            )
        assert exc.value.detail["error_code"] == "CANNOT_DELEGATE_UNHELD_CAPABILITY"

        from datetime import UTC, datetime
        from app.models.idcard_user_access import IdcardUserCapability
        session.add(IdcardUserCapability(
            institution_id="mrcet", user_id="admin1", capability=Capability.IDCARD_VIEW.value,
            effect="GRANT", granted_by="pa1", reason="test setup",
            created_at=datetime.now(UTC), updated_at=datetime.now(UTC),
        ))
        await session.flush()

        await idcard_access.tenant_delegate(
            idcard_access.DelegateRequest(
                user_id="hod1", capability=Capability.IDCARD_VIEW.value,
                allowed=False, reason="explicit denial",
            ),
            caller, session,
        )
        with pytest.raises(HTTPException):
            await capability_guard.ensure_capability(
                _ctx(user_id="hod1", role="hod"), Capability.IDCARD_VIEW
            )
    await engine.dispose()


@pytest.mark.asyncio
async def test_tenant_isolation_on_grant_and_delegate():
    engine, factory = await _db()
    ctx = _ctx()
    async with factory() as session:
        with pytest.raises(HTTPException) as exc:
            await idcard_access.platform_grant_admin(
                idcard_access.GrantAdminRequest(
                    institution_id="mrcet", user_id="foreign", reason="cross tenant",
                ),
                (ctx, session),
            )
        assert exc.value.status_code == 404
        await idcard_access.platform_grant_admin(
            idcard_access.GrantAdminRequest(
                institution_id="mrcet", user_id="admin1", reason="valid grant",
            ),
            (ctx, session),
        )
        with pytest.raises(HTTPException) as exc:
            await idcard_access.tenant_delegate(
                idcard_access.DelegateRequest(
                    user_id="foreign", capability=Capability.IDCARD_VIEW.value,
                    allowed=True, reason="cross tenant",
                ),
                _ctx(user_id="admin1"), session,
            )
        assert exc.value.status_code == 404
    await engine.dispose()
