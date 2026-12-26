"""ADMIN-004: stale saves are refused instead of silently overwriting."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core.tenancy.context import TenantContext, set_tenant_context


class _FakeResult:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value


class _FakeSession:
    def __init__(self, user, profile):
        self.user = user
        self.profile = profile

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def get(self, model, ident):
        return self.user

    async def execute(self, stmt):
        return _FakeResult(self.profile)

    async def commit(self):
        return None


@pytest.mark.asyncio
async def test_stale_student_save_raises_version_conflict(monkeypatch):
    from app.modules.students import service as student_service

    set_tenant_context(TenantContext(tenant_id="t1", user_id="u1", role="admin"))
    now = datetime.now(UTC)
    user = SimpleNamespace(role="student", name="A", phone="", is_active=True)
    profile = SimpleNamespace(updated_at=now, section_id="s1")
    fake = _FakeSession(user, profile)
    monkeypatch.setattr(
        student_service, "get_session_factory", lambda: (lambda: fake)
    )
    monkeypatch.setattr(
        student_service, "invalidate_hydration_cache", AsyncMock()
    )
    monkeypatch.setattr(
        student_service.NotificationService,
        "send_silent_sync_ping",
        AsyncMock(),
    )

    with pytest.raises(ValueError, match="VERSION_CONFLICT"):
        await student_service.StudentService.update_student(
            "stu1",
            {
                "name": "New",
                "expected_updated_at": now - timedelta(seconds=1),
            },
        )


@pytest.mark.asyncio
async def test_fresh_student_save_is_allowed(monkeypatch):
    from app.modules.students import service as student_service

    set_tenant_context(TenantContext(tenant_id="t1", user_id="u1", role="admin"))
    now = datetime.now(UTC)
    user = SimpleNamespace(role="student", name="A", phone="", is_active=True)
    profile = SimpleNamespace(updated_at=now, section_id="s1")
    fake = _FakeSession(user, profile)
    monkeypatch.setattr(
        student_service, "get_session_factory", lambda: (lambda: fake)
    )
    monkeypatch.setattr(
        student_service, "invalidate_hydration_cache", AsyncMock()
    )
    monkeypatch.setattr(
        student_service.NotificationService,
        "send_silent_sync_ping",
        AsyncMock(),
    )

    await student_service.StudentService.update_student(
        "stu1", {"name": "New", "expected_updated_at": now}
    )
    assert user.name == "New"
