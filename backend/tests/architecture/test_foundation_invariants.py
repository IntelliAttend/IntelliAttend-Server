"""F1 foundation invariants: no implicit platform bypass, no owner role in prod,
no hardcoded tenant fallback, and documented route classification.

These are source/config-level checks, not live deployment tests.
"""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.tenancy import manifest
from app.core.tenancy.context import (
    TenantContext,
    clear_tenant_context,
    set_tenant_context,
)
from app.core.tenant_session import _is_platform


@pytest.fixture
async def engine():
    import app.models.department  # noqa: F401 - register table in metadata
    from app.models.base import Base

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
async def session(engine):
    async with AsyncSession(engine, expire_on_commit=False) as s:
        yield s


@pytest.fixture(autouse=True)
def _tenant_context():
    set_tenant_context(TenantContext(tenant_id="tenant_a", user_id="u-1", role="admin"))
    yield
    clear_tenant_context()


@pytest.fixture(autouse=True)
async def _institution(session):
    from app.models.institution import Institution

    if (
        await session.execute(select(Institution).where(Institution.id == "tenant_a"))
    ).scalar_one_or_none() is None:
        session.add(
            Institution(
                id="tenant_a",
                name="Test School",
                code="test",
                slug="test-school",
                domain="test-school.edu",
                timezone="Asia/Kolkata",
                status="active",
            )
        )
        await session.commit()


class _Ctx:
    def __init__(self, *, status: str, role: str, institution_id: str | None):
        self.status = status
        self.role = role
        self.institution_id = institution_id


def test_platform_bypass_requires_explicit_platform_session(monkeypatch):
    # _is_platform reads the request-local tenant context from the module.
    import app.core.tenancy.context as context_module

    monkeypatch.setattr(
        context_module,
        "get_tenant_context",
        lambda: _Ctx(status="active", role="super_admin", institution_id="tenant_a"),
    )
    assert _is_platform() is False

    monkeypatch.setattr(
        context_module,
        "get_tenant_context",
        lambda: _Ctx(status="platform", role="super_admin", institution_id=None),
    )
    assert _is_platform() is True


def test_health_diag_is_classified_platform(monkeypatch):
    assert manifest.classify("/api/v1/health/diag") is manifest.RouteClass.PLATFORM
    assert manifest.classify("/api/v1/health") is manifest.RouteClass.PUBLIC


def test_production_requires_non_owner_runtime_role(monkeypatch):
    from app.core.database import assert_runtime_db_role

    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "DATABASE_URL", "postgresql://postgres@localhost/db")
    assert_runtime_db_role()

    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "DATABASE_URL", "postgresql://postgres@localhost/db")
    with pytest.raises(RuntimeError, match="RLS_RUNTIME_ROLE_REQUIRED"):
        assert_runtime_db_role()

    monkeypatch.setattr(
        settings,
        "DATABASE_URL",
        "postgresql://intelliattend_app@localhost/db",
    )
    assert_runtime_db_role()


@pytest.mark.asyncio
async def test_department_create_uses_tenant_context(session, engine, monkeypatch):
    from app.modules.departments.service import DepartmentService

    class _Factory:
        def __call__(self):
            return self

        async def __aenter__(self):
            self._s = AsyncSession(engine, expire_on_commit=False)
            return self._s

        async def __aexit__(self, exc_type, *args):
            if exc_type:
                await self._s.rollback()
            else:
                await self._s.commit()
            await self._s.close()

    monkeypatch.setattr(
        "app.modules.departments.service.get_session_factory", lambda: _Factory()
    )

    created = await DepartmentService.create_department(
        {"id": "dept-f0", "name": "Physics", "code": "PHY"}
    )
    assert created["institution_id"] == "tenant_a"
    assert created["institution_id"] != "mrcet"


def test_transport_tap_event_carries_institution_id():
    from app.schemas.transport_schema import TapRequest
    from app.services.transport_service import _tap_event

    req = TapRequest(card_uid="AABBCCDD")
    row = _tap_event(
        device_id=1,
        trip_id=1,
        req=req,
        direction="IN",
        detected=None,
        institution_id="tenant_a",
    )
    assert row.institution_id == "tenant_a"
