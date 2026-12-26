"""Platform (super-admin) proofs — guard, validation, and ledger writes.

Unit-level: the HTTP layer is not booted here. The guard is tested directly;
service functions are exercised against an in-memory SQLite DB with the three
platform tables created.
"""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.tenancy.capabilities import ALL_CAPABILITIES, TEMPLATES, default_capabilities
from app.modules.platform.service import require_super_admin


def _ctx(role: str):
    return SimpleNamespace(role=role, user_id="u1", email="ops@x.com")


def test_require_super_admin_blocks_school_roles():
    require_super_admin(_ctx("super_admin"))  # must not raise
    for role in ("admin", "principal", "hod", "faculty", "student"):
        with pytest.raises(HTTPException) as exc:
            require_super_admin(_ctx(role))
        assert exc.value.status_code == 403


def test_templates_are_named_and_complete():
    assert set(TEMPLATES) == {"solo_operator", "departmental", "committee"}
    assert default_capabilities("solo_operator", "principal") == ALL_CAPABILITIES
    assert default_capabilities("bogus", "principal") == frozenset()
    assert default_capabilities("departmental", "accounts") != frozenset()


async def _session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    from app.models.base import Base
    from app.models.institution import Institution
    from app.models.institution_module import InstitutionModule
    from app.models.platform_audit import PlatformAuditEvent

    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, factory


async def test_create_institution_seeds_plan_modules_and_audits():
    from app.models.institution import Institution
    from app.modules.platform import service

    _, factory = await _session()
    async with factory() as session:
        created = await service.create_institution(
            session, name="Garden School", slug="garden", timezone="Asia/Kolkata",
            plan="campus_core", actor_id="ops1", actor_email="ops@x.com",
        )
        assert created["id"] == "garden"
        inst = await session.get(Institution, "garden")
        # A new tenant is NOT live. It is `provisioning`: it has an identity,
        # a plan and a set of roles, and nothing else. It becomes `active`
        # only after the readiness gate passes.
        assert inst is not None and inst.status == "provisioning"
        assert created["state"] == "provisioning"
        rows = await service.list_audit(session, institution_id="garden")
        assert any(r["action"] == "TENANT_CREATED" for r in rows)
        created_event = next(r for r in rows if r["action"] == "TENANT_CREATED")
        assert created_event["detail"]["lifecycle_state"] == "provisioning"


async def test_activate_rejects_missing_dependency():
    from app.modules.platform import service

    _, factory = await _session()
    async with factory() as session:
        await service.create_institution(
            session, name="Garden School", slug="garden", timezone="Asia/Kolkata",
            plan="campus_core", actor_id="ops1", actor_email="ops@x.com",
        )
        # media_push requires smartboard (and transitively core) — garden has core only.
        with pytest.raises(HTTPException) as exc:
            await service.set_module(
                session, institution_id="garden", module_code="media_push",
                enabled=True, plan_code=None, actor_id="ops1", actor_email="ops@x.com",
            )
        assert exc.value.status_code == 400
        assert exc.value.detail["error_code"] == "MODULE_DEPENDENCY"


async def test_dashboard_returns_platform_only_shape():
    from app.modules.platform import service

    _, factory = await _session()
    async with factory() as session:
        d = await service.dashboard(session)
    assert set(d) >= {
        "live_tenants", "suspended", "archived", "modules_shipping",
        "expiring", "attention", "recent_activity",
    }
    # Tenant operational metrics must never reach Super Admin.
    for forbidden in ("users_total", "users_by_role", "sessions_today",
                      "boards_online", "boards_total", "boards_dark"):
        assert forbidden not in d
    assert isinstance(d["expiring"], list)


async def test_capability_toggle_persists_into_matrix():
    from app.modules.platform import service

    _, factory = await _session()
    async with factory() as session:
        await service.create_institution(
            session, name="Garden School", slug="garden", timezone="Asia/Kolkata",
            plan="campus_core", actor_id="ops1", actor_email="ops@x.com",
        )
        await service.set_capability(
            session, institution_id="garden", persona="faculty",
            capability="session.create", allowed=False, reason="test revoke", actor_id="ops1", actor_email="ops@x.com",
        )
        matrix = await service.get_matrix(session, institution_id="garden")
        assert matrix["matrix"]["faculty"]["session.create"] is False
        await service.set_capability(
            session, institution_id="garden", persona="faculty",
            capability="session.create", allowed=True, reason="test grant", actor_id="ops1", actor_email="ops@x.com",
        )
        matrix = await service.get_matrix(session, institution_id="garden")
        assert matrix["matrix"]["faculty"]["session.create"] is True


async def test_set_status_refuses_an_illegal_move():
    """`set_status` is no longer a bare column write.

    It used to be `inst.status = status`, so a tenant could be suspended
    from `provisioning`, or moved straight from `archived` to `active`
    with no onboarding performed. It is now a thin adapter over the
    lifecycle machine, so it can only perform a move the machine
    declares - and the moves that need a gate or a reason are refused
    here with a pointer to the transition route.
    """
    from app.modules.platform import service

    _, factory = await _session()
    async with factory() as session:
        await service.create_institution(
            session, name="Garden School", slug="garden", timezone="Asia/Kolkata",
            plan="campus_core", actor_id="ops1", actor_email="ops@x.com",
        )

        # `suspended` is not reachable in one step from `provisioning`.
        with pytest.raises(HTTPException) as exc:
            await service.set_status(
                session, institution_id="garden", status="suspended",
                actor_id="ops1", actor_email="ops@x.com",
            )
        assert exc.value.status_code == 409
        assert exc.value.detail["error_code"] == "ILLEGAL_TRANSITION"

        # `archived` is never a one-step move: offboarding is a process.
        with pytest.raises(HTTPException) as exc:
            await service.set_status(
                session, institution_id="garden", status="archived",
                actor_id="ops1", actor_email="ops@x.com",
            )
        assert exc.value.status_code == 409
