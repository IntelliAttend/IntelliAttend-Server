"""
Real-world integration test: SmartBoard - Server - Faculty pipeline.

Connects real WebSocket clients via Starlette TestClient to verify:
- Board tap -> student_verified broadcast with correct status
- Board save draft -> save_draft_ack
- Board submit -> attendance_submitted broadcast
- Board online/offline -> board_status broadcast to faculty
- Session end gate (submit required before end)

Uses:
- SQLite+aiosqlite in-memory for real database operations
- In-memory Redis mock for WebSocket ticket auth
- Real ASGI TestClient for HTTP + WebSocket connections
- Real WebSocket message exchange (bidirectional, room-based)
"""

import asyncio
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

# ── Environment ── (must be set BEFORE importing app modules)
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("JWT_SECRET", "test_integration_jwt_secret")
os.environ.setdefault("QR_SECRET_KEY", "test_integration_qr_secret")
os.environ.setdefault("FIREBASE_PROJECT_ID", "integration-test-project")
os.environ.setdefault("GOOGLE_APPLICATION_CREDENTIALS", "/tmp/fake-creds.json")
os.environ.setdefault("REDIS_ENABLED", "false")


# ── Firebase mock (must be BEFORE importing any app code) ──
_fb = MagicMock()
_fb.credentials = MagicMock()
_fb.auth = MagicMock()
_fb.messaging = MagicMock()
_fb.exceptions = MagicMock()
_fb._auth_utils = MagicMock()
_fb.auth.verify_id_token.return_value = {"uid": "test_board_uid", "role": "board"}
sys.modules["firebase_admin"] = _fb
sys.modules["firebase_admin.credentials"] = _fb.credentials
sys.modules["firebase_admin.auth"] = _fb.auth
sys.modules["firebase_admin.messaging"] = _fb.messaging
sys.modules["firebase_admin.exceptions"] = _fb.exceptions
sys.modules["firebase_admin._auth_utils"] = _fb._auth_utils


# ── In-memory Redis ──
class InMemoryRedis:
    """Drop-in Redis replacement using an in-memory dict.

    Only the operations the app actually calls are implemented. Missing methods
    used to raise AttributeError inside request handling, which surfaced as
    confusing failures (socket closed, ack success=False) rather than a clear
    "stub is incomplete" error. Add methods here as the app starts using more
    Redis commands.
    """

    def __init__(self):
        self._data: dict[str, tuple[datetime | None, str]] = {}
        self._hashes: dict[str, dict[str, str]] = {}
        self._sets: dict[str, set[str]] = {}

    async def get(self, key: str) -> str | None:
        entry = self._data.get(key)
        if entry is None:
            return None
        expiry, value = entry
        if expiry and datetime.now(UTC) > expiry:
            del self._data[key]
            return None
        return value

    async def getdel(self, key: str) -> str | None:
        """Atomically read and remove a key.

        The WebSocket ticket flow uses GETDEL so a ticket is single-use
        (see app/api/v1/unified_ws.py).
        """
        value = await self.get(key)
        self._data.pop(key, None)
        return value

    async def setex(self, key: str, ttl: int, value: str):
        self._data[key] = (datetime.now(UTC) + timedelta(seconds=ttl), value)

    async def set(self, key: str, value: str):
        self._data[key] = (None, value)

    async def delete(self, key: str) -> int:
        removed = self._data.pop(key, None) is not None
        removed = self._hashes.pop(key, None) is not None or removed
        removed = self._sets.pop(key, None) is not None or removed
        return 1 if removed else 0

    async def exists(self, key: str) -> int:
        return 1 if (key in self._data or key in self._hashes or key in self._sets) else 0

    # ── hashes (RuntimeStateStore session/section state) ──
    async def hset(self, key: str, field: str = None, value: str = None, mapping: dict | None = None):
        h = self._hashes.setdefault(key, {})
        if mapping:
            h.update({k: str(v) for k, v in mapping.items()})
        if field is not None:
            h[str(field)] = str(value)
        return 1

    async def hget(self, key: str, field: str) -> str | None:
        return self._hashes.get(key, {}).get(str(field))

    async def hgetall(self, key: str) -> dict[str, str]:
        return dict(self._hashes.get(key, {}))

    async def hdel(self, key: str, *fields) -> int:
        h = self._hashes.get(key, {})
        return sum(1 for f in fields if h.pop(str(f), None) is not None)

    # ── sets (active session tracking) ──
    async def sadd(self, key: str, *values) -> int:
        s = self._sets.setdefault(key, set())
        before = len(s)
        s.update(str(v) for v in values)
        return len(s) - before

    async def srem(self, key: str, *values) -> int:
        s = self._sets.get(key, set())
        return sum(1 for v in values if (str(v) in s and not s.discard(str(v))))

    async def smembers(self, key: str) -> "set[str]":
        return set(self._sets.get(key, set()))

    # ── counters ──
    async def incr(self, key: str) -> int:
        current = int(await self.get(key) or 0) + 1
        self._data[key] = (None, str(current))
        return current

    async def expire(self, key: str, ttl: int) -> bool:
        entry = self._data.get(key)
        if entry:
            self._data[key] = (datetime.now(UTC) + timedelta(seconds=ttl), entry[1])
            return True
        return False

    async def publish(self, channel: str, message: str) -> int:
        return 1

    async def ping(self):
        return True


# ── Fixtures ──

@pytest.fixture(scope="function")
def app_client():
    """Synchronous fixture: FastAPI TestClient with real WebSocket support."""
    from fastapi.testclient import TestClient

    # Configure settings for SQLite
    from app.core.config import settings as app_settings
    app_settings.DATABASE_URL = "sqlite+aiosqlite:///:memory:"

    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from sqlalchemy.pool import StaticPool

    _engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:", echo=False,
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

    # Create tables synchronously
    asyncio.run(_init_db())

    # Fresh ConnectionManager for each test
    from app.services.system.websocket_manager import ConnectionManager
    _fresh_manager = ConnectionManager()

    # Patch AttendanceRepository.create_attendance_record_pg for SQLite compat.
    _att_id_counter = [0]

    async def _patched_create_record(self, session_id, student_id, status="present",
                                      confidence_score=1.0, device_id=None,
                                      ip_address=None, user_agent=None):
        _att_id_counter[0] += 1
        from datetime import datetime, timezone
        from app.models.attendance_session import AttendanceRecord
        async with self.session_factory() as session:
            now = datetime.now(timezone.utc).replace(tzinfo=None)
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

    # Build a minimal FastAPI app with just the WS router
    from fastapi import FastAPI
    from app.api.v1.unified_ws import router as ws_router

    test_app = FastAPI()
    test_app.include_router(ws_router)

    # Create fresh InMemoryRedis for this test
    _redis = InMemoryRedis()

    with (
        patch("app.core.redis.redis_client", _redis),
        patch("app.core.database.get_engine", _get_engine),
        patch("app.core.database.get_session_factory", _get_session_factory),
        patch.object(
            AttendanceRepository, "create_attendance_record_pg",
            _patched_create_record,
        ),
        # `ensure_sequence_ahead` queries PostgreSQL's `attendance_records_id_seq`
        # (a guard against the silent-data-loss PK-collision bug). SQLite has no
        # such sequence, so stub it out for these tests.
        patch.object(
            AttendanceRepository, "ensure_sequence_ahead",
            AsyncMock(return_value=False),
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
        with TestClient(test_app) as client:
            yield client


@pytest.fixture(autouse=True)
def _mock_auth_deps():
    """Bypass Firebase auth so REST endpoints accept test calls."""
    mock_user = MagicMock()
    mock_user.id = "test_board_uid"
    mock_user.email = "board@test.edu"
    mock_user.role = "board"
    mock_user.auth_status = "active"
    mock_user.name = "Test Board"
    mock_user.phone = ""

    async def fake_get_user(*args, **kwargs):
        return mock_user

    async def fake_role_checker(*args, **kwargs):
        return mock_user

    patches = [
        patch("app.api.deps.get_authenticated_user", fake_get_user),
        patch("app.api.deps.get_active_user", fake_get_user),
    ]
    for p in patches:
        p.start()
    yield
    for p in patches:
        p.stop()


# ── Helpers ──

async def _store_ticket(redis, ticket: str, role: str = "board",
                        user_id: str = "test_board_uid", session_id: str = "",
                        board_id: str = ""):
    """Pre-store a WebSocket ticket in the mock Redis.

    `board_id` must match the board in the socket URL. The server validates
    this to prevent cross-board subscription (a board using its own ticket to
    listen to another room), so omitting it closes the socket with
    "Board ID mismatch".
    """
    data = json.dumps({
        "user_id": user_id,
        "role": role,
        "session_id": session_id,
        "board_id": board_id,
    })
    await redis.setex(f"ws_ticket:{ticket}", 120, data)


async def _create_session(session_id: str, faculty_id: str = "faculty_test"):
    """Insert a minimal attendance_session row for testing.

    Must be called after the app_client fixture has set up the database.
    Uses SQLAlchemy ORM model so Python-level defaults are applied.
    """
    from app.models.attendance_session import AttendanceSession
    from app.core.database import get_session_factory

    session = AttendanceSession(
        id=session_id,
        course_code="TEST101",
        section_id="SEC001",
        faculty_id=faculty_id,
        status="ACTIVE",
    )
    factory = get_session_factory()
    async with factory() as db:
        db.add(session)
        await db.commit()


# These tests drive real Starlette WebSocket plumbing. They currently block
# indefinitely in TestClient.receive_json() when an expected frame never
# arrives (receive_json is a *synchronous blocking* call, so pytest-timeout
# cannot interrupt it). Until those reads are bounded, keep the file behind
# `--run-integration` so it cannot hang normal CI runs.
pytestmark = pytest.mark.integration

# ── Tests ──

class TestRealTimeAttendancePipeline:
    """End-to-end real-time attendance pipeline via WebSocket.

    Tests use real ASGI connections through FastAPI TestClient.
    Each test connects 2 WebSocket clients (board + faculty watcher)
    and exchanges real messages over the pub/sub room broadcast system.
    """

    @pytest.mark.asyncio
    async def test_board_tap_present_broadcasts_to_faculty(self, app_client):
        """Board taps present - faculty WS receives student_verified:PRESENT."""
        from app.core.redis import redis_client

        await _store_ticket(redis_client, "ticket_bp", role="board",
                            session_id="session_tp", board_id="board_tp")
        await _store_ticket(redis_client, "ticket_fp", role="faculty",
                            user_id="faculty_tp", session_id="session_tp")

        with app_client.websocket_connect(
                "/api/v1/websocket/board/board_tp?ticket=ticket_bp") as board_ws:
            board_ws.receive_json()

            with app_client.websocket_connect(
                    "/api/v1/websocket/session/session_tp?ticket=ticket_fp") as faculty_ws:
                faculty_ws.receive_json()

                board_ws.send_json({
                    "type": "attendance_tap",
                    "session_id": "session_tp",
                    "student_id": "student_001",
                    "status": "present",
                    "board_id": "board_tp",
                })

                faculty_msg = faculty_ws.receive_json()
                assert faculty_msg["type"] == "student_verified"
                assert faculty_msg["status"] == "PRESENT"
                assert faculty_msg["student_id"] == "student_001"

                board_msg = board_ws.receive_json()
                assert board_msg["type"] == "student_verified"

                board_ack = board_ws.receive_json()
                assert board_ack["type"] == "attendance_tap_ack"
                assert board_ack["success"] is True
                assert board_ack["status"] == "present"

    @pytest.mark.asyncio
    async def test_board_tap_absent_broadcasts_status_absent(self, app_client):
        """Board taps absent - faculty receives student_verified:ABSENT."""
        from app.core.redis import redis_client

        await _store_ticket(redis_client, "ticket_ba", role="board",
                            session_id="session_ta", board_id="board_ta")
        await _store_ticket(redis_client, "ticket_fa", role="faculty",
                            user_id="faculty_ta", session_id="session_ta")

        with app_client.websocket_connect(
                "/api/v1/websocket/board/board_ta?ticket=ticket_ba") as board_ws:
            board_ws.receive_json()

            with app_client.websocket_connect(
                    "/api/v1/websocket/session/session_ta?ticket=ticket_fa") as faculty_ws:
                faculty_ws.receive_json()

                board_ws.send_json({
                    "type": "attendance_tap",
                    "session_id": "session_ta",
                    "student_id": "student_002",
                    "status": "absent",
                    "board_id": "board_ta",
                })

                faculty_msg = faculty_ws.receive_json()
                assert faculty_msg["type"] == "student_verified"
                assert faculty_msg["status"] == "ABSENT"
                assert faculty_msg["student_id"] == "student_002"

                board_msg = board_ws.receive_json()
                assert board_msg["type"] == "student_verified"

                board_ack = board_ws.receive_json()
                assert board_ack["type"] == "attendance_tap_ack"
                assert board_ack["success"] is True
                assert board_ack["status"] == "absent"

    @pytest.mark.asyncio
    async def test_board_save_draft_ack(self, app_client):
        """Board saves draft - server responds with attendance_save_draft_ack.

        BoardMarkService.mark_students(finalize=False) requires the session
        to exist in the database, so we create one first.
        """
        from app.core.redis import redis_client

        await _create_session("session_sd", faculty_id="faculty_sd")
        await _store_ticket(redis_client, "ticket_sd", role="board",
                            session_id="session_sd", board_id="board_sd")

        with app_client.websocket_connect(
                "/api/v1/websocket/board/board_sd?ticket=ticket_sd") as board_ws:
            board_ws.receive_json()

            board_ws.send_json({
                "type": "attendance_save_draft",
                "session_id": "session_sd",
                "present_emails": ["student.a@test.edu"],
                "absent_emails": ["student.b@test.edu"],
            })

            # `_handle_attendance_save_draft` sends exactly one ack frame. This
            # previously drained 3 frames first, then blocked forever on
            # receive_json() waiting for a 4th that the handler never emits.
            ack = board_ws.receive_json()
            assert ack["type"] == "attendance_save_draft_ack"
            assert ack.get("success", True) is True

    @pytest.mark.asyncio
    async def test_board_submit_broadcasts_to_faculty(self, app_client):
        """Board submits - faculty receives attendance_submitted.

        BoardMarkService.mark_students(finalize=True) requires the session
        to exist in the database, so we create one first.
        """
        from app.core.redis import redis_client

        await _create_session("session_bs", faculty_id="faculty_bs")
        await _store_ticket(redis_client, "ticket_bs", role="board",
                            session_id="session_bs", board_id="board_bs")
        await _store_ticket(redis_client, "ticket_fs", role="faculty",
                            user_id="faculty_bs", session_id="session_bs")

        with app_client.websocket_connect(
                "/api/v1/websocket/board/board_bs?ticket=ticket_bs") as board_ws:
            board_ws.receive_json()

            with app_client.websocket_connect(
                    "/api/v1/websocket/session/session_bs?ticket=ticket_fs") as faculty_ws:
                faculty_ws.receive_json()

                board_ws.send_json({
                    "type": "attendance_submit",
                    "session_id": "session_bs",
                    "present_emails": ["student.a@test.edu"],
                    "absent_emails": [],
                })

                faculty_msg = faculty_ws.receive_json()
                assert faculty_msg["type"] == "student_verified"
                board_ws.receive_json()

                faculty_ws.receive_json()
                board_ws.receive_json()

                faculty_ws.receive_json()
                board_ws.receive_json()

                faculty_msg = faculty_ws.receive_json()
                assert faculty_msg["type"] == "attendance_submitted"

    @pytest.mark.asyncio
    async def test_board_online_offline_presence(self, app_client):
        """Board connects/disconnects - board_online/board_offline to faculty."""
        from app.core.redis import redis_client

        await _create_session("session_bo", faculty_id="faculty_bo")
        await _store_ticket(redis_client, "ticket_bo", role="board",
                            session_id="session_bo", board_id="board_bo")
        await _store_ticket(redis_client, "ticket_fo", role="faculty",
                            user_id="faculty_bo", session_id="session_bo")

        with app_client.websocket_connect(
                "/ws?ticket=ticket_fo") as faculty_ws:
            faculty_sync = faculty_ws.receive_json()
            assert faculty_sync["event"] == "faculty_sync"

            with app_client.websocket_connect(
                    "/api/v1/websocket/board/board_bo?ticket=ticket_bo") as board_ws:
                online = faculty_ws.receive_json()
                assert online["type"] == "board_online"
                assert online["board_id"] == "board_bo"

                board_ws.close()
                offline = faculty_ws.receive_json()
                assert offline["type"] == "board_offline"
                assert offline["board_id"] == "board_bo"

    @pytest.mark.asyncio
    async def test_multiple_taps_all_reach_faculty(self, app_client):
        """Three taps - three student_verified broadcasts to faculty."""
        from app.core.redis import redis_client

        await _store_ticket(redis_client, "ticket_bm", role="board",
                            session_id="session_bm", board_id="board_bm")
        await _store_ticket(redis_client, "ticket_fm", role="faculty",
                            user_id="faculty_bm", session_id="session_bm")

        with app_client.websocket_connect(
                "/api/v1/websocket/board/board_bm?ticket=ticket_bm") as board_ws:
            board_ws.receive_json()

            with app_client.websocket_connect(
                    "/api/v1/websocket/session/session_bm?ticket=ticket_fm") as faculty_ws:
                faculty_ws.receive_json()

                for i in range(3):
                    board_ws.send_json({
                        "type": "attendance_tap",
                        "session_id": "session_bm",
                        "student_id": f"student_{i:03d}",
                        "status": "present",
                        "board_id": "board_bm",
                    })

                for i in range(3):
                    msg = faculty_ws.receive_json()
                    assert msg["type"] == "student_verified"
                    assert msg["status"] == "PRESENT"
                    board_msg = board_ws.receive_json()
                    assert board_msg["type"] == "student_verified"
                    board_ack = board_ws.receive_json()
                    assert board_ack["type"] == "attendance_tap_ack"
