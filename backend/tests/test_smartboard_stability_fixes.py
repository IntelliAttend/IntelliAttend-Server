"""
Tests for the 2026-09-25 SmartBoard stability fixes.

Covers:
  - BoardRuntime._board_is_alive: a board with a fresh Redis presence/heartbeat
    key must be considered alive (so check_stale_boards never force-terminates
    a live board's session).
  - MetricsAuthMiddleware._ip_allowed: exact IP and CIDR matching for the
    Prometheus /metrics allowlist.

Run: pytest tests/test_smartboard_stability_fixes.py -v
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.core.tenancy.context import (
    TenantContext,
    clear_tenant_context,
    set_tenant_context,
)
from app.services.board_runtime import BoardRuntime
from main import MetricsAuthMiddleware


@pytest.fixture(autouse=True)
def _campus_on_the_stack():
    """Board administration is a request-path operation.

    The service refuses to query a tenant table without a campus on the
    stack - fail closed - so the test reproduces the request it simulates.
    """
    set_tenant_context(TenantContext(tenant_id="campus_a", role="admin"))
    yield
    clear_tenant_context()


def _run(coro):
    return asyncio.run(coro)


class TestBoardIsAlive:
    """A board is alive if Redis shows WS presence or an HTTP heartbeat key."""

    @staticmethod
    def _check(board_id: str, exists_side_effect) -> bool:
        redis_client = MagicMock()
        redis_client.exists = AsyncMock(side_effect=exists_side_effect)
        runtime = BoardRuntime()
        with patch("app.services.board_runtime.redis_core.redis_client", redis_client):
            return _run(runtime._board_is_alive(board_id))

    def test_alive_via_ws_presence(self):
        redis_client = MagicMock()
        redis_client.exists = AsyncMock(return_value=True)
        runtime = BoardRuntime()
        with patch("app.services.board_runtime.redis_core.redis_client", redis_client):
            result = _run(runtime._board_is_alive("IASB-HDDF4"))
        assert result is True
        # Must check the WS presence key first
        assert redis_client.exists.call_args_list[0].args[0] == "presence:board:IASB-HDDF4"

    def test_alive_via_http_heartbeat(self):
        assert self._check("IASB-HDDF4", [0, 1]) is True

    def test_dead_when_neither_key_exists(self):
        assert self._check("IASB-3WJ3H", [0, 0]) is False

    def test_dead_when_redis_unavailable(self):
        runtime = BoardRuntime()
        with patch("app.services.board_runtime.redis_core.redis_client", None):
            result = _run(runtime._board_is_alive("IASB-HDDF4"))
        assert result is False


class TestMetricsIpAllowed:
    """/metrics allowlist must support exact IPs and CIDR ranges."""

    @pytest.mark.parametrize(
        ("client_ip", "allowed", "expected"),
        [
            ("172.18.0.1", ["172.18.0.1"], True),
            ("172.18.0.1", ["172.17.0.1"], False),
            ("172.18.0.3", ["172.18.0.0/16"], True),
            ("172.18.0.3", ["172.18.0.0/24", "10.0.0.0/8"], True),
            ("172.17.0.1", ["172.18.0.0/16"], False),
            ("203.0.113.5", ["172.18.0.0/16"], False),
            ("not-an-ip", ["172.18.0.0/16"], False),
            ("", ["172.18.0.0/16"], False),
        ],
    )
    def test_ip_allowed(self, client_ip, allowed, expected):
        assert MetricsAuthMiddleware._ip_allowed(client_ip, allowed) is expected


class TestDeleteBoardGuardrail:
    """delete_board must keep the Firebase account unless purge_firebase=True."""

    @staticmethod
    def _build_mocks():
        user = MagicMock()
        user.role = "board"
        user.firebase_uid = "fb-uid-1"
        # The board belongs to a campus, and the tenant guard checks it.
        user.institution_id = "campus_a"
        bp = MagicMock()
        bp.institution_id = "campus_a"
        result = MagicMock()
        result.scalar_one_or_none.return_value = bp
        session = AsyncMock()
        session.get.return_value = user
        session.execute.return_value = result

        factory = MagicMock()
        factory.return_value.__aenter__.return_value = session

        return factory

    async def _run_delete(self, purge_firebase):
        from app.services.admin.board_admin_service import BoardAdminService

        factory = self._build_mocks()
        with (
            patch(
                "app.services.admin.board_admin_service.get_session_factory",
                return_value=factory,
            ),
            patch(
                "app.services.admin.board_admin_service.firebase_auth.delete_user"
            ) as mock_fb_delete,
            patch("app.core.redis.redis_client", None),
            patch(
                "app.services.admin.board_admin_service.BoardHydrationService.invalidate",
                new=AsyncMock(),
            ),
        ):
            ok = await BoardAdminService.delete_board(
                "IASB-TEST1", purge_firebase=purge_firebase
            )
        return ok, mock_fb_delete

    def test_delete_keeps_firebase_account_by_default(self):
        ok, mock_fb_delete = _run(self._run_delete(False))
        assert ok is True
        mock_fb_delete.assert_not_called()

    def test_delete_purges_firebase_only_when_explicit(self):
        ok, mock_fb_delete = _run(self._run_delete(True))
        assert ok is True
        mock_fb_delete.assert_called_once_with("fb-uid-1")
