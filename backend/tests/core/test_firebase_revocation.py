"""Firebase revocation checking (Finding D).

Policy under test (app/core/authorization._verify_firebase_token):
valid tokens are revocation-checked; REVOKED -> 403 and never cached;
Firebase unavailability -> 503 (fail closed, never cached); positive
results cached ≤60s (bounded lag, keyed by token hash).
"""

import pytest
from fastapi import HTTPException

import app.core.authorization as az


class _FirebaseError(Exception):
    pass


class _RevokedError(_FirebaseError):
    pass


class _ExpiredError(_FirebaseError):
    pass


class _DisabledError(_FirebaseError):
    pass


@pytest.fixture(autouse=True)
def _fake_firebase(monkeypatch):
    az._REVOCATION_CACHE.clear()
    for name, cls in {
        "FirebaseError": _FirebaseError,
        "RevokedIdTokenError": _RevokedError,
        "ExpiredIdTokenError": _ExpiredError,
        "UserDisabledError": _DisabledError,
    }.items():
        monkeypatch.setattr(az.firebase_auth, name, cls, raising=False)
    yield
    az._REVOCATION_CACHE.clear()


def _install(monkeypatch, *, valid=True, revoked=False, unavailable=False, expired=False):
    calls = {"plain": 0, "checked": 0}

    def fake_verify(token, check_revoked=False, **_kwargs):
        if expired:
            raise _ExpiredError("expired")
        if check_revoked:
            calls["checked"] += 1
            if revoked:
                raise _RevokedError("revoked")
            if unavailable:
                raise _FirebaseError("network")
        else:
            calls["plain"] += 1
        if not valid:
            raise ValueError("malformed")
        return {"uid": "u1", "email": "a@test.local"}

    monkeypatch.setattr(az.firebase_auth, "verify_id_token", fake_verify, raising=False)
    return calls


async def test_valid_token_is_revocation_checked_once_then_cached(monkeypatch):
    calls = _install(monkeypatch)
    first = await az._verify_firebase_token("tok-valid")
    assert first["uid"] == "u1"
    assert calls == {"plain": 0, "checked": 1}
    # Second verification within TTL: signature re-checked, revocation cached.
    await az._verify_firebase_token("tok-valid")
    assert calls == {"plain": 0, "checked": 2}


async def test_revoked_token_403_and_never_cached(monkeypatch):
    _install(monkeypatch, revoked=True)
    with pytest.raises(HTTPException) as exc:
        await az._verify_firebase_token("tok-revoked")
    assert exc.value.status_code == 403
    assert not az._REVOCATION_CACHE
    # Not cached: a retry hits verification again (still denied).
    with pytest.raises(HTTPException):
        await az._verify_firebase_token("tok-revoked")


async def test_unavailable_revocation_fails_closed_503(monkeypatch):
    _install(monkeypatch, unavailable=True)
    with pytest.raises(HTTPException) as exc:
        await az._verify_firebase_token("tok-x")
    assert exc.value.status_code == 503
    assert not az._REVOCATION_CACHE


async def test_malformed_and_expired_tokens_401(monkeypatch):
    _install(monkeypatch, valid=False)
    with pytest.raises(HTTPException) as exc:
        await az._verify_firebase_token("tok-bad")
    assert exc.value.status_code == 401

    _install(monkeypatch, expired=True)
    with pytest.raises(HTTPException) as exc:
        await az._verify_firebase_token("tok-old")
    assert exc.value.status_code == 401
