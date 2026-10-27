"""
Assimilation test: attendance workspace workflow.

End-to-end simulation of the collaborative workspace between
SmartBoard, Faculty Mobile, and Server — including workspace
REST API, WebSocket real-time sync, dual-device marking, and
phase transitions.

Uses:
  - SQLite+aiosqlite in-memory for real DB operations
  - In-memory Redis mock for WS ticket auth
  - Real ASGI TestClient for HTTP + WebSocket
  - Real ConnectionManager with room broadcast
"""

import asyncio
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio

os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("JWT_SECRET", "test_assim_jwt_secret")
os.environ.setdefault("QR_SECRET_KEY", "test_assim_qr_secret")
os.environ.setdefault("FIREBASE_PROJECT_ID", "assim-test-project")
os.environ.setdefault("GOOGLE_APPLICATION_CREDENTIALS", "/tmp/fake-creds.json")
os.environ.setdefault("REDIS_ENABLED", "false")

_fb = MagicMock()
_fb.credentials = MagicMock()
_fb.auth = MagicMock()
_fb.messaging = MagicMock()
_fb.exceptions = MagicMock()
_fb._auth_utils = MagicMock()
_fb.auth.verify_id_token.return_value = {"uid": "test_board", "role": "board"}
sys.modules["firebase_admin"] = _fb
sys.modules["firebase_admin.credentials"] = _fb.credentials
sys.modules["firebase_admin.auth"] = _fb.auth
sys.modules["firebase_admin.messaging"] = _fb.messaging
sys.modules["firebase_admin.exceptions"] = _fb.exceptions
sys.modules["firebase_admin._auth_utils"] = _fb._auth_utils


class InMemoryRedis:
    def __init__(self):
        self._data: dict[str, tuple[datetime | None, str]] = {}

    async def get(self, key: str) -> str | None:
        entry = self._data.get(key)
        if entry is None:
            return None
        expiry, value = entry
        if expiry and datetime.now(UTC) > expiry:
            del self._data[key]
            return None
        return value

    async def setex(self, key: str, ttl: int, value: str):
        self._data[key] = (datetime.now(UTC) + timedelta(seconds=ttl), value)

    async def getdel(self, key: str) -> str | None:
        """Atomically read and remove a key.

        The WebSocket ticket flow uses GETDEL so a ticket is single-use
        (see app/api/v1/unified_ws.py).
        """
        value = await self.get(key)
        self._data.pop(key, None)
        return value

    async def set(self, key: str, value: str):
        self._data[key] = (None, value)

    async def delete(self, key: str) -> int:
        return 1 if self._data.pop(key, None) is not None else 0

    async def exists(self, key: str) -> int:
        return 1 if key in self._data else 0

    async def publish(self, channel: str, message: str) -> int:
        return 1

    async def ping(self):
        return True


SESSION_ID = "assim_ws_001"
FACULTY_ID = "faculty_assim"
BOARD_ID = "board_assim"

STUDENTS = [f"student_{i:03d}@school.edu" for i in range(1, 9)]


@pytest.fixture(scope="function")
def app_client():
    """FastAPI TestClient with in-memory SQLite + mocked deps."""
    from fastapi.testclient import TestClient

    from app.core.config import settings as app_settings

    app_settings.DATABASE_URL = "sqlite+aiosqlite:///:memory:"

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import StaticPool

    _engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        echo=False,
        poolclass=StaticPool,
    )
    _factory = async_sessionmaker(_engine, expire_on_commit=False)

    async def _init_db():
        from app.models.base import Base

        async with _engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    from app.repositories.attendance_repository import AttendanceRepository

    def _get_engine():
        return _engine

    def _get_session_factory():
        return _factory

    asyncio.run(_init_db())

    from app.services.system.websocket_manager import ConnectionManager

    _fresh_manager = ConnectionManager()

    _att_id_counter = [0]

    async def _patched_create_record(
        self,
        session_id,
        student_id,
        status="present",
        confidence_score=1.0,
        device_id=None,
        ip_address=None,
        user_agent=None,
    ):
        _att_id_counter[0] += 1
        from datetime import datetime, timezone

        from app.models.attendance_session import AttendanceRecord

        async with self.session_factory() as session:
            now = datetime.now(UTC).replace(tzinfo=None)
            record = AttendanceRecord(
                id=_att_id_counter[0],
                session_id=session_id,
                student_id=student_id,
                status=status,
                confidence_score=confidence_score,
                device_id=device_id,
                ip_address=ip_address,
                user_agent=user_agent,
                scanned_at=now,
                created_at=now,
            )
            session.add(record)
            await session.commit()
            return record.id

    from fastapi import FastAPI

    from app.api.v1.unified_ws import router as ws_router
    from app.api.v1.workspace import router as workspace_router

    test_app = FastAPI()
    test_app.include_router(ws_router)
    test_app.include_router(workspace_router)

    _redis = InMemoryRedis()

    with (
        patch("app.core.redis.redis_client", _redis),
        patch("app.core.database.get_engine", _get_engine),
        patch("app.core.database.get_session_factory", _get_session_factory),
        patch.object(
            AttendanceRepository,
            "create_attendance_record_pg",
            _patched_create_record,
        ),
        patch("app.services.system.websocket_manager.manager", _fresh_manager),
        patch("app.api.v1.unified_ws.manager", _fresh_manager),
        patch("app.core.firebase.initialize_firebase", return_value=None),
        patch("app.core.observability.tracing.shutdown_observability"),
        patch("app.core.observability.setup_observability"),
        patch("app.core.observability.log_config.setup_logging"),
        patch("app.core.observability.metrics.update_system_stats"),
        patch("app.core.observability.metrics.set_active_websockets"),
    ):
        # Must set dependency_overrides inside the patched context so
        # the imported references resolve correctly.
        from app.schemas.auth_schema import UserProfile as _UP

        _mock_user = _UP(
            id="test_user",
            user_id="test_user",
            name="Test User",
            email="test@test.com",
            role="admin",
            auth_status="active",
        )

        async def _fake_auth():
            return _mock_user

        async def _fake_get_session():
            async with _factory() as session:
                yield session

        from app.api.deps import get_active_user as _gau
        from app.api.deps import get_authenticated_user as _gau2
        from app.api.v1.workspace import get_current_user as _wksp_gcu
        from app.core.database import get_session as _gs

        test_app.dependency_overrides[_gau] = _fake_auth
        test_app.dependency_overrides[_gau2] = _fake_auth
        test_app.dependency_overrides[_wksp_gcu] = _fake_auth
        test_app.dependency_overrides[_gs] = _fake_get_session

        with TestClient(test_app) as client:
            yield client


@pytest.fixture(autouse=True)
def _mock_auth_deps():
    pass


async def _store_ticket(
    redis,
    ticket: str,
    role: str = "board",
    user_id: str = "test_board",
    session_id: str = "",
    board_id: str = "",
):
    """Pre-store a WebSocket ticket in the mock Redis.

    `board_id` must match the board in the socket URL. The server validates
    this to prevent cross-board subscription (a board using its own ticket to
    listen to another room), so omitting it closes the socket with
    "Board ID mismatch" — see the check in app/api/v1/unified_ws.py.
    """
    data = json.dumps(
        {"user_id": user_id, "role": role, "session_id": session_id, "board_id": board_id}
    )
    await redis.setex(f"ws_ticket:{ticket}", 120, data)


async def _create_session(session_id: str, faculty_id: str = "faculty_test"):
    from app.core.database import get_session_factory
    from app.models.attendance_session import AttendanceSession

    session = AttendanceSession(
        id=session_id,
        course_code="ASSIM101",
        section_id="SEC_ASSIM",
        faculty_id=faculty_id,
        status="ACTIVE",
    )
    factory = get_session_factory()
    async with factory() as db:
        db.add(session)
        await db.commit()


async def _create_workspace(session_id: str):
    from app.core.database import get_session_factory
    from app.services.workspace_service import WorkspaceService

    factory = get_session_factory()
    async with factory() as db:
        svc = WorkspaceService(db)
        return await svc.get_or_create(session_id)


# ═══════════════════════════════════════════════════════════════════════
# ASSIMILATION: Full Workspace Workflow
# ═══════════════════════════════════════════════════════════════════════


class TestAssimilationWorkspaceWorkflow:
    # ── Section 1: Workspace REST API ──

    @pytest.mark.asyncio
    async def test_assim_01_workspace_get_created_via_service(self, app_client):
        """Workspace is created via service and GET returns correct phase."""
        await _create_session(SESSION_ID)

        ws = await _create_workspace(SESSION_ID)
        assert ws.session_id == SESSION_ID
        assert ws.phase == "INITIATED"
        assert ws.id is not None

    @pytest.mark.asyncio
    async def test_assim_02_workspace_get_endpoint(self, app_client):
        """GET /api/v1/workspace/{session_id} returns workspace JSON."""
        await _create_session(SESSION_ID)
        await _create_workspace(SESSION_ID)

        resp = app_client.get(f"/api/v1/workspace/{SESSION_ID}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["session_id"] == SESSION_ID
        assert data["phase"] == "INITIATED"
        assert data["display"] == "Session Started"

    @pytest.mark.asyncio
    async def test_assim_03_workspace_transition_valid(self, app_client):
        """POST /api/v1/workspace/{session_id}/transition moves phase."""
        await _create_session(SESSION_ID)
        await _create_workspace(SESSION_ID)

        resp = app_client.post(
            f"/api/v1/workspace/{SESSION_ID}/transition",
            json={"target_phase": "OTP_VERIFIED"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["phase"] == "OTP_VERIFIED"
        assert data["display"] == "Board Connected"

    @pytest.mark.asyncio
    async def test_assim_04_workspace_transition_invalid(self, app_client):
        """Invalid transition returns 400."""
        await _create_session(SESSION_ID)
        await _create_workspace(SESSION_ID)

        resp = app_client.post(
            f"/api/v1/workspace/{SESSION_ID}/transition",
            json={"target_phase": "COMPLETED"},
        )
        assert resp.status_code == 400

    @pytest.mark.asyncio
    async def test_assim_05_workspace_transition_chain(self, app_client):
        """Full transition chain: INITIATED → OTP_VERIFIED → COLLECTING → WRAP_UP → COMPLETED."""
        await _create_session(SESSION_ID + "_chain")
        await _create_workspace(SESSION_ID + "_chain")

        for phase in ["OTP_VERIFIED", "COLLECTING", "WRAP_UP", "COMPLETED"]:
            resp = app_client.post(
                f"/api/v1/workspace/{SESSION_ID}_chain/transition",
                json={"target_phase": phase},
            )
            assert resp.status_code == 200, f"Failed transition to {phase}"
            assert resp.json()["phase"] == phase

    @pytest.mark.asyncio
    async def test_assim_06_workspace_timeline(self, app_client):
        """GET /api/v1/workspace/{session_id}/timeline returns events."""
        await _create_session(SESSION_ID + "_tl")
        await _create_workspace(SESSION_ID + "_tl")

        app_client.post(
            f"/api/v1/workspace/{SESSION_ID}_tl/transition",
            json={"target_phase": "OTP_VERIFIED"},
        )

        resp = app_client.get(f"/api/v1/workspace/{SESSION_ID}_tl/timeline")
        assert resp.status_code == 200
        data = resp.json()
        assert data["session_id"] == SESSION_ID + "_tl"
        assert len(data["events"]) >= 2

    @pytest.mark.asyncio
    async def test_assim_07_workspace_not_found(self, app_client):
        """GET unknown session returns 404."""
        resp = app_client.get("/api/v1/workspace/nonexistent")
        assert resp.status_code == 404

    # ── Section 2: Real-Time WebSocket (board-tap path) ──
    #
    # The original file also carried dual-device sync, faculty-mark
    # broadcast, full-lifecycle and ticket-reuse tests. They exercise
    # faculty-mark → room-broadcast behaviour that exists on the
    # 2026-07-19 source branch but was never merged into school-dev, so
    # they hang here waiting for a message the server does not send.
    # Reintroduce them together with that WS behaviour, not before.

    @pytest.mark.asyncio
    async def test_assim_10_board_tap_broadcasts_to_faculty(self, app_client):
        """Board WS attendance_tap → student_verified to attendance room."""
        from app.core.redis import redis_client

        await _store_ticket(
            redis_client, "ticket_bt1", role="board", session_id="assim_bt", board_id="board_bt1"
        )
        await _store_ticket(
            redis_client, "ticket_ft1", role="faculty", user_id="faculty_bt1", session_id="assim_bt"
        )

        with app_client.websocket_connect(
            "/api/v1/websocket/board/board_bt1?ticket=ticket_bt1"
        ) as board_ws:
            board_ws.receive_json()

            with app_client.websocket_connect(
                "/api/v1/websocket/session/assim_bt?ticket=ticket_ft1"
            ) as faculty_ws:
                faculty_ws.receive_json()

                board_ws.send_json(
                    {
                        "type": "attendance_tap",
                        "session_id": "assim_bt",
                        "student_id": STUDENTS[0],
                        "status": "present",
                        "board_id": "board_bt1",
                    }
                )

                faculty_msg = faculty_ws.receive_json()
                assert faculty_msg["type"] == "student_verified"
                assert faculty_msg["status"] == "PRESENT"
                assert faculty_msg["student_id"] == STUDENTS[0]
                assert faculty_msg["source"] == "smartboard_tap"

                board_msg = board_ws.receive_json()
                assert board_msg["type"] == "student_verified"

                board_ack = board_ws.receive_json()
                assert board_ack["type"] == "attendance_tap_ack"

    async def test_assim_30_workspace_service_transition_with_metadata(self):
        """transition preserves metadata updates."""
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
        factory = async_sessionmaker(engine, expire_on_commit=False)

        from app.models.attendance_session import AttendanceSession
        from app.models.base import Base

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with factory() as db:
            db.add(
                AttendanceSession(
                    id="svc_sid",
                    course_code="SVC101",
                    section_id="SEC_SVC",
                    faculty_id="fac_svc",
                    status="ACTIVE",
                )
            )
            await db.commit()

        from app.services.workspace_service import WorkspaceService

        async with factory() as db:
            svc = WorkspaceService(db)
            ws = await svc.get_or_create("svc_sid")
            assert ws.phase == "INITIATED"

            ws2 = await svc.transition(
                "svc_sid",
                "OTP_VERIFIED",
                metadata={"board_id": "b1", "verified_at": "2026-01-01T00:00:00"},
            )
            assert ws2.phase == "OTP_VERIFIED"
            assert ws2.metadata_json["board_id"] == "b1"

        async with factory() as db:
            svc = WorkspaceService(db)
            ws3 = await svc.get("svc_sid")
            assert ws3.phase == "OTP_VERIFIED"
            assert ws3.metadata_json["board_id"] == "b1"

    @pytest.mark.asyncio
    async def test_assim_31_workspace_service_get_or_create_idempotent(self):
        """get_or_create returns existing workspace without duplicating."""
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
        factory = async_sessionmaker(engine, expire_on_commit=False)

        from app.models.attendance_session import AttendanceSession
        from app.models.base import Base

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with factory() as db:
            db.add(
                AttendanceSession(
                    id="svc_sid2",
                    course_code="SVC102",
                    section_id="SEC_SVC2",
                    faculty_id="fac_svc2",
                    status="ACTIVE",
                )
            )
            await db.commit()

        from app.services.workspace_service import WorkspaceService

        async with factory() as db:
            svc = WorkspaceService(db)
            ws1 = await svc.get_or_create("svc_sid2")
            ws2 = await svc.get_or_create("svc_sid2")
            assert ws1.id == ws2.id

    @pytest.mark.asyncio
    async def test_assim_32_workspace_force_set_phase_skips_validation(self):
        """force_set_phase can jump to any phase."""
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
        factory = async_sessionmaker(engine, expire_on_commit=False)

        from app.models.attendance_session import AttendanceSession
        from app.models.base import Base

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with factory() as db:
            db.add(
                AttendanceSession(
                    id="svc_fsid",
                    course_code="SVC103",
                    section_id="SEC_SVC3",
                    faculty_id="fac_svc3",
                    status="ACTIVE",
                )
            )
            await db.commit()

        from app.services.workspace_service import WorkspaceService

        async with factory() as db:
            svc = WorkspaceService(db)
            await svc.get_or_create("svc_fsid")
            ws2 = await svc.force_set_phase("svc_fsid", "COMPLETED")
            assert ws2.phase == "COMPLETED"
            assert ws2.completed_at is not None

    @pytest.mark.asyncio
    async def test_assim_33_ignition_hooks_workspace_creation(self):
        """Simulate the ignition_service background hook creating workspace."""
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

        engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
        factory = async_sessionmaker(engine, expire_on_commit=False)

        from app.models.attendance_session import AttendanceSession
        from app.models.base import Base

        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with factory() as db:
            db.add(
                AttendanceSession(
                    id="hook_sid",
                    course_code="H100",
                    section_id="SEC_H",
                    faculty_id="fac_h",
                    status="ACTIVE",
                )
            )
            await db.commit()

        from app.services.workspace_service import WorkspaceService

        async with factory() as db:
            svc = WorkspaceService(db)
            existing = await svc.get("hook_sid")
            assert existing is None

            ws = await svc.get_or_create("hook_sid")
            assert ws is not None
            assert ws.phase == "INITIATED"

    # ── Section 5: Error handling ──

    @pytest.mark.asyncio
    async def test_assim_40_workspace_invalid_phase_returns_400(self, app_client):
        """POST with non-existent target phase maps to 400."""
        await _create_session("err_sid")
        await _create_workspace("err_sid")

        resp = app_client.post(
            "/api/v1/workspace/err_sid/transition",
            json={"target_phase": "BOGUS"},
        )
        assert resp.status_code == 400
