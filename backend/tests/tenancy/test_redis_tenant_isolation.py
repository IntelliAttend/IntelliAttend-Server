"""The tenant isolation of the Redis runtime state.

One Redis serves every campus, so every key that holds tenant data has to
carry its campus - and every read has to check it. These tests exercise
that against a real Redis implementation (fakeredis), not a mock, because
the behaviour under test is the key layout itself.

    python -m pytest tests/tenancy/test_redis_tenant_isolation.py

The marker skips when fakeredis is not installed.
"""

import pytest

fakeredis = pytest.importorskip("fakeredis")

from app.core.tenancy.context import (  # noqa: E402
    TenantContext,
    clear_tenant_context,
    set_tenant_context,
)


@pytest.fixture
def fake_redis(monkeypatch):
    """A real Redis implementation, wired into the store."""
    from app.core import redis as redis_core

    server = fakeredis.FakeServer()
    client = fakeredis.FakeAsyncRedis(server=server)

    monkeypatch.setattr(redis_core, "redis_client", client, raising=False)
    yield client
    client.close()


@pytest.fixture
def tenant():
    def _set(tenant_id: str, role: str = "teacher"):
        set_tenant_context(
            TenantContext(tenant_id=tenant_id, user_id="u1", role=role, status="active")
        )

    yield _set
    clear_tenant_context()


@pytest.mark.asyncio
async def test_the_session_hash_carries_its_campus(fake_redis, tenant):
    """A session hash records the campus that owns it."""
    from app.services.runtime_state_store import runtime_state_store

    tenant("campus_a")
    await runtime_state_store.set_session_state("sess-1", {"faculty_id": "f1"})

    raw = await fake_redis.hgetall("session:sess-1")
    assert raw[b"institution_id"] == b"campus_a"


@pytest.mark.asyncio
async def test_another_campus_cannot_read_the_session(fake_redis, tenant):
    """The id is globally unique, but the caller still has to own it."""
    from app.services.runtime_state_store import runtime_state_store

    tenant("campus_a")
    await runtime_state_store.set_session_state("sess-1", {"faculty_id": "f1"})

    tenant("campus_b")
    assert await runtime_state_store.get_session_state("sess-1") is None

    tenant("campus_a")
    state = await runtime_state_store.get_session_state("sess-1")
    assert state is not None
    assert state["faculty_id"] == "f1"


@pytest.mark.asyncio
async def test_the_active_session_set_is_per_campus(fake_redis, tenant):
    """A scan for one campus's sessions must not find another's."""
    from app.services.runtime_state_store import runtime_state_store

    tenant("campus_a")
    await runtime_state_store.add_active_session("sess-a")

    tenant("campus_b")
    await runtime_state_store.add_active_session("sess-b")

    assert await runtime_state_store.get_all_active_session_ids() == ["sess-b"]

    tenant("campus_a")
    assert await runtime_state_store.get_all_active_session_ids() == ["sess-a"]


@pytest.mark.asyncio
async def test_the_section_state_key_is_per_campus(fake_redis, tenant):
    """A section code is only unique inside a campus."""
    from app.services.runtime_state_store import runtime_state_store

    tenant("campus_a")
    await runtime_state_store.set_section_state("CSE-3A", {"state": "ACTIVE"})

    tenant("campus_b")
    assert await runtime_state_store.get_section_state("CSE-3A") is None

    tenant("campus_a")
    state = await runtime_state_store.get_section_state("CSE-3A")
    assert state == {"state": "ACTIVE"}


@pytest.mark.asyncio
async def test_a_session_written_before_the_stamp_is_still_readable(
    fake_redis, tenant
):
    """A hash with no campus on it predates the stamp and expires on its own."""
    from app.services.runtime_state_store import runtime_state_store

    await fake_redis.hset("session:legacy", mapping={"faculty_id": "f1"})

    tenant("campus_a")
    state = await runtime_state_store.get_session_state("legacy")
    assert state is not None
    assert state["faculty_id"] == "f1"


@pytest.mark.asyncio
async def test_a_platform_reader_sees_every_campus(fake_redis, tenant):
    """The platform console reads across tenants on purpose."""
    from app.services.runtime_state_store import runtime_state_store

    tenant("campus_a")
    await runtime_state_store.set_session_state("sess-1", {"faculty_id": "f1"})

    set_tenant_context(
        TenantContext(tenant_id="", user_id="admin", role="super_admin", status="platform")
    )
    state = await runtime_state_store.get_session_state("sess-1")
    assert state is not None
    assert state["institution_id"] == "campus_a"


@pytest.mark.asyncio
async def test_the_websocket_section_room_is_per_campus(fake_redis, tenant):
    """Two campuses with the same section code are not in the same room."""
    from app.services.system.websocket_manager import _room_key

    tenant("campus_a")
    room_a = _room_key("section:CSE-3A")

    tenant("campus_b")
    room_b = _room_key("section:CSE-3A")

    assert room_a != room_b
    assert "campus_a" in room_a
    assert "campus_b" in room_b


@pytest.mark.asyncio
async def test_a_board_room_is_not_qualified(fake_redis, tenant):
    """A board id is unique across campuses, so its room needs no campus."""
    from app.services.system.websocket_manager import _room_key

    tenant("campus_a")
    room_a = _room_key("board:board-uuid-1")

    tenant("campus_b")
    room_b = _room_key("board:board-uuid-1")

    assert room_a == room_b


@pytest.mark.asyncio
async def test_the_master_timetable_cache_is_per_campus(fake_redis, tenant):
    """The master timetable is one campus's timetable, not the world's."""
    from app.core.redis import tenant_key

    tenant("campus_a")
    key_a = tenant_key("timetable:master")

    tenant("campus_b")
    key_b = tenant_key("timetable:master")

    assert key_a != key_b
