"""Permission resolution — fail closed.

`_resolve_permissions` decides what a person may actually do here. It
combines the roles they hold, what this campus bought, and their own
overrides.

The rule it must obey: **a failure must never widen access.**

The static role map is the platform's default. For a tenant that has
defined its own roles, that map is usually **broader** than the tenant's
configuration — a tenant that narrowed "faculty" to marking attendance
would, on a resolver failure, get the platform's full faculty permission
set instead. So an exception in the resolver denies rather than falls
back.

    python -m pytest tests/core/test_permission_resolution.py -v
"""

import pytest

from app.core.authorization import _resolve_permissions
from app.core.tenancy.context import TenantContext


class _User:
    """The parts of a user row the resolver reads."""

    def __init__(self, user_id: str = "u-1", role: str = "faculty") -> None:
        self.id = user_id
        self.role = role


class _Access:
    def __init__(self, permissions: list[str]) -> None:
        self.permissions = permissions


@pytest.fixture
def tenant() -> TenantContext:
    return TenantContext(tenant_id="inst-1", slug="school")


async def _patch_resolver(monkeypatch, behaviour):
    """Replace the resolver the function imports, locally."""
    from app.core.tenancy import access as access_module

    async def _resolve(*args, **kwargs):
        return await behaviour(*args, **kwargs)

    monkeypatch.setattr(access_module, "resolve_access", _resolve)


class TestFailsClosed:
    async def test_an_exception_denies_everything(self, monkeypatch, tenant):
        """The whole point: a resolver failure must not grant access."""

        async def _boom(*args, **kwargs):
            raise RuntimeError("the database is briefly unavailable")

        await _patch_resolver(monkeypatch, _boom)

        result = await _resolve_permissions(
            _User(), tenant, fallback=["session:create", "attendance:view"]
        )

        assert result == [], (
            "a resolver failure must deny every permission, not fall back to "
            "the platform's static role map"
        )

    async def test_the_denial_is_logged(self, monkeypatch, tenant, caplog):
        async def _boom(*args, **kwargs):
            raise RuntimeError("nope")

        await _patch_resolver(monkeypatch, _boom)

        with caplog.at_level("ERROR"):
            await _resolve_permissions(_User(), tenant, fallback=["session:create"])

        assert any("DENYING" in record.message for record in caplog.records), (
            "a denial must be visible in the log, not silent"
        )

    async def test_a_wrongly_typed_result_does_not_pass_through(self, monkeypatch, tenant):
        """A resolver that answers with something unusable is still a failure."""

        async def _garbage(*args, **kwargs):
            return object()

        await _patch_resolver(monkeypatch, _garbage)

        result = await _resolve_permissions(
            _User(), tenant, fallback=["session:create"]
        )

        assert result == []


class TestTheLegitimateFallback:
    async def test_a_platform_operator_keeps_the_static_map(
        self, monkeypatch
    ):
        """No tenant on the stack: the static map is the right answer.

        A platform operator runs context-free, across every tenant, and
        has no institution whose roles could narrow them.
        """

        async def _never_called(*args, **kwargs):
            raise AssertionError("the resolver must not be consulted")

        await _patch_resolver(monkeypatch, _never_called)

        result = await _resolve_permissions(
            _User(role="super_admin"),
            None,
            fallback=["tenant:create", "platform:audit"],
        )

        assert result == ["tenant:create", "platform:audit"]

    async def test_an_empty_tenant_id_keeps_the_static_map(self, monkeypatch):
        async def _never_called(*args, **kwargs):
            raise AssertionError("the resolver must not be consulted")

        await _patch_resolver(monkeypatch, _never_called)

        empty = TenantContext(tenant_id="", slug="")

        result = await _resolve_permissions(
            _User(), empty, fallback=["session:create"]
        )

        assert result == ["session:create"]


class TestTheHappyPath:
    async def test_the_resolved_permissions_are_used(self, monkeypatch, tenant):
        async def _ok(*args, **kwargs):
            return _Access(["attendance:view", "session:create"])

        await _patch_resolver(monkeypatch, _ok)

        result = await _resolve_permissions(
            _User(), tenant, fallback=["should:not:be:used"]
        )

        assert result == ["attendance:view", "session:create"]

    async def test_the_result_is_sorted(self, monkeypatch, tenant):
        async def _ok(*args, **kwargs):
            return _Access(["z:last", "a:first", "m:middle"])

        await _patch_resolver(monkeypatch, _ok)

        result = await _resolve_permissions(_User(), tenant, fallback=[])

        assert result == ["a:first", "m:middle", "z:last"]
