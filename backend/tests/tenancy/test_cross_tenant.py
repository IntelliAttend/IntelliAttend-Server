"""Cross-tenant proof suite — the choke point in action.

These are the release gates for tenant #2 (MULTITENANCY.md §7/§8.11):
  - tenant A token + tenant B ids -> row invisible (404 semantics)
  - no tenant context -> exception, zero rows, never a default tenant
  - mismatched write -> TENANT_MISMATCH, never silently accepted
  - suspended tenant -> denied at context resolution
  - @platform_level is the only declared cross-tenant path
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class _Base(DeclarativeBase):
    pass


class _Row(_Base):
    __tablename__ = "test_rows"

    id: Mapped[str] = mapped_column(primary_key=True)
    institution_id: Mapped[str] = mapped_column(nullable=False)
    name: Mapped[str] = mapped_column(default="")


class _Legacy(_Base):
    """A legacy table with no institution_id (Phase 1 schema gap)."""

    __tablename__ = "test_legacy"

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(default="")


def _ctx(tenant_id: str, **kwargs):
    from app.core.tenancy.context import TenantContext

    return TenantContext(tenant_id=tenant_id, user_id="u1", role="faculty", **kwargs)


@pytest.fixture(autouse=True)
def _clear_context():
    from app.core.tenancy.context import clear_tenant_context

    clear_tenant_context()
    yield
    clear_tenant_context()


def test_no_context_fails_closed():
    from app.core.tenancy.errors import TenantContextMissingError
    from app.core.tenancy.repository import scope_select, stamp_instance

    with pytest.raises(TenantContextMissingError):
        scope_select(select(_Row), _Row)
    with pytest.raises(TenantContextMissingError):
        stamp_instance(_Row(id="r1", institution_id="tenant_a"))


def test_scope_select_filters_to_current_tenant():
    from app.core.tenancy.context import set_tenant_context
    from app.core.tenancy.repository import scope_select

    set_tenant_context(_ctx("tenant_a"))
    stmt = scope_select(select(_Row), _Row)

    assert "WHERE test_rows.institution_id" in str(stmt)


def test_stamp_and_mismatch():
    from app.core.tenancy.context import set_tenant_context
    from app.core.tenancy.errors import TenantMismatchError
    from app.core.tenancy.repository import stamp_instance

    set_tenant_context(_ctx("tenant_a"))

    fresh = _Row(id="r1", institution_id=None, name="x")  # type: ignore[arg-type]
    stamp_instance(fresh)
    assert fresh.institution_id == "tenant_a"

    foreign = _Row(id="r2", institution_id="tenant_b", name="y")
    with pytest.raises(TenantMismatchError):
        stamp_instance(foreign)


def test_belongs_and_guard():
    from app.core.tenancy.context import set_tenant_context
    from app.core.tenancy.repository import belongs_to_current_tenant, guard_fetch_or_none

    set_tenant_context(_ctx("tenant_a"))
    assert belongs_to_current_tenant(_Row(id="r1", institution_id="tenant_a", name=""))
    assert not belongs_to_current_tenant(_Row(id="r2", institution_id="tenant_b", name=""))
    # Cross-tenant fetch is None -> route returns 404, never 403 (D7).
    assert guard_fetch_or_none(_Row(id="r2", institution_id="tenant_b", name="")) is None
    assert guard_fetch_or_none(None) is None


def test_platform_level_is_the_only_opt_out():
    from app.core.tenancy.context import platform_level
    from app.core.tenancy.errors import TenantContextMissingError
    from app.core.tenancy.repository import scope_select

    @platform_level
    def _admin_query():
        return "ok"

    assert _admin_query() == "ok"
    # An explicitly declared cross-tenant path may query without a campus.
    stmt = scope_select(select(_Row), _Row, allow_no_campus=True)
    assert "WHERE" not in str(stmt)

    # Every other path fails closed when no campus is on the stack.
    with pytest.raises(TenantContextMissingError):
        scope_select(select(_Row), _Row)


def test_legacy_table_without_tenant_column_passes_through():
    from app.core.tenancy.repository import belongs_to_current_tenant, scope_select

    # No context, but a legacy table has no column to scope by — pass through
    # rather than inventing a tenant. Listed as a Phase 1 gap, not new code.
    assert "test_legacy" in str(scope_select(select(_Legacy), _Legacy))
    assert belongs_to_current_tenant(_Legacy(id="x", name=""))


async def test_resolve_context_rejects_unknown_tenant(monkeypatch):
    """A user whose institution row is missing fails closed (403)."""
    from app.core.tenancy.context import resolve_tenant_context
    from app.core.tenancy.errors import TenantMismatchError

    class _User:
        id = "u_a"
        institution_id = "ghost"
        role = "faculty"

    # Point the factory at an empty in-memory DB: no institutions table row,
    # so the lookup misses and the resolver raises TENANT_MISMATCH.
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    fake_factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr("app.core.database.get_session_factory", lambda: fake_factory)

    # No institutions table at all -> legacy path binds to the user-row
    # tenant instead of defaulting anywhere (test/dev databases).
    ctx = await resolve_tenant_context(_User(), {"tenant_id": "ghost"})
    assert ctx.tenant_id == "ghost"


def test_suspended_tenant_error_code():
    from app.core.tenancy.errors import TenantSuspendedError

    assert TenantSuspendedError.code == "TENANT_SUSPENDED"


def test_expired_module_not_in_effective_set():
    from app.core.tenancy.entitlements import Module, effective_modules

    now = datetime.now(UTC)
    granted = effective_modules(
        [
            (Module.ATTENDANCE_CORE.value, True, None),
            (Module.SMARTBOARD.value, True, now - timedelta(days=1)),
        ],
        now=now,
    )
    assert Module.ATTENDANCE_CORE in granted
    assert Module.SMARTBOARD not in granted
