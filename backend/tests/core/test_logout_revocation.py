"""AUTH-002: logout must revoke access server-side, not only client-side."""

import pytest

from app.api.v1 import auth as auth_router
from app.core.authorization import AuthContext
from app.repositories import user_repository


@pytest.fixture
def ctx():
    return AuthContext(
        uid="firebase-uid-1", user_id="user-1", email="u@example.com",
        name="User", role="admin", institution_id="tenant-1",
    )


@pytest.mark.asyncio
async def test_logout_stamps_revocation_and_calls_firebase(monkeypatch, ctx):
    calls = []

    async def fake_update(self, user_id, updates):
        calls.append((user_id, updates))

    async def fake_audit(*args, **kwargs):
        return None

    revoked = []

    async def fake_revoke(uid):
        revoked.append(uid)

    monkeypatch.setattr(user_repository.UserRepository, "update_user", fake_update)
    monkeypatch.setattr(auth_router.AuditService, "log_action", fake_audit)
    monkeypatch.setattr(auth_router, "_revoke_firebase_refresh_tokens", fake_revoke)

    result = await auth_router.logout(ctx)

    assert result["success"] is True
    stamp = [u["permission_revoked_at"] for uid, u in calls if uid == "user-1"][0]
    assert stamp is not None
    assert revoked == ["firebase-uid-1"]


@pytest.mark.asyncio
async def test_logout_still_stamps_when_firebase_unavailable(monkeypatch, ctx):
    stamps = []

    async def fake_update(self, user_id, updates):
        stamps.append(updates["permission_revoked_at"])

    async def fake_audit(*args, **kwargs):
        return None

    async def failing_revoke(uid):
        raise RuntimeError("emulator offline")

    monkeypatch.setattr(user_repository.UserRepository, "update_user", fake_update)
    monkeypatch.setattr(auth_router.AuditService, "log_action", fake_audit)
    monkeypatch.setattr(auth_router, "_revoke_firebase_refresh_tokens", failing_revoke)

    await auth_router.logout(ctx)
    assert stamps and stamps[0] is not None
