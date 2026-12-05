import os
from datetime import UTC, datetime

import pytest
from fastapi import HTTPException

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")

from app.core.tenancy.context import TenantContext, set_tenant_context  # noqa: E402
from app.services import pin_service as pin_service_module  # noqa: E402
from app.services.pin_service import (  # noqa: E402
    PIN_LENGTH,
    PinService,
    _hash_pin,
    _lookup_hash,
    _verify_pin,
    validate_pin_format,
)


@pytest.fixture(autouse=True)
def _tenant_context():
    set_tenant_context(TenantContext(tenant_id="test-inst", user_id="faculty@example.com", role="faculty"))
    yield
    set_tenant_context(None)


class _FakeScalarResult:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value


class _FakeSession:
    def __init__(self, record=None):
        self.record = record
        self.added = []
        self.committed = False
        self.deleted = False

    async def execute(self, _stmt):
        return _FakeScalarResult(self.record)

    def add(self, obj):
        self.added.append(obj)
        self.record = obj

    async def commit(self):
        self.committed = True

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeFactory:
    def __init__(self, session):
        self._session = session

    def __call__(self):
        return self._session


def test_validate_pin_format_accepts_six_digits():
    assert validate_pin_format("123456") == "123456"
    assert validate_pin_format(" 000001 ") == "000001"


@pytest.mark.parametrize("bad", ["12345", "1234567", "12a456", "", None, 123456])
def test_validate_pin_format_rejects_bad_input(bad):
    with pytest.raises(HTTPException) as exc:
        validate_pin_format(bad)  # type: ignore[arg-type]
    assert exc.value.status_code == 422
    assert exc.value.detail["error_code"] == "PIN_INVALID_FORMAT"


def test_hash_and_verify_pin():
    salt = "00112233445566778899aabbccddeeff"
    pin_hash = _hash_pin("482917", salt)
    assert _verify_pin("482917", salt, pin_hash) is True
    assert _verify_pin("482918", salt, pin_hash) is False
    assert len(_lookup_hash("482917")) == 64
    assert PIN_LENGTH == 6


async def test_set_pin_stores_hash_not_plaintext(monkeypatch):
    session = _FakeSession(record=None)
    monkeypatch.setattr(pin_service_module, "get_session_factory", lambda: _FakeFactory(session))

    async def _noop_rate_limit(self, fid):
        return None

    monkeypatch.setattr(pin_service_module.PinService, "check_change_rate_limit", _noop_rate_limit)

    result = await pin_service_module.pin_service.set_pin("faculty@example.com", "482917")

    assert result["has_pin"] is True
    assert result["expires_at"] is None
    assert session.committed is True
    assert len(session.added) == 1
    record = session.added[0]
    assert record.faculty_id == "faculty@example.com"
    assert record.pin_hash != "482917"
    assert record.pin_salt
    assert record.pin_lookup_hash == _lookup_hash("482917")
    assert record.expires_at is None


async def test_get_pin_status_no_expiry(monkeypatch):
    record = type(
        "R",
        (),
        {
            "created_at": datetime(2026, 1, 1, tzinfo=UTC),
            "updated_at": datetime(2026, 1, 2, tzinfo=UTC),
        },
    )()
    session = _FakeSession(record=record)
    monkeypatch.setattr(pin_service_module, "get_session_factory", lambda: _FakeFactory(session))

    status = await pin_service_module.pin_service.get_pin_status("faculty@example.com")

    assert status["has_pin"] is True
    assert status["is_expired"] is False
    assert status["expires_at"] is None
    assert status["ttl_hours"] is None
    assert status["created_at"] is not None


async def test_delete_pin(monkeypatch):
    record = type("R", (), {"faculty_id": "faculty@example.com"})()
    session = _FakeSession(record=record)

    async def _delete(obj):
        session.deleted = obj

    session.delete = _delete  # type: ignore[attr-defined]
    monkeypatch.setattr(pin_service_module, "get_session_factory", lambda: _FakeFactory(session))

    async def _noop(_fid):
        return None

    monkeypatch.setattr(pin_service_module.pin_service, "_reset_attempts", _noop)
    result = await pin_service_module.pin_service.delete_pin("faculty@example.com")

    assert result == {"has_pin": False, "deleted": True}
    assert session.committed is True
    assert session.deleted is record


class _FakeRedis:
    def __init__(self, values):
        self.values = dict(values)

    async def get(self, key):
        value = self.values.get(key)
        return str(value).encode() if value is not None else None

    async def incr(self, key):
        self.values[key] = int(self.values.get(key, 0)) + 1
        return self.values[key]

    async def expire(self, _key, _ttl):
        return True

    async def delete(self, key):
        self.values.pop(key, None)
        return True


async def test_find_faculty_by_pin_is_rate_limited_before_lookup(monkeypatch):
    fake_redis = _FakeRedis({"pin_attempt:board-1": "5"})
    monkeypatch.setattr(pin_service_module.redis_core, "redis_client", fake_redis)

    with pytest.raises(HTTPException) as exc:
        await PinService().find_faculty_by_pin("123456", "board-1")

    assert exc.value.status_code == 429
    assert exc.value.detail["error_code"] == "PIN_RATE_LIMITED"
