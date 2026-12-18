"""Item 3 regression tests: immutable replay, bounded epochs, fail-closed drift."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from app.core.config import settings
from app.core.time import ClientEpochOutOfBoundsError, validate_client_epoch

BACKEND = Path(__file__).resolve().parents[2]


# ── Offline replay immutability ──────────────────────────────────────────


class _EmptyResult:
    """The empty RETURNING row produced by ON CONFLICT DO NOTHING."""

    def scalar_one_or_none(self):
        return None

    def first(self):
        return None


class _RosterResult:
    def __init__(self, value):
        self.value = value

    def scalar_one_or_none(self):
        return self.value

    def first(self):
        return (self.value,) if self.value else None


class _FakeSession:
    def __init__(self) -> None:
        self.statements: list[object] = []
        self._n = 0

    async def execute(self, stmt):
        self.statements.append(stmt)
        self._n += 1
        # Each write now does: session lookup → roster check → insert.
        if self._n % 3 == 1:
            return _RosterResult("sec-1")
        if self._n % 3 == 2:
            return _RosterResult("enr-1")
        return _EmptyResult()

    async def commit(self) -> None:
        return None


class _FakeContext:
    def __init__(self, session: _FakeSession) -> None:
        self.session = session

    async def __aenter__(self) -> _FakeSession:
        return self.session

    async def __aexit__(self, *args) -> bool:
        return False


@pytest.mark.asyncio
async def test_duplicate_offline_replay_is_idempotent_and_never_updates():
    from app.core.tenancy.context import TenantContext, set_tenant_context
    from app.repositories.attendance_repository import AttendanceRepository

    set_tenant_context(TenantContext(tenant_id="tenant-1", user_id="u1", role="board"))
    session = _FakeSession()
    repo = AttendanceRepository.__new__(AttendanceRepository)
    repo.session_factory = lambda: _FakeContext(session)

    kwargs = {
        "session_id": "sess-1",
        "student_id": "stu-1",
        "status": "absent",  # a replay trying to flip the original mark
        "device_id": "REPLAYED_DEVICE",
    }
    assert await repo.create_attendance_record_pg(**kwargs) is None
    assert await repo.create_attendance_record_pg(**kwargs) is None  # replay again

    assert len(session.statements) == 6
    compiled = str(session.statements[2].compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT (session_id, student_id) DO NOTHING" in compiled
    assert "RETURNING" in compiled
    assert "DO UPDATE" not in compiled

    src = (
        BACKEND / "app" / "repositories" / "attendance_repository.py"
    ).read_text(encoding="utf-8")
    assert "on_conflict_do_update" not in src
    assert "on_conflict_do_nothing" in src


# ── Board clock drift ────────────────────────────────────────────────────


def test_board_drift_fails_closed_with_structured_error(monkeypatch):
    from app.api.v1.board import _clock_drift_ms, _reject_board_drift

    monkeypatch.setattr(settings, "BOARD_CLOCK_DRIFT_THRESHOLD_MS", 3000)
    assert _clock_drift_ms(1_000_000, 997_000) == 3000

    for drift in (3001, -3001):
        with pytest.raises(HTTPException) as exc:
            _reject_board_drift(drift)
        detail = exc.value.detail
        assert detail["error_code"] == "BOARD_CLOCK_DRIFT"
        assert detail["resync_endpoint"] == "/board/time"
        assert detail["clock_drift_ms"] == drift

    # Inside the bound, and an unsynced board (no timestamp), are not errors.
    assert _reject_board_drift(3000) is None
    assert _reject_board_drift(-3000) is None
    assert _reject_board_drift(None) is None


@pytest.mark.asyncio
async def test_heartbeat_rejects_drifted_board(monkeypatch):
    from app.api.v1 import board as board_routes

    monkeypatch.setattr(settings, "BOARD_CLOCK_DRIFT_THRESHOLD_MS", 3000)

    def _noop(coro):
        coro.close()

    monkeypatch.setattr(board_routes, "_background_task", _noop)

    now = datetime(2026, 12, 4, 12, 0, tzinfo=UTC).timestamp()
    body = board_routes.HeartbeatRequest(
        screenState="idle",
        uptimeSeconds=10,
        appVersion="1.0",
        board_timestamp_ms=int(now * 1000) - 5_000,  # 5s behind the server
    )
    raw_request = SimpleNamespace(state=SimpleNamespace(ingress_time=now))
    ctx = SimpleNamespace(user_id="board-1", room_id="4114", institution_id="mrcet")

    with pytest.raises(HTTPException) as exc:
        await board_routes.board_heartbeat(body, raw_request, ctx)
    assert exc.value.detail["error_code"] == "BOARD_CLOCK_DRIFT"


# ── Transport client epochs ──────────────────────────────────────────────


def test_transport_epoch_rejects_future_and_stale(monkeypatch):
    monkeypatch.setattr(settings, "TRANSPORT_EPOCH_FUTURE_SKEW_SECONDS", 300)
    monkeypatch.setattr(settings, "TRANSPORT_EPOCH_MAX_AGE_SECONDS", 86400)
    now = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
    epoch = int(now.timestamp())

    accepted = validate_client_epoch(epoch, now=now)
    assert accepted == now
    assert validate_client_epoch(0, now=now) is None
    assert validate_client_epoch(None, now=now) is None

    with pytest.raises(ClientEpochOutOfBoundsError):
        validate_client_epoch(epoch + 301, now=now)  # too far ahead
    with pytest.raises(ClientEpochOutOfBoundsError):
        validate_client_epoch(epoch - 86_401, now=now)  # unrealistically stale


def test_transport_schema_enforces_bounded_epochs():
    from app.schemas.transport_schema import PositionRequest, TapRequest

    epoch = int(datetime.now(UTC).timestamp())
    with pytest.raises(ValidationError):
        TapRequest(card_uid="ABCD", detected_at_utc=epoch + 10_000)
    with pytest.raises(ValidationError):
        PositionRequest(lat=10, lng=20, recorded_at_utc=epoch - 200_000)

    assert TapRequest(card_uid="ABCD", detected_at_utc=epoch).detected_at_utc == epoch


@pytest.mark.asyncio
async def test_transport_service_returns_structured_epoch_error():
    from app.services.transport_service import _bounded_device_time

    epoch = int(datetime.now(UTC).timestamp())
    with pytest.raises(HTTPException) as exc:
        _bounded_device_time(epoch + 10_000)
    assert exc.value.detail["error_code"] == "CLIENT_EPOCH_OUT_OF_BOUNDS"


# ── QR skew configuration ────────────────────────────────────────────────


def test_qr_skew_comes_from_configuration():
    src = (
        BACKEND / "app" / "services" / "session_service.py"
    ).read_text(encoding="utf-8")
    assert "settings.QR_CLOCK_SKEW_TOLERANCE_SECONDS" in src
    assert "timedelta(seconds=60)" not in src
    assert settings.QR_CLOCK_SKEW_TOLERANCE_SECONDS > 0
