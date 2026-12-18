"""ADMIN-001: dashboard headline counts must be tenant-scoped."""

from types import SimpleNamespace

import pytest

from app.core.tenancy.context import TenantContext, set_tenant_context


class _FakeSession:
    def __init__(self, captured):
        self.captured = captured

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def scalar(self, stmt):
        self.captured.append(stmt)
        return 0

    async def execute(self, stmt):
        self.captured.append(stmt)
        return SimpleNamespace(scalar=lambda: 0, all=lambda: [])


@pytest.mark.asyncio
async def test_dashboard_stats_queries_are_tenant_scoped(monkeypatch):
    from app.modules.dashboard import service as dashboard_service

    captured = []

    def fake_factory():
        return lambda: _FakeSession(captured)

    monkeypatch.setattr(dashboard_service, "get_session_factory", fake_factory)
    set_tenant_context(TenantContext(tenant_id="tenant-a", user_id="u1", role="admin"))

    await dashboard_service.DashboardService.get_stats()

    assert len(captured) == 8
    for stmt in captured:
        sql = str(stmt.compile(compile_kwargs={"literal_binds": True}))
        assert "institution_id" in sql, f"unscoped dashboard query: {sql}"


@pytest.mark.asyncio
async def test_dashboard_trends_queries_are_tenant_scoped(monkeypatch):
    from app.modules.dashboard import service as dashboard_service

    captured = []

    def fake_factory():
        return lambda: _FakeSession(captured)

    monkeypatch.setattr(dashboard_service, "get_session_factory", fake_factory)
    set_tenant_context(TenantContext(tenant_id="tenant-a", user_id="u1", role="admin"))

    await dashboard_service.DashboardService.get_attendance_trends(7)

    assert len(captured) == 1
    sql = str(captured[0].compile(compile_kwargs={"literal_binds": True}))
    # Both sides of the join carry an institution_id predicate.
    assert sql.count("institution_id") >= 2, sql
