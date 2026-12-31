import os
"""Step A prod-readiness regressions: Redis tenant scoping, secret hygiene,
shared gateway host/origin resolution, and deploy traceability.
"""

import logging
from contextlib import asynccontextmanager
from datetime import date

import pytest

pytestmark = pytest.mark.skipif(os.getenv("INTELLIATTEND_TEST_POSTGRES") == "1", reason="SQLite-only fixture harness; covered by CI Test job")

from app.core.tenancy.context import (  # noqa: E402
    TenantContext,
    clear_tenant_context,
    set_tenant_context,
)


class _FakeRedis:
    """Minimal in-memory async Redis for key-layout regressions (no extra deps)."""

    def __init__(self):
        self.strings: dict[str, str] = {}
        self.sets: dict[str, set[str]] = {}
        self.published: list[tuple] = []

    async def get(self, key):
        return self.strings.get(key)

    async def set(self, key, value, ex=None):
        self.strings[key] = str(value)

    async def setex(self, key, ttl, value):
        self.strings[key] = str(value)

    async def delete(self, *keys):
        for key in keys:
            self.strings.pop(key, None)
            self.sets.pop(key, None)

    async def exists(self, key):
        return int(key in self.strings or key in self.sets)

    async def keys(self, pattern="*"):
        import fnmatch

        return [k for k in (*self.strings, *self.sets) if fnmatch.fnmatch(k, pattern)]

    async def scan(self, cursor=0, match="*", count=100):
        return 0, await self.keys(match)

    async def sadd(self, key, *values):
        self.sets.setdefault(key, set()).update(str(v) for v in values)

    async def smembers(self, key):
        return set(self.sets.get(key, set()))

    async def srem(self, key, *values):
        self.sets.get(key, set()).difference_update(str(v) for v in values)

    async def expire(self, key, ttl):
        return 1

    async def publish(self, channel, payload):
        self.published.append((channel, payload))
        return 0

    async def ping(self):
        return True

    def pipeline(self):
        outer = self

        class _Pipe:
            def __init__(self):
                self.ops = []

            def delete(self, *keys):
                self.ops.append(("delete", keys))

            def srem(self, key, *values):
                self.ops.append(("srem", key, values))

            async def execute(self):
                for op in self.ops:
                    if op[0] == "delete":
                        await outer.delete(*op[1])
                    elif op[0] == "srem":
                        await outer.srem(op[1], *op[2])

        return _Pipe()

    async def close(self):
        pass


@pytest.fixture
def fake_redis(monkeypatch):
    from app.core import redis as redis_core

    client = _FakeRedis()
    monkeypatch.setattr(redis_core, "redis_client", client, raising=False)
    yield client


@pytest.fixture
def tenant():
    def _set(tenant_id: str | None):
        if tenant_id is None:
            clear_tenant_context()
        else:
            set_tenant_context(
                TenantContext(tenant_id=tenant_id, user_id="u1", role="teacher", status="active")
            )

    yield _set
    clear_tenant_context()


@pytest.mark.asyncio
async def test_timetable_overrides_are_isolated_and_fail_closed(fake_redis, tenant):
    from app.services.common.timetable_override_cache import (
        get_cached_overrides,
        set_cached_overrides,
    )

    today = date(2026, 12, 26)

    tenant(None)
    await set_cached_overrides(today, {"a": 1})
    assert await get_cached_overrides(today) is None
    assert await fake_redis.keys("*") == []

    tenant("mrcet")
    await set_cached_overrides(today, {"mrcet": True})

    tenant("shantiniketan")
    assert await get_cached_overrides(today) is None
    await set_cached_overrides(today, {"shantiniketan": True})

    tenant("mrcet")
    assert await get_cached_overrides(today) == {"mrcet": True}
    assert await fake_redis.exists("timetable:overrides:2026-12-26") == 0


@pytest.mark.asyncio
async def test_active_sessions_and_secrets_are_tenant_scoped(fake_redis, tenant, monkeypatch):
    from app.services.auth import active_sessions_service as svc
    from app.services.auth.active_sessions_service import ActiveSessionsService
    from app.services.runtime_state_store import runtime_state_store

    async def _fake_get_active(session_id):
        return {"session_id": session_id}

    monkeypatch.setattr(ActiveSessionsService, "get_active_session", _fake_get_active)

    tenant("mrcet")
    await ActiveSessionsService.activate_session("sess-a", "secret-a")
    await runtime_state_store.add_active_session("sess-a")

    tenant("shantiniketan")
    await ActiveSessionsService.activate_session("sess-b", "secret-b")
    await runtime_state_store.add_active_session("sess-b")

    assert await ActiveSessionsService.get_all_active_sessions() == ["sess-b"]
    assert '"secret": "secret-a"' in await fake_redis.get("t:mrcet:session_secret:sess-a")
    assert '"secret": "secret-b"' in await fake_redis.get("t:shantiniketan:session_secret:sess-b")
    assert await fake_redis.exists("active_sessions:ids") == 0
    assert await fake_redis.exists("session_secret:sess-a") == 0

    tenant("mrcet")
    await ActiveSessionsService.end_active_session("sess-a")
    assert all(ch != "student:events" for ch, *_ in fake_redis.published)
    assert await ActiveSessionsService.get_all_active_sessions() == []


@pytest.mark.asyncio
async def test_manifest_keys_are_tenant_scoped(fake_redis, tenant):
    from app.core.redis import tenant_key

    tenant("mrcet")
    key_a = tenant_key("manifest", "fac@mrcet.edu")
    tenant("shantiniketan")
    key_b = tenant_key("manifest", "fac@mrcet.edu")
    assert key_a != key_b
    assert key_a == "t:mrcet:manifest:fac@mrcet.edu"
    assert key_b == "t:shantiniketan:manifest:fac@mrcet.edu"


@pytest.mark.asyncio
async def test_board_config_and_hydration_invalidation_are_tenant_scoped(fake_redis, tenant):
    from app.services.board.board_config_service import (
        board_config_key,
        flush_board_config_cache,
    )
    from app.services.common.cache_invalidator import invalidate_all_hydration
    from app.services.common.hydration_base import set_cache

    tenant("mrcet")
    key_a = board_config_key("board-a")
    await fake_redis.set(key_a, "{}")
    await set_cache("student:u-a", {"v": 1})

    tenant("shantiniketan")
    key_b = board_config_key("board-b")
    await fake_redis.set(key_b, "{}")
    await set_cache("student:u-b", {"v": 2})

    await flush_board_config_cache()
    await invalidate_all_hydration()

    assert await fake_redis.exists(key_b) == 0
    assert await fake_redis.get("t:shantiniketan:hydrate:student:u-b") is None
    assert await fake_redis.get(key_a) == "{}"
    assert await fake_redis.get("t:mrcet:hydrate:student:u-a") is not None


@pytest.mark.asyncio
async def test_redis_and_error_tracking_never_log_secrets(monkeypatch, caplog):
    from app.core import redis as redis_core
    from app.core import config as config_mod
    from app.core.observability import error_tracking

    class FakeConnPool:
        connection_kwargs = {"host": "redis.internal", "port": 6379, "db": 0}

    class FakeRedis:
        connection_pool = FakeConnPool()

        async def ping(self):
            return True

    monkeypatch.setattr(config_mod.settings, "REDIS_URL", "redis://:REDIS_PASSWORD_123@redis.internal:6379/0")
    monkeypatch.setattr(redis_core.redis, "from_url", lambda *a, **k: FakeRedis())
    monkeypatch.setattr(config_mod.settings, "SENTRY_DSN", None)
    monkeypatch.setattr(config_mod.settings, "GLITCHTIP_DSN", "https://DSN_SECRET_456@glitchtip.example/1")
    with caplog.at_level(logging.INFO):
        await redis_core.init_redis()
        # sentry_sdk is optional; only assert when installed.
        try:
            import sentry_sdk
        except ImportError:
            pass
        else:
            called = []
            monkeypatch.setattr(sentry_sdk, "init", lambda **kw: called.append(kw))
            error_tracking.init_error_tracking()
            assert called and called[0]["dsn"] == "https://DSN_SECRET_456@glitchtip.example/1"

    text = caplog.text
    assert "REDIS_PASSWORD_123" not in text
    assert "DSN_SECRET_456" not in text
    assert "Error tracking initialized (Sentry/GlitchTip)" in text


class _Result:
    def __init__(self, rows):
        self._rows = rows
        self._scalar = False

    def scalars(self):
        self._scalar = True
        return self

    def first(self):
        if not self._rows:
            return None
        return self._rows[0] if self._scalar else tuple(self._rows)

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None


class _FakeOrgSession:
    """Answers the exact domain/slug lookups host.py makes, from an in-memory DB."""

    def __init__(self, data):
        self.data = data

    async def execute(self, stmt):
        table = stmt.get_final_froms()[0].name
        param = next(iter(stmt.compile().params.values()), None)
        return _Result(self.data.get(table, {}).get(param, []))


@pytest.mark.asyncio
async def test_shared_gateway_resolves_forwarded_and_validated_origin(monkeypatch):
    from app.core import database
    from app.core.config import settings
    from app.core.tenancy import host

    data = {
        "organization_domains": {"shantiniketan.intelliattend.app": ["org_shanti"]},
        "institution_domains": {},
        "organizations": {},
        "institutions": {"mrcet": ["inst_mrcet", None]},
    }
    @asynccontextmanager
    async def _factory():
        yield _FakeOrgSession(data)

    monkeypatch.setattr(database, "get_session_factory", lambda: _factory)
    monkeypatch.setattr(settings, "SHARED_API_GATEWAY_HOSTS", ["api.intelliattend.app", "api-stage.intelliattend.app"])

    class Req:
        def __init__(self, headers):
            self.headers = headers

    # X-Forwarded-Host preferred over Origin
    res = await host.resolve_host_from_request(Req({
        "host": "api.intelliattend.app",
        "x-forwarded-host": "mrcet.intelliattend.app",
        "origin": "https://shantiniketan.intelliattend.app",
    }))
    assert res.institution_id == "inst_mrcet"

    # Registered Origin fallback
    res = await host.resolve_host_from_request(Req({
        "host": "api.intelliattend.app",
        "origin": "https://shantiniketan.intelliattend.app",
    }))
    assert res.organization_id == "org_shanti"

    # Spoofed / unregistered origins resolve empty
    for bad in ("https://evil.example", "https://unknown.intelliattend.app"):
        res = await host.resolve_host_from_request(Req({
            "host": "api.intelliattend.app",
            "origin": bad,
        }))
        assert res == host.HostResolution()

    # Non-gateway host keeps existing behaviour
    res = await host.resolve_host_from_request(Req({"host": "mrcet.intelliattend.app"}))
    assert res.institution_id == "inst_mrcet"


def test_health_exposes_deploy_traceability():
    from fastapi.testclient import TestClient
    from main import app

    with TestClient(app) as client:
        r = client.options(
            "/api/v1/health",
            headers={
                "Origin": "https://mrcet.intelliattend.app",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "X-Institution-ID",
            },
        )
        assert r.headers.get("access-control-max-age") == "86400"
        assert "x-institution-id" in r.headers.get("access-control-allow-headers", "").lower()
        health = client.get("/api/v1/health")
        assert health.status_code == 200
        assert "git_sha" in health.json() and "build_time" in health.json()
