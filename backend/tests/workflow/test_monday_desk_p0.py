"""Monday desk P0 regressions: blank roll, commit latency, accountant role, operator provisioning."""

import asyncio
import logging
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.rbac.permissions import Permission
from app.core.rbac.policies import ROLE_PERMISSIONS
from app.core.rbac.system_roles import ROLE_AXIS, ROLE_PRESETS, SYSTEM_ROLES
from app.core.tenancy.entitlements import Module, effective_modules, validate_activation
from app.models.base import Base
from app.models.institution import Institution
from app.services.admission_service import AdmissionService

TENANT = "desk_tenant"


async def _async_value(value):
    return value


def test_f1_three_consecutive_blank_roll_numbers_are_distinct():
    rolls = [
        AdmissionService.resolve_enrolment_roll("", f"ADM00000{i}")
        for i in (1, 2, 3)
    ]
    assert rolls == ["ADM000001", "ADM000002", "ADM000003"]
    assert len(set(rolls)) == 3
    assert AdmissionService.resolve_enrolment_roll("  roll-7 ", "ADM000004") == "ROLL-7"


@pytest.mark.asyncio
async def test_f1_three_back_to_back_blank_roll_commits_succeed(monkeypatch):
    """Three blank-roll /commit calls must allocate distinct admission_no and roll."""
    from app.core import outbox as outbox_module
    from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context
    from app.models.academic_term import AcademicTerm
    from app.models.workflow import WorkflowDefinition, WorkflowTransition

    set_tenant_context(TenantContext(tenant_id=TENANT, user_id="u-1", role="admin"))
    outbox_module._HANDLERS.clear()
    monkeypatch.setattr(
        AdmissionService, "_notify_guardian",
        staticmethod(lambda session, admission, action, **kw: _async_value({"recorded": False})),
    )
    monkeypatch.setattr(
        "app.services.admission_onboarding.send_onboarding_link",
        lambda *a, **kw: _async_value({"sent": False}),
    )
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            session.add(Institution(
                id=TENANT, slug="desk-school", name="Desk School", timezone="Asia/Kolkata",
                status="active",
            ))
            session.add(AcademicTerm(
                id="term-1", institution_id=TENANT, code="T1", name="Term 1",
                academic_year="2026-27", semester="I", term_scheme="semester", status="active",
            ))
            session.add(WorkflowDefinition(
                id="admission.approval", module_code="admissions", entity="admission",
                name="Admission approval", initial_state="draft", version=1, is_active=True,
            ))
            session.add(WorkflowTransition(
                workflow_code="admission.approval", from_state="draft", action="commit",
                to_state="student", required_capability="admission:enrol",
                is_terminal=True, order=0,
            ))
            await session.commit()

            results = []
            for i, blank_roll in enumerate(("", "   ", "\t\n")):
                result = await AdmissionService.commit_admission(
                    {
                        "student_name": f"Blank Roll {i}",
                        "roll_number": blank_roll,
                        "academic_year": "2026-27",
                    },
                    actor_id="u-1",
                    actor_capabilities=["admission:submit", "admission:enrol"],
                    session=session,
                )
                results.append((result["admission_no"], result["roll_number"]))
            await session.commit()

            numbers = [r[0] for r in results]
            rolls = [r[1] for r in results]
            assert len(set(numbers)) == 3
            assert rolls == numbers
            assert all(r for r in rolls)
    finally:
        clear_tenant_context()
        await engine.dispose()


@pytest.mark.asyncio
async def test_f2_outbox_handler_timeout_is_bounded(monkeypatch):
    """A hanging inline outbox handler cannot stall /admissions/commit."""
    from app.core import outbox as outbox_module
    from app.core.outbox import Outbox
    from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context
    from app.models.domain_event import DomainEventRecord

    set_tenant_context(TenantContext(tenant_id=TENANT, user_id="u-1", role="admin"))
    outbox_module._HANDLERS.clear()
    monkeypatch.setattr(outbox_module, "HANDLER_TIMEOUT_SECONDS", 0.05)

    @Outbox.register("desk.slow")
    async def _slow(session, event):
        await asyncio.sleep(5)

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        async with async_sessionmaker(engine)() as session:
            started = datetime.now(UTC)
            event = await Outbox.publish_and_dispatch(
                session, event_type="desk.slow", aggregate_type="test", aggregate_id="1",
            )
            assert (datetime.now(UTC) - started).total_seconds() < 2
            assert event.status == "failed"
            assert "exceeded" in (event.last_error or "")
            # The caller's transaction stays usable for its own writes.
            row = await session.scalar(
                select(DomainEventRecord).where(DomainEventRecord.id == event.id)
            )
            assert row is not None
    finally:
        outbox_module._HANDLERS.clear()
        clear_tenant_context()
        await engine.dispose()


def test_f2_commit_phase_logs_warn_when_slow(caplog):
    from app.services import admission_service

    with caplog.at_level(logging.WARNING, logger=admission_service.logger.name):
        admission_service._log_phase("enrol", admission_service._time.perf_counter() - 3.5, "adm-1")
    assert any("admission commit phase slow" in r.message for r in caplog.records)


def test_f3_accountant_role_is_least_privilege():
    grants = {p.value for p in ROLE_PERMISSIONS["accountant"]}
    assert "accountant" in {r.key for r in SYSTEM_ROLES}
    assert ROLE_AXIS["accountant"] == "academic"
    assert "accountant" in next(p.roles for p in ROLE_PRESETS if p.key == "departmental")
    catalog = {r.key: {p.value for p in r.permissions} for r in SYSTEM_ROLES}
    assert catalog["accountant"] == grants

    assert {
        Permission.ADMISSION_VIEW.value,
        Permission.ADMISSION_SUBMIT.value,
        Permission.ADMISSION_ENROL.value,
        Permission.FEE_VIEW.value,
        Permission.FEE_COLLECT.value,
        Permission.FEE_MANAGE.value,
        Permission.REFUND_SUBMIT.value,
        Permission.REPORT_VIEW.value,
        Permission.DEPARTMENT_VIEW.value,
        Permission.ACADEMIC_VIEW.value,
        # Read-only institution settings: feeds wizard/shell dropdowns
        # (GET /institution/settings). CONFIG_UPDATE stays denied below.
        Permission.CONFIG_VIEW.value,
    } <= grants
    assert not (grants & {
        Permission.CONFIG_UPDATE.value,
        Permission.USER_CREATE.value,
        Permission.USER_UPDATE.value,
        Permission.TENANT_UPDATE.value,
        Permission.WORKFLOW_ADMIN.value,
        Permission.REFUND_APPROVE.value,
        Permission.REFUND_PAY.value,
        Permission.ADMISSION_APPROVE.value,
        Permission.ADMISSION_DELETE.value,
        Permission.EMPLOYEE_SALARY_MANAGE.value,
        Permission.STORES_PURCHASE_MANAGE.value,
        Permission.HOSTEL_ALLOCATE.value,
        Permission.EXAM_PUBLISH.value,
    })
    assert not any(g.startswith("platform") for g in grants)


def test_f4_admissions_and_fees_do_not_require_attendance_core():
    validate_activation({Module.ADMIN_CONSOLE, Module.ADMISSIONS, Module.FEES})
    assert effective_modules(
        [
            (Module.ADMIN_CONSOLE.value, True, None),
            (Module.ADMISSIONS.value, True, None),
            (Module.FEES.value, True, None),
        ],
        now=datetime.now(UTC),
    ) == frozenset({Module.ADMIN_CONSOLE, Module.ADMISSIONS, Module.FEES})


@pytest.fixture(autouse=True)
def _fresh_global_engine():
    import app.core.database as db

    if db._engine is not None:
        db._engine.sync_engine.dispose()
        db._engine = None
    db._async_session_factory = None
    yield


@pytest.fixture
async def desk_engine():
    from app.models.idempotency import IdempotencyKey  # noqa: F401 - register table
    from app.models.institution_setting import InstitutionSetting  # noqa: F401 - register table

    eng = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield eng
    await eng.dispose()


@pytest.fixture
async def desk_session(desk_engine):
    async with AsyncSession(desk_engine, expire_on_commit=False) as s:
        yield s


@pytest.fixture(autouse=True)
def _tenant_context():
    from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context

    set_tenant_context(TenantContext(tenant_id=TENANT, user_id="u-1", role="admin"))
    yield
    clear_tenant_context()


@pytest.fixture
async def _seed_accountant_desk(desk_session):
    from app.core.rbac.system_roles import seed_institution_roles
    from app.models.academic_term import AcademicTerm
    from app.models.admission import Admission
    from app.models.campus import Campus
    from app.models.institution_module import InstitutionModule
    from app.models.user_campus import UserCampus
    from app.models.institution_role import InstitutionRole, UserRole
    from app.models.user import User

    desk_session.add(Institution(
        id=TENANT, slug="desk-school", name="Desk School",
        timezone="Asia/Kolkata", status="active",
    ))
    desk_session.add(User(
        id="u-1", institution_id=TENANT, email="accountant@desk.edu",
        name="Desk Accountant", role="admin", firebase_uid="fb-accountant",
        auth_status="active", is_active=True,
    ))
    for code in ("admin_console", "admissions", "fees"):
        desk_session.add(InstitutionModule(institution_id=TENANT, module_code=code, enabled=True))
    await desk_session.flush()
    await seed_institution_roles(desk_session, TENANT)
    role = await desk_session.get(InstitutionRole, (TENANT, "accountant"))
    assert role is not None and role.use_static_floor is False
    desk_session.add(UserRole(
        id="ur_acc_1", institution_id=TENANT, user_id="u-1", role_key="accountant",
        granted_by="ops",
    ))
    desk_session.add(Campus(id="c-desk", institution_id=TENANT, name="Main", code="MAIN", is_active=True))
    desk_session.add(UserCampus(user_id="u-1", campus_id="c-desk", institution_id=TENANT, is_default=True))
    desk_session.add(Admission(
        id="adm-desk-1", institution_id=TENANT, campus_id="c-desk",
        application_no="APP-DESK-1", state="enrolled",
        student_name="Desk Student", student_id="stu-desk-1",
        academic_year="2026-27",
    ))
    desk_session.add(AcademicTerm(
        id="term-1", institution_id=TENANT, code="T1", name="Term 1",
        academic_year="2026-27", semester="I", term_scheme="semester", status="active",
    ))
    await desk_session.commit()


@pytest.fixture
def accountant_client(desk_engine, _seed_accountant_desk, monkeypatch):
    """HTTP client authenticated as an `accountant` on a desk-only tenant."""
    from app.models.user import User

    class _SessionScope:
        async def __aenter__(self):
            self._s = AsyncSession(desk_engine, expire_on_commit=False)
            return self._s

        async def __aexit__(self, exc_type, *args):
            if exc_type:
                await self._s.rollback()
            else:
                await self._s.commit()
            await self._s.close()

    class _Factory:
        def __call__(self):
            return _SessionScope()

    import importlib

    factory = _Factory()
    for module_name in (
        "app.core.database",
        "app.modules.admissions.router",
        "app.modules.fees.router",
        "app.modules.sections.router",
        "app.modules.campuses.router",
        "app.modules.academics.router",
        "app.modules.students.router",
        "app.modules.sections.service",
        "app.modules.students.service",
        "app.modules.settings.service",
        "app.modules.institution_settings.router",
    ):
        monkeypatch.setattr(
            importlib.import_module(module_name),
            "get_session_factory",
            lambda: factory,
            raising=False,
        )

    async def fake_verify(_token):
        return {"uid": "fb-accountant", "email": "accountant@desk.edu"}

    async def fake_get_user_by_firebase_uid(_self, uid):
        async with AsyncSession(desk_engine, expire_on_commit=False) as s:
            r = await s.execute(select(User).where(User.firebase_uid == uid))
            return r.scalar_one_or_none()

    async def fake_get_user_by_email(_self, email):
        async with AsyncSession(desk_engine, expire_on_commit=False) as s:
            r = await s.execute(select(User).where(User.email == email))
            return r.scalar_one_or_none()

    monkeypatch.setattr("app.core.authorization._verify_firebase_token", fake_verify)
    monkeypatch.setattr(
        "app.repositories.user_repository.UserRepository.get_user_by_firebase_uid",
        fake_get_user_by_firebase_uid,
    )
    monkeypatch.setattr(
        "app.repositories.user_repository.UserRepository.get_user_by_email",
        fake_get_user_by_email,
    )
    monkeypatch.setattr(
        "app.repositories.user_repository.UserRepository.backfill_firebase_uid",
        lambda *args, **kwargs: _async_value(None),
    )

    import main as app_module
    with TestClient(app_module.app) as c:
        c.headers.update({"Authorization": "Bearer test-token"})
        yield c
    app_module.app.dependency_overrides.clear()


def test_f3_accountant_desk_http_200s_and_403s(accountant_client):
    """Accountant can run admissions + fees desk, and nothing else."""
    client = accountant_client

    r = client.get("/api/v1/admissions")
    assert r.status_code == 200, r.text

    r = client.post(
        "/api/v1/fees/receipts",
        json={"student_id": "stu-desk-1", "amount": 500, "mode": "cash", "academic_year": "2026-27"},
        headers={"Idempotency-Key": "desk-collect-1"},
    )
    assert r.status_code == 200, r.text
    receipt_id = r.json()["id"]

    r = client.get(f"/api/v1/fees/receipts/{receipt_id}/print")
    assert r.status_code == 200, r.text

    r = client.get("/api/v1/fees/reports/collection-daily")
    assert r.status_code == 200, r.text

    # Institution defaults read feeds the wizard/shell dropdowns; writes 403.
    r = client.get("/api/v1/institution/settings")
    assert r.status_code == 200, r.text

    assert client.get("/api/v2/admin/sections").status_code == 200
    assert client.get("/api/v1/academics/terms").status_code == 200
    assert client.get("/api/v1/campuses").status_code == 200
    assert client.get("/api/v2/admin/students").status_code == 200

    assert client.put("/api/v2/admin/settings", json={"x": "y"}).status_code == 403
    assert client.post(
        "/api/v1/access/role-assignments",
        json={"user_id": "u-1", "persona": "admin", "scope_type": "department", "scope_id": "d1"},
    ).status_code == 403
    assert client.get("/api/v1/employees").status_code == 403
    assert client.get("/api/v1/exams/cycles").status_code == 403
    assert client.get("/api/v1/platform/institutions").status_code == 403


@pytest.mark.asyncio
async def test_f3_f4_shared_lifecycle_routes_open_on_desk_only_tenant():
    from app.core.tenancy.context import (
        TenantContext,
        clear_tenant_context,
        gated_any_route,
        get_required_tenant,
        set_tenant_context,
    )
    from app.core.tenancy.errors import ModuleNotEnabledError
    from app.modules.me.router import NAVIGATION, _nav_permitted

    gate = gated_any_route(
        Module.ATTENDANCE_CORE, Module.ADMISSIONS, Module.FEES, Module.EXAMINATIONS
    )
    set_tenant_context(TenantContext(
        tenant_id=TENANT, role="accountant",
        modules=frozenset({Module.ADMIN_CONSOLE, Module.ADMISSIONS, Module.FEES}),
    ))
    try:
        assert await gate(ctx=SimpleNamespace()) is get_required_tenant()
    finally:
        clear_tenant_context()
    set_tenant_context(TenantContext(tenant_id=TENANT, role="accountant", modules=frozenset()))
    try:
        with pytest.raises(ModuleNotEnabledError):
            await gate(ctx=SimpleNamespace())
    finally:
        clear_tenant_context()

    visible = {
        n["route"] for n in NAVIGATION
        if _nav_permitted(
            n,
            modules={"admin_console", "admissions", "fees"},
            permissions=set(p.value for p in ROLE_PERMISSIONS["accountant"]),
            capability_denied=set(),
            axis="academic",
        )
    }
    assert "/dashboard/academic/admissions" in visible
    assert "/dashboard/academic/fees" in visible


@pytest.mark.asyncio
async def test_f3_operator_provisioning_allowed_on_active_unit(monkeypatch):
    import importlib

    platform_router = importlib.import_module("app.modules.platform.router")
    from app.modules.platform import setup_service

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with factory() as session:
        session.add(Institution(id="active-desk", slug="active-desk", name="Active Desk", timezone="Asia/Kolkata", status="active"))
        session.add(Institution(id="prelive-desk", slug="prelive-desk", name="Pre-live Desk", timezone="Asia/Kolkata", status="provisioning"))
        await session.commit()

    monkeypatch.setattr(platform_router, "get_session_factory", lambda: factory)

    async def _fake_provision(session, **kw):
        return dict(kw)

    monkeypatch.setattr(setup_service, "provision_operator", _fake_provision)

    ctx = SimpleNamespace(user_id="ops", email="ops@x.com", role="super_admin")
    body = SimpleNamespace(institution_id="active-desk", name="Desk Accountant",
                           email="accountant@desk.local", responsibilities=[{"role": "accountant"}])
    out = await platform_router.provision_operator(body, ctx)
    assert out["email"] == "accountant@desk.local"

    body_prelive = SimpleNamespace(**{**vars(body), "institution_id": "prelive-desk"})
    with pytest.raises(HTTPException) as exc:
        await platform_router.provision_operator(body_prelive, ctx)
    assert exc.value.status_code == 403
    assert exc.value.detail["error_code"] == "HANDOVER_GATE_BLOCKED"

    body_bad = SimpleNamespace(**{**vars(body), "responsibilities": [{"role": "super_admin"}]})
    with pytest.raises(HTTPException) as exc:
        await platform_router.provision_operator(body_bad, ctx)
    assert exc.value.status_code == 400
    assert exc.value.detail["error_code"] == "INVALID_OPERATOR_ROLE"
    await engine.dispose()


@pytest.mark.asyncio
async def test_f3_provision_operator_creates_orm_user_role_row(monkeypatch):
    """setup_service.provision_operator must not shadow the ORM UserRole class."""
    import importlib

    setup_service = importlib.import_module("app.modules.platform.setup_service")
    from app.models.institution_role import UserRole as UserRoleRow
    from app.models.user import User

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with factory() as session:
        session.add(Institution(id="live-desk", slug="live-desk", name="Live Desk",
                                timezone="Asia/Kolkata", status="active"))
        await session.commit()

    deleted: list[str] = []

    class _FirebaseAuth:
        EmailAlreadyExistsError = type("EmailAlreadyExistsError", (Exception,), {})

        @staticmethod
        def create_user(email, password, display_name):
            return SimpleNamespace(uid=f"fb_{email.split('@')[0]}")

        @staticmethod
        def delete_user(uid):
            deleted.append(uid)
            return None

    import firebase_admin

    monkeypatch.setattr(firebase_admin, "auth", _FirebaseAuth, raising=False)
    from app.services.admin.board_admin_service import BoardAdminService

    monkeypatch.setattr(BoardAdminService, "_generate_temp_password",
                        staticmethod(lambda: "TempPass!123"))
    monkeypatch.setattr(BoardAdminService, "_verify_firebase_credentials",
                        staticmethod(lambda email, pw: True))

    async with factory() as session:
        out = await setup_service.provision_operator(
            session, institution_id="live-desk", name="QA Desk Accountant",
            email="qa-desk-accountant@intelliattend.local",
            responsibilities=[{"role": "accountant"}],
            actor_id="ops", actor_email="ops@x.com",
        )
        assert out["email"] == "qa-desk-accountant@intelliattend.local"
        user = await session.scalar(select(User).where(User.email == out["email"]))
        assert user is not None and user.firebase_uid == "fb_qa-desk-accountant"
        role = await session.scalar(
            select(UserRoleRow).where(UserRoleRow.user_id == user.id, UserRoleRow.role_key == "accountant")
        )
        assert role is not None
        # Pre-existing unit lacked the accountant role row: seeding created it
        # together with its permission grants before assignment.
        from app.models.institution_role import InstitutionRole, InstitutionRolePermission

        inst_role = await session.get(InstitutionRole, ("live-desk", "accountant"))
        assert inst_role is not None
        perms = (
            await session.execute(
                select(InstitutionRolePermission).where(
                    InstitutionRolePermission.institution_id == "live-desk",
                    InstitutionRolePermission.role_key == "accountant",
                )
            )
        ).scalars().all()
        assert perms

        admin_out = await setup_service.provision_operator(
            session, institution_id="live-desk", name="QA Desk Admin",
            email="qa-desk-admin@intelliattend.local",
            responsibilities=[{"role": "admin"}],
            actor_id="ops", actor_email="ops@x.com",
        )
        admin_user = await session.scalar(select(User).where(User.email == admin_out["email"]))
        assert admin_user is not None
        admin_role = await session.scalar(
            select(UserRoleRow).where(UserRoleRow.user_id == admin_user.id, UserRoleRow.role_key == "admin")
        )
        assert admin_role is not None
    assert deleted == []
    await engine.dispose()


@pytest.mark.asyncio
async def test_f3_provision_operator_deletes_firebase_user_on_db_failure(monkeypatch):
    """Any DB failure after Firebase creation must delete the orphan account."""
    import importlib

    setup_service = importlib.import_module("app.modules.platform.setup_service")
    from app.models.user import User

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with factory() as session:
        session.add(Institution(id="fail-desk", slug="fail-desk", name="Fail Desk",
                                timezone="Asia/Kolkata", status="active"))
        await session.commit()

    deleted: list[str] = []

    class _FirebaseAuth:
        EmailAlreadyExistsError = type("EmailAlreadyExistsError", (Exception,), {})

        @staticmethod
        def create_user(email, password, display_name):
            return SimpleNamespace(uid="fb_orphan_check")

        @staticmethod
        def delete_user(uid):
            deleted.append(uid)
            return None

    import firebase_admin

    monkeypatch.setattr(firebase_admin, "auth", _FirebaseAuth, raising=False)
    from app.services.admin.board_admin_service import BoardAdminService

    monkeypatch.setattr(BoardAdminService, "_generate_temp_password",
                        staticmethod(lambda: "TempPass!123"))
    monkeypatch.setattr(BoardAdminService, "_verify_firebase_credentials",
                        staticmethod(lambda email, pw: True))

    async def _boom(*args, **kwargs):
        raise RuntimeError("audit insert failed")

    monkeypatch.setattr(setup_service, "record_audit", _boom)

    async with factory() as session:
        with pytest.raises(RuntimeError, match="audit insert failed"):
            await setup_service.provision_operator(
                session, institution_id="fail-desk", name="QA Orphan",
                email="qa-orphan@intelliattend.local",
                responsibilities=[{"role": "accountant"}],
                actor_id="ops", actor_email="ops@x.com",
            )
    assert deleted == ["fb_orphan_check"]
    async with factory() as session:
        assert await session.scalar(
            select(User).where(User.email == "qa-orphan@intelliattend.local")
        ) is None
    await engine.dispose()


def test_cors_preflight_allows_idempotency_key(accountant_client):
    """Browser idempotency-key mutations must pass CORS preflight.

    Real-Chrome staging run: OPTIONS /api/v1/admissions/commit returned
    400 because Idempotency-Key was missing from allow_headers, so the
    browser blocked the commit entirely.
    """
    from app.core.config import settings

    origins = [o for o in (settings.CORS_ORIGINS or []) if o.startswith("http")]
    origin = origins[0] if origins else "https://school-dev.intelliattend.app"
    r = accountant_client.options(
        "/api/v1/admissions/commit",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type,idempotency-key,x-institution-id",
        },
    )
    assert r.status_code == 200, r.text
    assert r.headers.get("access-control-allow-origin") == origin
    assert "idempotency-key" in r.headers.get("access-control-allow-headers", "").lower()
