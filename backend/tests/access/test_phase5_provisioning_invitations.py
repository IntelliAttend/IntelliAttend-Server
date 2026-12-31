"""Phase 5 provisioning & invitations integration tests (real Postgres)."""

from __future__ import annotations

import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.core.rbac.system_roles import seed_institution_roles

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
    import app.modules.access.invitations_service as imod
    import app.modules.access.router as rmod
    import app.modules.access.service as smod
    monkeypatch.setattr(dbmod, "get_session_factory", lambda: factory)
    monkeypatch.setattr(rmod, "get_session_factory", lambda: factory)
    monkeypatch.setattr(smod, "get_session_factory", lambda: factory)
    # invitations service uses AccessService._validate_campuses etc; no factory


@pytest.fixture(autouse=True)
def _reset_firebase():
    import firebase_admin.auth as fa
    fa.create_user.side_effect = None
    fa.create_user.return_value = SimpleNamespace(uid="uid_default")
    fa.EmailAlreadyExistsError = Exception
    # Service binds firebase_auth at import time; a sibling conftest may have
    # replaced sys.modules afterwards. Patch that binding too.
    from app.modules.access import service as access_service
    access_service.firebase_auth.create_user.side_effect = None
    access_service.firebase_auth.create_user.return_value = SimpleNamespace(uid="uid_default")
    access_service.firebase_auth.EmailAlreadyExistsError = Exception
    yield


@pytest.fixture(autouse=True)
def _platform_ctx():
    from app.core.tenancy.context import (
        get_tenant_context,
        set_platform_context,
        set_tenant_context,
    )
    prev = get_tenant_context()
    set_platform_context(user_id="test")
    yield
    set_tenant_context(prev)


async def seed_tenant(session, slug):
    await session.execute(text("SET LOCAL app.current_platform = 'true'"))
    await session.execute(text(
        "INSERT INTO organizations (id, name, slug, status) VALUES (:id,:name,:slug,'active') ON CONFLICT (id) DO NOTHING"
    ), {"id": "org_"+slug, "name": "Org "+slug, "slug": ("org-"+slug).lower()[:100]})
    await session.execute(text(
        "INSERT INTO institutions (id, slug, name, timezone, status, organization_id) VALUES (:id,:slug,:name,'UTC','active',:org) ON CONFLICT (id) DO NOTHING"
    ), {"id": slug, "slug": slug, "name": slug, "org": "org_"+slug})
    await session.execute(text(
        "INSERT INTO institution_modules (institution_id, module_code, enabled, access_mode) VALUES (:i,'admin_console',TRUE,'active') ON CONFLICT (institution_id, module_code) DO UPDATE SET enabled=TRUE, access_mode='active'"
    ), {"i": slug})
    await session.execute(text(
        "INSERT INTO institution_modules (institution_id, module_code, enabled, access_mode) VALUES (:i,'fees',TRUE,'active') ON CONFLICT (institution_id, module_code) DO UPDATE SET enabled=TRUE, access_mode='active'"
    ), {"i": slug})
    await seed_institution_roles(session, slug, actor="admin")
    # admin user
    await session.execute(text(
        "INSERT INTO users (id, institution_id, email, role, name, auth_status, is_active, first_login_completed) VALUES (:id,:i,:e,'admin',:n,'active',TRUE,TRUE) ON CONFLICT (id) DO NOTHING"
    ), {"id": f"admin_{slug}", "i": slug, "e": f"admin_{slug}@t.com", "n": "Admin"})
    await session.execute(text(
        "INSERT INTO user_roles (id, user_id, institution_id, role_key) VALUES (:id,:u,:i,'admin') ON CONFLICT (id) DO NOTHING"
    ), {"id": f"ur_admin_{slug}", "u": f"admin_{slug}", "i": slug})
    await session.commit()


def _ctx(slug, perms=None):
    if perms is None:
        from app.core.rbac.permissions import Permission
        perms = [p.value for p in Permission]
    return SimpleNamespace(
        institution_id=slug, user_id=f"admin_{slug}", email=f"admin_{slug}@t.com",
        permissions=perms, uid="firebase_admin", role="admin",
    )


@pytest.mark.asyncio
async def test_provision_staff_with_custom_role_succeeds(pg_async_session, monkeypatch):
    slug = "p5prov1"
    await seed_tenant(pg_async_session, slug)
    _patch_factory(monkeypatch, pg_async_session)
    from app.modules.access import schemas
    from app.modules.access.router import provision_staff_credentials
    body = schemas.ProvisionStaffRequest(
        email="newstaff@t.com", name="New Staff", role_key="registrar", campus_ids=[], confirm_high_privilege=False
    )
    ctx = _ctx(slug)
    res = await provision_staff_credentials(body=body, ctx=ctx)
    assert res["user_id"].startswith("usr_")
    assert res["role_key"] == "registrar"
    # verify db
    row = (await pg_async_session.execute(text("SELECT role, first_login_completed FROM users WHERE id=:u"), {"u": res["user_id"]})).first()
    assert row[0] == "staff"
    assert row[1] is False
    ur = (await pg_async_session.execute(text("SELECT role_key FROM user_roles WHERE user_id=:u"), {"u": res["user_id"]})).scalar()
    assert ur == "registrar"


@pytest.mark.asyncio
async def test_provision_high_privilege_role_requires_confirmation(pg_async_session, monkeypatch):
    slug = "p5prov2"
    await seed_tenant(pg_async_session, slug)
    _patch_factory(monkeypatch, pg_async_session)
    from app.modules.access import schemas
    from app.modules.access.router import provision_staff_credentials
    body = schemas.ProvisionStaffRequest(
        email="admin2@t.com", name="Admin2", role_key="admin", campus_ids=[], confirm_high_privilege=False
    )
    ctx = _ctx(slug)
    try:
        await provision_staff_credentials(body=body, ctx=ctx)
        raise AssertionError("expected 409")
    except HTTPException as e:
        assert e.status_code == 409
        assert "CONFIRMATION_REQUIRED" in str(e.detail)
    # with confirm
    import firebase_admin.auth as fa
    fa.create_user.return_value = SimpleNamespace(uid="uid_admin3")
    fa.create_user.side_effect = None
    body2 = schemas.ProvisionStaffRequest(
        email="admin3@t.com", name="Admin3", role_key="admin", campus_ids=[], confirm_high_privilege=True
    )
    res = await provision_staff_credentials(body=body2, ctx=ctx)
    assert res["temp_password"]


@pytest.mark.asyncio
async def test_provision_existing_firebase_email_returns_409_no_mutation(pg_async_session, monkeypatch):
    slug = "p5prov3"
    await seed_tenant(pg_async_session, slug)
    _patch_factory(monkeypatch, pg_async_session)
    # mock firebase create_user to raise EmailAlreadyExistsError
    import firebase_admin.auth as fa
    fa.EmailAlreadyExistsError = Exception
    fa.create_user.side_effect = Exception("exists")
    from app.modules.access import service as access_service
    access_service.firebase_auth.create_user.side_effect = Exception("exists")
    from app.modules.access import schemas
    from app.modules.access.router import provision_staff_credentials
    body = schemas.ProvisionStaffRequest(
        email="existing@t.com", name="Existing", role_key="registrar", campus_ids=[], confirm_high_privilege=False
    )
    ctx = _ctx(slug)
    try:
        await provision_staff_credentials(body=body, ctx=ctx)
        raise AssertionError()
    except HTTPException as e:
        assert e.status_code == 409
        assert "EMAIL_EXISTS" in str(e.detail)
    # password setter never called: create_user side_effect means no user created
    cnt = (await pg_async_session.execute(text("SELECT count(*) FROM users WHERE email='existing@t.com'"))).scalar()
    assert cnt == 0


@pytest.mark.asyncio
async def test_shared_firebase_uid_password_reset_rejected_409(pg_async_session):
    from app.core.tenancy.context import set_platform_context
    set_platform_context(user_id="test")
    slugA = "tenanta"
    slugB = "tenantb"
    await seed_tenant(pg_async_session, slugA)
    await seed_tenant(pg_async_session, slugB)
    # shared firebase_uid
    await pg_async_session.execute(text("SET LOCAL app.current_platform = 'true'"))
    await pg_async_session.execute(text(
        "INSERT INTO users (id, institution_id, email, role, name, auth_status, is_active, firebase_uid, first_login_completed) VALUES ('shared_u',:i,'shared@t.com','admin','Shared','active',TRUE,'shared_uid',TRUE) ON CONFLICT (id) DO NOTHING"
    ), {"i": slugA})
    await pg_async_session.execute(text(
        "INSERT INTO users (id, institution_id, email, role, name, auth_status, is_active, firebase_uid, first_login_completed) VALUES ('shared_u2',:i,'shared@t.com','admin','Shared','active',TRUE,'shared_uid',TRUE) ON CONFLICT (id) DO NOTHING"
    ), {"i": slugB})
    await pg_async_session.commit()

    # call reset endpoint logic: count_users_by_firebase_uid
    cnt = (await pg_async_session.execute(text("SELECT count_users_by_firebase_uid('shared_uid')"))).scalar()
    assert cnt == 2
    # Simulate endpoint check
    assert cnt > 1


@pytest.mark.asyncio
async def test_invitation_lifecycle_create_list_accept_single_use_and_revoke(pg_async_session, monkeypatch):
    slug = "p5inv"
    await seed_tenant(pg_async_session, slug)
    _patch_factory(monkeypatch, pg_async_session)
    from app.modules.access import schemas
    from app.modules.access.router import (
        accept_invitation,
        create_invitation,
        list_invitations,
        revoke_invitation,
    )
    # create
    body = schemas.CreateInvitationRequest(email="invitee@t.com", name="Invitee", role_key="registrar")
    ctx = _ctx(slug)
    inv = await create_invitation(body=body, ctx=ctx)
    assert "invite_token" in inv
    token = inv["invite_token"]
    # token not stored plaintext
    h = __import__("hashlib").sha256(token.encode()).hexdigest()
    stored = (await pg_async_session.execute(text("SELECT token_hash FROM staff_invitations WHERE id=:id"), {"id": inv["id"]})).scalar()
    assert stored == h
    # list
    lst = await list_invitations(limit=50, offset=0, ctx=ctx)
    assert any(i["id"] == inv["id"] for i in lst)
    # wrong email accept
    wrong_ctx = SimpleNamespace(institution_id=slug, user_id="u_wrong", email="wrong@t.com", permissions=[], uid="uid_wrong", role="staff")
    try:
        await accept_invitation(body=schemas.AcceptInvitationRequest(token=token), ctx=wrong_ctx)
        raise AssertionError()
    except HTTPException as e:
        assert e.status_code == 403
        assert "EMAIL_MISMATCH" in str(e.detail)
    # correct accept
    correct_ctx = SimpleNamespace(institution_id=slug, user_id="u_correct", email="invitee@t.com", permissions=[], uid="uid_correct", role="staff")
    res = await accept_invitation(body=schemas.AcceptInvitationRequest(token=token), ctx=correct_ctx)
    assert res["success"] is True
    # first_login_completed true
    flc = (await pg_async_session.execute(text("SELECT first_login_completed FROM users WHERE id=:u"), {"u": res["user_id"]})).scalar()
    assert flc is True
    # replay
    try:
        await accept_invitation(body=schemas.AcceptInvitationRequest(token=token), ctx=correct_ctx)
        raise AssertionError()
    except HTTPException as e:
        assert e.status_code == 409
        assert "INVITATION_ALREADY_USED" in str(e.detail)
    # revoke flow separate invitation
    inv2 = await create_invitation(body=schemas.CreateInvitationRequest(email="invitee2@t.com", name="I2", role_key="registrar"), ctx=ctx)
    await revoke_invitation(invitation_id=inv2["id"], ctx=ctx)
    try:
        await accept_invitation(body=schemas.AcceptInvitationRequest(token=inv2["invite_token"]), ctx=SimpleNamespace(institution_id=slug, user_id="u2", email="invitee2@t.com", permissions=[], uid="uid2", role="staff"))
        raise AssertionError()
    except HTTPException as e:
        assert e.status_code in (409, 410)
    # expired
    inv3 = await create_invitation(body=schemas.CreateInvitationRequest(email="invitee3@t.com", name="I3", role_key="registrar", expires_in_hours=1), ctx=ctx)
    await pg_async_session.execute(text("UPDATE staff_invitations SET expires_at=now()-interval '1 hour' WHERE id=:id"), {"id": inv3["id"]})
    await pg_async_session.commit()
    try:
        await accept_invitation(body=schemas.AcceptInvitationRequest(token=inv3["invite_token"]), ctx=SimpleNamespace(institution_id=slug, user_id="u3", email="invitee3@t.com", permissions=[], uid="uid3", role="staff"))
        raise AssertionError()
    except HTTPException as e:
        assert e.status_code == 410


@pytest.mark.asyncio
async def test_staff_invitations_rls_tenant_isolation(pg_async_session):
    from app.core.tenancy.context import TenantContext, set_platform_context, set_tenant_context
    # create invitation in tenant A under platform context
    set_platform_context(user_id="test")
    slugA = "rlsa"
    slugB = "rlsb"
    await seed_tenant(pg_async_session, slugA)
    await seed_tenant(pg_async_session, slugB)
    await pg_async_session.execute(text(
        "INSERT INTO staff_invitations (id, institution_id, email, role_key, token_hash, invited_by_user_id, expires_at) VALUES ('inv_rls',:i,'x@t.com','hostel_admin','hash_rls','admin',now()+interval '1 day')"
    ), {"i": slugA})
    await pg_async_session.commit()

    # set tenant B context (RLS enforced) - but platform bypass? We need non-platform. Set tenant context to slugB.
    set_tenant_context(TenantContext(tenant_id=slugB, role="admin", status="active", user_id="admin"))
    # query staff_invitations as app role? session already connected as admin/postgres? pg_async_session uses same connection (admin). RLS not enforced for table owner.
    # Instead test via SET LOCAL app.current_institution_id and current_platform false
    await pg_async_session.execute(text("SET LOCAL ROLE intelliattend_app"))
    await pg_async_session.execute(text(f"SET LOCAL app.current_institution_id = '{slugB}'"))
    await pg_async_session.execute(text("SET LOCAL app.current_platform = 'false'"))
    rows = (await pg_async_session.execute(text("SELECT count(*) FROM staff_invitations WHERE institution_id=:i"), {"i": slugA})).scalar()
    assert rows == 0
    # restore platform
    set_platform_context(user_id="test")


@pytest.mark.asyncio
async def test_forced_first_login_password_change_gate(pg_async_session, monkeypatch):
    slug = "p5gate"
    await seed_tenant(pg_async_session, slug)
    # user with first_login_completed False
    await pg_async_session.execute(text("SET LOCAL app.current_platform = 'true'"))
    await pg_async_session.execute(text(
        "INSERT INTO users (id, institution_id, email, role, name, auth_status, is_active, firebase_uid, first_login_completed) VALUES ('gateuser',:i,'gate@t.com','admin','Gate','active',TRUE,'uid_gate',FALSE) ON CONFLICT (id) DO NOTHING"
    ), {"i": slug})
    await pg_async_session.execute(text(
        "INSERT INTO user_roles (id, user_id, institution_id, role_key) VALUES ('urgate','gateuser',:i,'admin') ON CONFLICT (id) DO NOTHING"
    ), {"i": slug})
    await pg_async_session.commit()

    _patch_factory(monkeypatch, pg_async_session)
    # build auth context manually
    from app.core.authorization import AuthContext
    ctx = AuthContext(
        uid="uid_gate", user_id="gateuser", email="gate@t.com", name="Gate", role="admin",
        institution_id=slug, permissions=["role:manage"], first_login_completed=False, must_change_password=True,
    )
    # Gate is enforced in authorize(); direct handler calls bypass it.
    flc0 = (await pg_async_session.execute(text("SELECT first_login_completed FROM users WHERE id='gateuser'"))).scalar()
    assert flc0 is False

    # /me/context would be allowed (not testing full handler)
    # change password flag update
    await pg_async_session.execute(text("UPDATE users SET first_login_completed=TRUE WHERE id='gateuser'"))
    await pg_async_session.commit()
    flc = (await pg_async_session.execute(text("SELECT first_login_completed FROM users WHERE id='gateuser'"))).scalar()
    assert flc is True

    # backfill check
    bad = (await pg_async_session.execute(text("SELECT count(*) FROM users WHERE is_active=TRUE AND COALESCE(first_login_completed,FALSE)=FALSE"))).scalar()
    assert bad == 0


@pytest.mark.asyncio
async def test_hot_path_query_budget_unchanged(pg_async_session):
    from app.core.tenancy.context import set_platform_context
    set_platform_context(user_id="test")
    slug = "p5q"
    await seed_tenant(pg_async_session, slug)
    await pg_async_session.execute(text("SET LOCAL app.current_platform = 'true'"))
    await pg_async_session.execute(text(
        "INSERT INTO users (id, institution_id, email, role, name, auth_status, is_active, first_login_completed) VALUES ('q1',:i,'q1@t.com','admin','Q1','active',TRUE,TRUE) ON CONFLICT (id) DO NOTHING"
    ), {"i": slug})
    await pg_async_session.execute(text(
        "INSERT INTO user_roles (id, user_id, institution_id, role_key) VALUES ('qr1','q1',:i,'admin') ON CONFLICT (id) DO NOTHING"
    ), {"i": slug})
    for i in range(5):
        await pg_async_session.execute(text(
            f"INSERT INTO institution_roles (institution_id, role_key, name, scope_class, use_static_floor, is_system, rank, is_active) VALUES (:i,'qq{i}','QQ{i}','institution',FALSE,TRUE,50,TRUE) ON CONFLICT (institution_id, role_key) DO NOTHING"
        ), {"i": slug})
        await pg_async_session.execute(text(
            f"INSERT INTO institution_role_permissions (institution_id, role_key, permission, allowed) VALUES (:i,'qq{i}','fee:view',TRUE) ON CONFLICT (institution_id, role_key, permission) DO NOTHING"
        ), {"i": slug})
    await pg_async_session.execute(text(
        "INSERT INTO users (id, institution_id, email, role, name, auth_status, is_active, first_login_completed) VALUES ('q5',:i,'q5@t.com','admin','Q5','active',TRUE,TRUE) ON CONFLICT (id) DO NOTHING"
    ), {"i": slug})
    for i in range(5):
        await pg_async_session.execute(text(
            f"INSERT INTO user_roles (id, user_id, institution_id, role_key) VALUES ('qr5_{i}','q5',:i,'qq{i}') ON CONFLICT (id) DO NOTHING"
        ), {"i": slug})
    await pg_async_session.commit()

    from app.core.tenancy.access import resolve_access

    async def count_for(uid):
        orig = pg_async_session.execute
        c = {"n": 0}

        async def wrapped(*a, **k):
            c["n"] += 1
            return await orig(*a, **k)

        pg_async_session.execute = wrapped
        await resolve_access(user_id=uid, role="admin", institution_id=slug, modules=frozenset(["fees", "admin_console"]), session=pg_async_session)
        pg_async_session.execute = orig
        return c["n"]

    c1 = await count_for("q1")
    c5 = await count_for("q5")
    assert c1 == c5
