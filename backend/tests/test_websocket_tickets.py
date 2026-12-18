"""WebSocket ticket contract (QE-002): role-preserving, purpose-bound,
expiring, single-use tickets; bearer tokens in URLs are never accepted.
"""

import json
from types import SimpleNamespace

import pytest

from app.core.websocket_tickets import (
    PURPOSE_BOARD,
    PURPOSE_WEB,
    TicketError,
    build_ticket,
    can_request_purpose,
    validate_ticket_payload,
)


def _ctx(role="admin", user_id="u1", uid="fb-uid-1", institution_id="tenant-a", permissions=None):
    return SimpleNamespace(
        role=role, user_id=user_id, uid=uid,
        institution_id=institution_id, permissions=permissions or [],
    )


# ── Issuance ─────────────────────────────────────────────────────────────────

def test_web_ticket_preserves_caller_role_and_tenant():
    ticket, payload = build_ticket(_ctx(role="admin"), PURPOSE_WEB, None, now=1000.0)
    assert len(ticket) >= 32
    assert payload["role"] == "admin"
    assert payload["tenant_id"] == "tenant-a"
    assert payload["purpose"] == "web"
    assert payload["exp"] == 1000 + 120
    assert "board_id" not in payload


def test_board_ticket_carries_board_purpose_and_board_id():
    _, payload = build_ticket(_ctx(role="board", user_id="board-1"), PURPOSE_BOARD, "sess-1", now=1000.0)
    assert payload["purpose"] == "board"
    assert payload["board_id"] == "board-1"
    assert payload["session_id"] == "sess-1"


def test_purpose_gates():
    # Web: any real user principal.
    assert can_request_purpose(_ctx(role="faculty"), PURPOSE_WEB)
    assert can_request_purpose(_ctx(role="admin"), PURPOSE_WEB)
    # Board: board/smartboard roles or dispatch permission only.
    assert can_request_purpose(_ctx(role="board"), PURPOSE_BOARD)
    assert not can_request_purpose(_ctx(role="admin"), PURPOSE_BOARD)
    assert can_request_purpose(_ctx(role="admin", permissions=["smartboard:dispatch"]), PURPOSE_BOARD)
    # API tokens never mint tickets; unknown purposes never allowed.
    assert not can_request_purpose(_ctx(role="api_token"), PURPOSE_WEB)
    assert not can_request_purpose(_ctx(role="admin"), "bogus")


# ── Validation ───────────────────────────────────────────────────────────────

def test_validate_rejects_expired_and_malformed():
    _, payload = build_ticket(_ctx(), PURPOSE_WEB, None, now=1000.0)
    assert validate_ticket_payload(payload, now=1100.0)["role"] == "admin"
    with pytest.raises(TicketError, match="TICKET_EXPIRED"):
        validate_ticket_payload(payload, now=2000.0)
    with pytest.raises(TicketError, match="TICKET_MALFORMED"):
        validate_ticket_payload({"v": 2, "purpose": "web", "exp": "soon"}, now=1000.0)
    with pytest.raises(TicketError, match="PURPOSE_INVALID"):
        validate_ticket_payload({**payload, "purpose": "root"}, now=1000.0)


def test_legacy_tickets_are_board_only():
    legacy_board = {"user_id": "b1", "board_id": "b1", "role": "board", "session_id": "s1"}
    normalized = validate_ticket_payload(legacy_board, now=1000.0)
    assert normalized["purpose"] == "board" and normalized["legacy"] is True
    legacy_admin = {"user_id": "a1", "role": "admin", "session_id": ""}
    with pytest.raises(TicketError, match="TICKET_UNSUPPORTED"):
        validate_ticket_payload(legacy_admin, now=1000.0)


# ── Redemption (single-use + DB re-resolution) ───────────────────────────────

class _FakeRedis:
    def __init__(self, store):
        self.store = store

    async def getdel(self, key):
        return self.store.pop(key, None)


def _db_user(role="admin", tenant="tenant-a", user_id="u1", section_id=None):
    return SimpleNamespace(id=user_id, role=role, institution_id=tenant, section_id=section_id)


async def test_redemption_valid_admin_and_replay_rejected(monkeypatch):
    from app.api.v1 import unified_ws
    from app.core import redis as redis_core

    ticket, payload = build_ticket(_ctx(role="admin"), PURPOSE_WEB, None)
    store = {f"ws_ticket:{ticket}": json.dumps(payload)}
    monkeypatch.setattr(redis_core, "redis_client", _FakeRedis(store))

    class _Repo:
        async def get_user_by_firebase_uid(self, uid):
            assert uid == "fb-uid-1"
            return _db_user()

    monkeypatch.setattr(unified_ws, "UserRepository", _Repo)

    principal = await unified_ws._redeem_ws_ticket(ticket)
    assert principal is not None
    assert principal["role"] == "admin"
    assert principal["tenant_id"] == "tenant-a"
    assert principal["purpose"] == "web"
    # Single-use: second redemption of the same ticket fails.
    assert await unified_ws._redeem_ws_ticket(ticket) is None


async def test_redemption_rejects_role_change_and_tenant_mismatch(monkeypatch):
    from app.api.v1 import unified_ws
    from app.core import redis as redis_core

    ticket, payload = build_ticket(_ctx(role="admin"), PURPOSE_WEB, None)
    store = {f"ws_ticket:{ticket}": json.dumps(payload)}
    monkeypatch.setattr(redis_core, "redis_client", _FakeRedis(store))

    class _RepoRoleChanged:
        async def get_user_by_firebase_uid(self, uid):
            return _db_user(role="faculty")  # demoted since issuance

    monkeypatch.setattr(unified_ws, "UserRepository", _RepoRoleChanged)
    assert await unified_ws._redeem_ws_ticket(ticket) is None

    ticket2, payload2 = build_ticket(_ctx(role="admin"), PURPOSE_WEB, None)
    store[f"ws_ticket:{ticket2}"] = json.dumps(payload2)

    class _RepoTenantMoved:
        async def get_user_by_firebase_uid(self, uid):
            return _db_user(tenant="tenant-b")

    monkeypatch.setattr(unified_ws, "UserRepository", _RepoTenantMoved)
    assert await unified_ws._redeem_ws_ticket(ticket2) is None


async def test_redemption_rejects_expired_ticket(monkeypatch):
    from app.api.v1 import unified_ws
    from app.core import redis as redis_core

    ticket, payload = build_ticket(_ctx(role="admin"), PURPOSE_WEB, None, now=1000.0)
    store = {f"ws_ticket:{ticket}": json.dumps(payload)}
    monkeypatch.setattr(redis_core, "redis_client", _FakeRedis(store))
    assert await unified_ws._redeem_ws_ticket(ticket) is None


async def test_ws_ticket_db_fallback_cannot_cross_tenants(two_tenants, db_session, monkeypatch):
    """The DB fallback in _redeem_ws_ticket must scope User reads to the
    authenticated ticket's tenant, never fetch a primary key across tenants.
    Fails on unscoped `session.get(User, ...)` even when a later check rejects.
    """
    from sqlalchemy import event
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.api.v1 import unified_ws
    from app.core import database as db_core
    from app.core import redis as redis_core
    from app.models.user import User

    tenant_a, tenant_b = two_tenants
    user_a = tenant_a.users["admin"]
    user_b = tenant_b.users["admin"]

    # Ticket belongs to tenant A but carries tenant B's user id.
    ticket, payload = build_ticket(
        _ctx(role="admin", user_id=user_b.id, uid="fb-cross", institution_id=tenant_a.institution_id),
        PURPOSE_WEB, None,
    )
    store = {f"ws_ticket:{ticket}": json.dumps(payload)}
    assert payload["user_id"] == user_b.id
    assert str(payload["tenant_id"]) == str(tenant_a.institution_id)
    monkeypatch.setattr(redis_core, "redis_client", _FakeRedis(store))

    class _NoUidHit:
        async def get_user_by_firebase_uid(self, uid):
            return None  # force the DB fallback path

    monkeypatch.setattr(unified_ws, "UserRepository", _NoUidHit)

    bind = await db_session.connection()
    engine = bind.sync_connection.engine

    class _Factory:
        def __init__(self):
            self.session = None

        async def __aenter__(self):
            self.session = AsyncSession(bind=bind, expire_on_commit=False)
            return self.session

        async def __aexit__(self, *args):
            await self.session.close()

    monkeypatch.setattr(db_core, "get_session_factory", lambda: _Factory)

    statements = []

    def _assert_scoped(conn, cursor, statement, parameters, context, many):
        sql = statement.lower()
        if "from users" in sql:
            statements.append(sql)

    event.listen(engine, "before_cursor_execute", _assert_scoped)
    try:
        principal = await unified_ws._redeem_ws_ticket(ticket)
        assert principal is None  # tenant B's user is invisible to a tenant A ticket
        assert statements, f"expected a User SELECT on the DB fallback path (saw {statements[:3]})"
        for sql in statements:
            where = sql.split("where", 1)[1] if "where" in sql else ""
            assert "institution_id" in where, f"User read must be tenant-scoped: {sql[:200]}"

        # Same path with a matching tenant A user still resolves normally.
        ticket2, payload2 = build_ticket(
            _ctx(role="admin", user_id=user_a.id, uid="fb-cross-2", institution_id=tenant_a.institution_id),
            PURPOSE_WEB, None,
        )
        store[f"ws_ticket:{ticket2}"] = json.dumps(payload2)
        principal2 = await unified_ws._redeem_ws_ticket(ticket2)
        assert principal2 is not None
        assert str(principal2["user_id"]) == str(user_a.id)
        assert str(principal2["tenant_id"]) == str(tenant_a.institution_id)
    finally:
        event.remove(engine, "before_cursor_execute", _assert_scoped)


def test_ws_ticket_request_defaults_to_web_purpose():
    from app.api.v1.board import WSTicketRequest

    assert WSTicketRequest().purpose == "web"


def test_ws_base_url_uses_request_origin_not_hardcoded_localhost():
    from types import SimpleNamespace
    from app.api.v1.board import _ws_base_url

    request = SimpleNamespace(
        headers={"origin": "http://192.168.0.100:5173"},
        url=SimpleNamespace(scheme="http"),
    )
    assert _ws_base_url(request) == "ws://192.168.0.100:5173"

    secure = SimpleNamespace(
        headers={"origin": "https://school-dev.example.test"},
        url=SimpleNamespace(scheme="https"),
    )
    assert _ws_base_url(secure) == "wss://school-dev.example.test"


def test_purpose_gate_allows_web_for_admin_and_board_only_for_board():
    from types import SimpleNamespace
    from app.core.websocket_tickets import PURPOSE_BOARD, PURPOSE_WEB, can_request_purpose

    admin = SimpleNamespace(role="admin", uid="u-admin", permissions=[])
    board = SimpleNamespace(role="board", uid="u-board", permissions=[])
    assert can_request_purpose(admin, PURPOSE_WEB) is True
    assert can_request_purpose(admin, PURPOSE_BOARD) is False
    assert can_request_purpose(board, PURPOSE_BOARD) is True
    assert can_request_purpose(board, PURPOSE_WEB) is True


def test_expired_ticket_is_rejected():
    from app.core.websocket_tickets import TicketError, validate_ticket_payload

    payload = {
        "v": 2,
        "user_id": "u1",
        "uid": "fb1",
        "role": "admin",
        "tenant_id": "mrcet",
        "purpose": "web",
        "session_id": "",
        "exp": 1000,
    }
    with pytest.raises(TicketError, match="TICKET_EXPIRED"):
        validate_ticket_payload(payload, now=1001)


async def test_reused_ticket_cannot_be_redeemed_twice(monkeypatch):
    from app.api.v1 import unified_ws
    from app.core import redis as redis_core

    _, payload = build_ticket(_ctx(), PURPOSE_WEB, None)
    store = {"ws_ticket:t-reuse": json.dumps(payload)}
    monkeypatch.setattr(redis_core, "redis_client", _FakeRedis(store))

    class _Repo:
        async def get_user_by_firebase_uid(self, uid):
            return _db_user()

    monkeypatch.setattr(unified_ws, "UserRepository", _Repo)
    assert await unified_ws._redeem_ws_ticket("t-reuse") is not None
    assert await unified_ws._redeem_ws_ticket("t-reuse") is None
