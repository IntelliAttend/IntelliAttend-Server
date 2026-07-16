"""Diagnostic test for WS connectivity."""
import asyncio, os, json
os.environ['JWT_SECRET'] = 'test_jwt_secret'
os.environ['FIREBASE_PROJECT_ID'] = 'test-project'
os.environ['QR_SECRET_KEY'] = 'test_qr_secret'
os.environ['DATABASE_URL'] = 'sqlite+aiosqlite:///:memory:'

from unittest.mock import MagicMock, patch
_fb = MagicMock()
_fb.credentials = MagicMock()
_fb.auth = MagicMock()
_fb.messaging = MagicMock()
_fb.exceptions = MagicMock()
_fb._auth_utils = MagicMock()
import sys
sys.modules['firebase_admin'] = _fb
sys.modules['firebase_admin.credentials'] = _fb.credentials
sys.modules['firebase_admin.auth'] = _fb.auth
sys.modules['firebase_admin.messaging'] = _fb.messaging
sys.modules['firebase_admin.exceptions'] = _fb.exceptions
sys.modules['firebase_admin._auth_utils'] = _fb._auth_utils


class InMemoryRedis:
    def __init__(self): self._data = {}
    async def get(self, key):
        from datetime import UTC, datetime
        entry = self._data.get(key)
        if entry is None: return None
        expiry, value = entry
        if expiry and datetime.now(UTC) > expiry:
            del self._data[key]
            return None
        return value
    async def setex(self, key, ttl, value):
        from datetime import UTC, datetime, timedelta
        self._data[key] = (datetime.now(UTC) + timedelta(seconds=ttl), value)
    async def delete(self, key):
        return 1 if self._data.pop(key, None) is not None else 0
    async def exists(self, key): return 1 if key in self._data else 0
    async def publish(self, channel, message): return 1
    async def ping(self): return True


async def test():
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    engine = create_async_engine('sqlite+aiosqlite:///:memory:', echo=False)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    from app.models.base import Base
    from app.models.attendance_session import AttendanceSession, AttendanceRecord
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    print('Tables created')

    redis = InMemoryRedis()
    data = json.dumps({'user_id': 'test_board', 'role': 'board', 'session_id': 'session_tp'})
    await redis.setex('ws_ticket:ticket_bp', 120, data)
    data = json.dumps({'user_id': 'faculty_tp', 'role': 'faculty', 'session_id': 'session_tp'})
    await redis.setex('ws_ticket:ticket_fp', 120, data)

    from fastapi import FastAPI
    from app.api.v1.unified_ws import router as ws_router
    test_app = FastAPI()
    test_app.include_router(ws_router)

    with (
        patch('app.core.redis.redis_client', redis),
        patch('app.core.database.get_engine', return_value=engine),
        patch('app.core.database.get_session_factory', return_value=factory),
        patch('app.core.firebase.initialize_firebase', return_value=None),
        patch('app.core.observability.metrics.update_system_stats'),
        patch('app.core.observability.metrics.set_active_websockets'),
    ):
        from fastapi.testclient import TestClient
        with TestClient(test_app) as client:
            print('Connecting board WS...')
            with client.websocket_connect('/api/v1/websocket/board/board_tp?ticket=ticket_bp') as board_ws:
                print('Board connected, draining...')
                msg = board_ws.receive_json()
                print(f'Board received: type={msg.get("type")}')

                print('Connecting faculty WS...')
                with client.websocket_connect(
                        '/api/v1/websocket/session/session_tp?ticket=ticket_fp') as faculty_ws:
                    print('Faculty connected, draining...')
                    msg = faculty_ws.receive_json()
                    print(f'Faculty received: type={msg.get("type")}')

                    print('Sending tap...')
                    board_ws.send_json({
                        'type': 'attendance_tap',
                        'session_id': 'session_tp',
                        'student_id': 'student_001',
                        'status': 'present',
                        'board_id': 'board_tp',
                    })

                    print('Waiting for faculty msg...')
                    faculty_msg = faculty_ws.receive_json()
                    print(f'Faculty got: {faculty_msg}')

                    print('Waiting for board ack...')
                    board_ack = board_ws.receive_json()
                    print(f'Board got: {board_ack}')

    await engine.dispose()
    print('Done')

asyncio.run(test())
