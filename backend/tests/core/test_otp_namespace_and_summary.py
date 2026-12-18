"""ATTENDANCE-006/007: OTP index namespacing and derived-summary freshness."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.core.tenancy.context import TenantContext, set_tenant_context
from app.services.runtime_state_store import runtime_state_store


def test_otp_index_is_namespaced_by_board():
    a = runtime_state_store._otp_index_key("1234", "board-a")
    b = runtime_state_store._otp_index_key("1234", "board-b")
    assert a != b
    assert "board-a" in a and "board-b" in b


class _Result:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value

    def first(self):
        return (self.value,) if self.value else None


class _Session:
    def __init__(self):
        self.results = [
            _Result("sec-1"), _Result("enr-1"), _Result(42)
        ]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def execute(self, stmt):
        return self.results.pop(0)

    async def commit(self):
        return None


@pytest.mark.asyncio
async def test_canonical_write_refreshes_derived_summary(monkeypatch):
    from app.repositories import attendance_repository as module
    from app.services.attendance import summary_service

    set_tenant_context(TenantContext(tenant_id="t1", user_id="u1", role="admin"))
    fake = _Session()
    repo = module.AttendanceRepository()
    repo.session_factory = lambda: fake
    spy = AsyncMock()
    monkeypatch.setattr(
        summary_service.AttendanceSummaryService, "recompute_for_session", spy
    )

    await repo.create_attendance_record_pg(
        session_id="s1", student_id="stu1", status="present"
    )
    spy.assert_awaited_once_with("s1")
