"""Phase 0 organisation-hardening regressions.

Locks in:
  * the 5 endpoints no longer trust client-supplied institution_id
  * WebSocket visibility and Redis session-state guards fail closed
  * admin_heatmap is tenant-scoped, not a cross-tenant broadcast
  * the dead broken /api/v1/ws/ticket route is gone
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.core.authorization import AuthContext
from app.core.tenancy.context import TenantContext, clear_tenant_context, set_tenant_context

TENANT_A = "inst-a"
TENANT_B = "inst-b"


def _ctx(**overrides) -> AuthContext:
    base = {
        "uid": "uid-1",
        "user_id": "user-1",
        "email": "admin@a.test",
        "name": "Admin",
        "role": "admin",
        "institution_id": TENANT_A,
        "permissions": ["student-expenses:manage"],
    }
    base.update(overrides)
    return AuthContext(**base)


def _error_code(exc: HTTPException) -> str | None:
    detail = exc.detail
    return detail.get("error_code") if isinstance(detail, dict) else None


@pytest.fixture(autouse=True)
def tenant_context():
    set_tenant_context(TenantContext(tenant_id=TENANT_A))
    yield
    clear_tenant_context()


class _FakeDB:
    def __init__(self):
        self.added = []
        self.execute = AsyncMock(
            return_value=SimpleNamespace(scalar_one_or_none=lambda: None, first=lambda: None)
        )
        self.commit = AsyncMock()
        self.refresh = AsyncMock(side_effect=self._refresh)
        self.rollback = AsyncMock()

    def add(self, obj):
        self.added.append(obj)

    async def _refresh(self, obj):
        obj.id = 1
        obj.enabled = True


class _FakeFactory:
    def __init__(self, db: _FakeDB):
        self.db = db

    def __call__(self):
        return self

    async def __aenter__(self):
        return self.db

    async def __aexit__(self, *exc):
        return None


# ── Task 2: client-supplied institution_id cannot override the session ──


async def test_admin_config_flags_rejects_foreign_institution():
    from app.api.v1.admin_config import set_board_flags
    from app.schemas.board_config_schema import BoardConfigSetFlagsRequest

    body = BoardConfigSetFlagsRequest(institution_id=TENANT_B, flags={"k": "v"})
    with pytest.raises(HTTPException) as exc:
        await set_board_flags(body, _ctx())
    assert exc.value.status_code == 403
    assert _error_code(exc.value) == "TENANT_MISMATCH"

    with patch("app.api.v1.admin_config.BoardConfigService.set_flags", new=AsyncMock()) as mocked:
        await set_board_flags(
            BoardConfigSetFlagsRequest(institution_id=TENANT_A, flags={"k": "v"}), _ctx()
        )
        mocked.assert_awaited_with(institution_id=TENANT_A, flags={"k": "v"})


async def test_admin_config_force_update_rejects_foreign_institution():
    from app.api.v1.admin_config import set_board_force_update
    from app.schemas.board_config_schema import BoardConfigForceUpdateRequest

    update = {"minimum_version": "2.0.0", "download_url": "https://example.invalid/app.apk"}
    body = BoardConfigForceUpdateRequest(institution_id=TENANT_B, update=update)
    with pytest.raises(HTTPException) as exc:
        await set_board_force_update(body, _ctx())
    assert exc.value.status_code == 403
    assert _error_code(exc.value) == "TENANT_MISMATCH"

    with patch(
        "app.api.v1.admin_config.BoardConfigService.set_force_update", new=AsyncMock()
    ) as mocked:
        await set_board_force_update(
            BoardConfigForceUpdateRequest(institution_id=None, update=update), _ctx()
        )
        assert mocked.await_args.kwargs["institution_id"] == TENANT_A


async def test_allocation_create_and_bulk_reject_foreign_institution():
    from app.modules.allocation.router import bulk_create_allocations, create_allocation
    from app.modules.allocation.schemas import AllocationBulkCreate, AllocationCreate

    payload = dict(
        faculty_id="fac-1",
        course_code="CSE101",
        academic_year="2026-27",
        semester=1,
        regulation_id="R22",
    )
    with pytest.raises(HTTPException) as exc:
        await create_allocation(
            AllocationCreate(institution_id=TENANT_B, section_id="sec-1", **payload), _ctx()
        )
    assert exc.value.status_code == 403
    assert _error_code(exc.value) == "TENANT_MISMATCH"

    with pytest.raises(HTTPException) as exc:
        await bulk_create_allocations(
            AllocationBulkCreate(institution_id=TENANT_B, section_ids=["sec-1"], **payload),
            _ctx(),
        )
    assert exc.value.status_code == 403
    assert _error_code(exc.value) == "TENANT_MISMATCH"


def test_allocation_service_stamps_from_tenant_context():
    from app.core.tenancy.errors import TenantMismatchError
    from app.modules.allocation.service import _resolve_institution_id

    assert _resolve_institution_id({}) == TENANT_A
    assert _resolve_institution_id({"institution_id": TENANT_A}) == TENANT_A
    with pytest.raises(TenantMismatchError):
        _resolve_institution_id({"institution_id": TENANT_B})


async def test_whatsapp_group_mapping_stamps_ctx_and_rejects_mismatch():
    from app.api.v1.whatsapp import GroupMappingCreate, create_group_mapping

    base = dict(course_code="CSE101", section_id="sec-1", group_jid="g@jid")
    with pytest.raises(HTTPException) as exc:
        await create_group_mapping(
            GroupMappingCreate(institution_id=TENANT_B, **base), _ctx()
        )
    assert exc.value.status_code == 403
    assert _error_code(exc.value) == "TENANT_MISMATCH"

    db = _FakeDB()
    with patch("app.api.v1.whatsapp.get_session_factory", _FakeFactory(db)):
        await create_group_mapping(GroupMappingCreate(**base), _ctx())
    assert len(db.added) == 1
    assert db.added[0].institution_id == TENANT_A


def test_portal_tenant_allows_cross_tenant_only_for_verified_platform_admin():
    from app.modules.student_expenses.router import _portal_tenant

    tenant_super = _ctx(role="super_admin", institution_id=TENANT_A)
    with pytest.raises(HTTPException) as exc:
        _portal_tenant(tenant_super, TENANT_B)
    assert exc.value.status_code == 403
    assert _error_code(exc.value) == "TENANT_MISMATCH"
    assert _portal_tenant(tenant_super, TENANT_A) == TENANT_A
    assert _portal_tenant(tenant_super, None) == TENANT_A

    tenant_admin = _ctx(role="admin", institution_id=TENANT_A)
    with pytest.raises(HTTPException) as exc:
        _portal_tenant(tenant_admin, TENANT_B)
    assert _error_code(exc.value) == "TENANT_MISMATCH"

    set_tenant_context(TenantContext(tenant_id="", status="platform", role="super_admin"))
    platform = _ctx(role="super_admin", institution_id=None)
    assert _portal_tenant(platform, TENANT_B) == TENANT_B
    with pytest.raises(HTTPException) as exc:
        _portal_tenant(platform, None)
    assert exc.value.status_code == 422


# ── Task 3: fail-closed guards and tenant-scoped admin_heatmap ──────────


async def test_session_and_section_visibility_fail_closed():
    from app.core.tenancy.websocket_auth import section_is_visible, session_is_visible

    assert await session_is_visible("sess-1", tenant_id=None) is False
    assert await section_is_visible("sec-1", tenant_id=None, own_section_id=None) is False
    assert await section_is_visible("sec-1", tenant_id=None, own_section_id="sec-1") is False

    db = _FakeDB()
    assert await session_is_visible("sess-1", tenant_id=TENANT_A, session=db) is False

    db.execute = AsyncMock(
        return_value=SimpleNamespace(first=lambda: (TENANT_A, "board-1", "sec-1"))
    )
    assert await session_is_visible("sess-1", tenant_id=TENANT_A, session=db) is True
    assert await session_is_visible("sess-1", tenant_id=TENANT_B, session=db) is False

    db.execute = AsyncMock(return_value=SimpleNamespace(scalar_one_or_none=lambda: TENANT_A))
    assert await section_is_visible("sec-1", tenant_id=TENANT_A, own_section_id=None, session=db) is True
    assert await section_is_visible("sec-1", tenant_id=TENANT_B, own_section_id=None, session=db) is False


def test_runtime_state_and_session_cache_guards_fail_closed():
    from app.core.session_cache import _belongs_to_current_tenant as cache_check
    from app.services.runtime_state_store import RuntimeStateStore

    for check in (RuntimeStateStore._belongs_to_current_tenant, cache_check):
        assert check({}) is False
        assert check({"institution_id": TENANT_B}) is False
        assert check({"institution_id": TENANT_A}) is True

        set_tenant_context(TenantContext(tenant_id="", status="platform"))
        assert check({"institution_id": TENANT_A}) is False
        clear_tenant_context()
        assert check({"institution_id": TENANT_A}) is False
        set_tenant_context(TenantContext(tenant_id=TENANT_A))


async def test_admin_heatmap_is_tenant_scoped():
    from app.services.system.websocket_manager import ConnectionManager

    manager = ConnectionManager()
    ws_a = MagicMock(send_text=AsyncMock(), send_json=AsyncMock())
    ws_b = MagicMock(send_text=AsyncMock(), send_json=AsyncMock())

    set_tenant_context(TenantContext(tenant_id=TENANT_A))
    manager.join_global(ws_a, "admin_heatmap")
    set_tenant_context(TenantContext(tenant_id=TENANT_B))
    manager.join_global(ws_b, "admin_heatmap")

    assert set(manager.global_channels) == {
        f"admin_heatmap|{TENANT_A}",
        f"admin_heatmap|{TENANT_B}",
    }

    with patch("app.core.redis.redis_client", None):
        set_tenant_context(TenantContext(tenant_id=TENANT_A))
        await manager.broadcast_to_global("admin_heatmap", {"type": "HEATMAP"})

    assert ws_a.send_text.await_count == 1
    assert ws_b.send_text.await_count == 0


def test_broken_legacy_ws_ticket_route_removed():
    from app.api.v1 import unified_ws

    assert not any(getattr(r, "path", None) == "/api/v1/ws/ticket" for r in unified_ws.router.routes)
